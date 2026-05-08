"""Self-evolving media operations Agent Core Phase 1 built on LangGraph."""
import json
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.skill_store import local_skill_store
from app.agent.tool_registry import normalize_permission_mode, tool_registry
from app.models.agent import AgentEvent, AgentMemory, AgentRun, AgentSkill, AgentSkillVersion
from app.models.operations import AgentRunOperationalLink, ContentPiece
from app.models.user import User
from app.core.db import async_session_factory, notify_agent_run
from app.services import get_llm_router


class AgentCostBudget(BaseModel):
    """Per-run inference and tool budget."""

    max_llm_calls: int = Field(default=20, ge=1, le=50)
    max_tool_calls: int = Field(default=10, ge=0, le=30)
    max_input_chars: int = Field(default=1_000_000, ge=1000, le=1_200_000)
    max_tool_result_chars: int = Field(default=100_000, ge=1000, le=500_000)
    max_tool_retries: int = Field(default=3, ge=0, le=10)


class AgentCostUsage(BaseModel):
    """Runtime cost counters stored in AgentRun metadata."""

    llm_calls: int = 0
    tool_calls: int = 0
    estimated_input_chars: int = 0
    estimated_output_chars: int = 0
    budget_exceeded: bool = False
    stop_reason: str = ""


class AgentAction(BaseModel):
    """Structured action returned by the model or JSON fallback."""

    action_type: Literal["final_answer", "tool_call", "ask_human", "budget_stop", "stop_due_to_budget"]
    final_answer: str = ""
    tool_name: str = ""
    tool_payload: Dict[str, Any] = Field(default_factory=dict)
    question: str = ""
    reason: str = ""
    reasoning_summary: str = ""


class AgentTaskPlan(BaseModel):
    """Structured operating plan created before the tool-calling loop."""

    task_intent: Literal[
        "content_ops",
        "content_research",
        "asset_lookup",
        "history_review",
        "general_answer",
        "unknown",
    ] = "unknown"
    objective: str = ""
    suggested_tool_sequence: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    completion_criteria: List[str] = Field(default_factory=list)
    operator_summary: str = ""

    @field_validator("task_intent", mode="before")
    @classmethod
    def _normalize_task_intent(cls, value: Any) -> str:
        text = str(value or "").strip()
        labels = {
            "内容运营": "content_ops",
            "内容调研": "content_research",
            "素材查询": "asset_lookup",
            "历史复盘": "history_review",
            "直接答复": "general_answer",
        }
        normalized = labels.get(text, text or "unknown")
        allowed = {"content_ops", "content_research", "asset_lookup", "history_review", "general_answer", "unknown"}
        return normalized if normalized in allowed else "unknown"

    @field_validator("suggested_tool_sequence", mode="before")
    @classmethod
    def _normalize_tool_sequence(cls, value: Any) -> List[str]:
        return cls._coerce_text_list(value, keys=("tool_name", "name", "tool", "id"))

    @field_validator("missing_information", "completion_criteria", mode="before")
    @classmethod
    def _normalize_plan_text_list(cls, value: Any) -> List[str]:
        return cls._coerce_text_list(value, keys=("text", "item", "criterion", "description", "name"))

    @staticmethod
    def _coerce_text_list(value: Any, keys: tuple[str, ...]) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        items = value if isinstance(value, list) else [value]
        result: List[str] = []
        for item in items:
            if isinstance(item, dict):
                text = ""
                for key in keys:
                    if item.get(key):
                        text = str(item.get(key) or "").strip()
                        break
                if not text:
                    text = str(item).strip()
            else:
                text = str(item or "").strip()
            if text:
                result.append(text)
        return result


class AgentRuntimeState(TypedDict, total=False):
    run_id: uuid.UUID
    input_text: str
    metadata: Dict[str, Any]
    plan: List[str]
    task_plan: Dict[str, Any]
    action: Dict[str, Any]
    selected_tool: str
    tool_payload: Dict[str, Any]
    tool_result: Dict[str, Any]
    tool_history: List[Dict[str, Any]]
    retry_count: int
    loop_count: int
    verified: bool
    final_output: str
    error_message: str
    approval_required: bool
    approval_payload: Dict[str, Any]
    memory_context: List[str]
    skill_context: List[str]
    skill_versions: List[Dict[str, Any]]
    llm_tools: List[Dict[str, Any]]
    cost_budget: Dict[str, Any]
    cost_usage: Dict[str, Any]
    run_observation: Dict[str, Any]


class AgentRuntime:
    """Enterprise Agent Core Phase 1 with audited tool calling and deep budget."""

    # 非关键事件类型：缓存后批量 flush，减少 NOTIFY 连接开销
    _DEFERRED_EVENTS = frozenset({
        "cost_budget_started", "cost_budget_updated",
        "memory_loaded", "skills_loaded", "tools_loaded",
        "llm_call_started", "llm_call_finished",
        "planner_fallback_used",
        "tool_call_decided", "tool_call_native_failed",
        "human_input_required", "human_input_waiting", "human_input_received",
        "approval_waiting",
        "tool_retry_planned", "verification_finished",
        "run_observation_created",
        "content_piece_persisted",
        "operations_link_created", "operations_link_updated",
        "response_created",
    })

    def __init__(self, db: AsyncSession, user: User):
        self.db = db
        self.user = user
        self._event_seq_cache: Dict[uuid.UUID, int] = {}
        self._pending_events: List[AgentEvent] = []

    async def create_and_run(
        self,
        input_text: str,
        title: str = "Agent Task",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> AgentRun:
        run = AgentRun(
            id=uuid.uuid4(),
            user_id=self.user.id,
            title=title or "Agent Task",
            input_text=input_text,
            status="running",
            metadata_json=self._prepare_metadata(metadata or {}, input_text),
        )
        self.db.add(run)
        await self.db.flush()

        await self._append_event(
            run.id,
            "run_started",
            "Agent Core Phase 1 任务已创建",
            {
                "title": run.title,
                "permission_mode": run.metadata_json.get("permission_mode", "full_access"),
                "use_published_skills": run.metadata_json.get("use_published_skills", False),
                "agent_core_version": "phase1",
            },
        )
        return await self._run_graph_for_run(run)

    async def resume_run(self, run: AgentRun, resume_payload: Dict[str, Any]) -> AgentRun:
        """Resume an approval-required or user-input-waiting run."""
        await self._append_event(run.id, "human_resume", "收到人工恢复输入", resume_payload)

        action = str(resume_payload.get("action", "")).strip().lower()
        run.resume_payload = resume_payload
        run.metadata_json = self._prepare_metadata({**(run.metadata_json or {}), "last_resume": resume_payload}, run.input_text)

        if run.status == "waiting_user_input":
            return await self._resume_waiting_user_input(run, resume_payload)

        if run.status != "approval_required":
            run.updated_at = datetime.utcnow()
            await self.db.flush()
            return run

        if action == "reject":
            run.status = "rejected"
            run.error_message = str(resume_payload.get("reason", "人工拒绝执行"))
            run.finished_at = datetime.utcnow()
            await self._append_event(run.id, "approval_rejected", "人工已拒绝执行工具", {"reason": run.error_message})
            await self.db.flush()
            return run

        if action != "approve":
            run.updated_at = datetime.utcnow()
            await self._append_event(run.id, "approval_waiting", "等待 approve 或 reject", {"received_action": action})
            await self.db.flush()
            return run

        run.status = "running"
        run.updated_at = datetime.utcnow()
        await self._append_event(
            run.id,
            "approval_approved",
            "人工已批准执行工具",
            {"tool_name": run.pending_tool_name, "tool_payload": run.pending_tool_payload},
        )

        try:
            tool_result = await tool_registry.execute_tool_call(
                db=self.db,
                user=self.user,
                tool_name=run.pending_tool_name,
                payload=run.pending_tool_payload or {},
                run_id=run.id,
                approval_status="approved",
                skip_approval_check=True,
                permission_mode=str((run.metadata_json or {}).get("permission_mode", "full_access")),
                decision_reason="人工审批通过后继续执行",
                reasoning_summary="你已确认继续执行，我会按审批前的能力调用继续推进任务。",
            )
            tool_history = [
                {
                    "tool_name": run.pending_tool_name,
                    "payload": run.pending_tool_payload or {},
                    "result": self._summarize_tool_result(tool_result, self._budget(run.metadata_json).max_tool_result_chars),
                    "status": "success",
                }
            ]
            run.pending_tool_name = ""
            run.pending_tool_payload = {}
            run.approval_payload = {}
            return await self._run_graph_for_run(run, initial_tool_history=tool_history)
        except Exception as exc:
            run.status = "failed"
            run.error_message = str(exc)
            run.finished_at = datetime.utcnow()
            run.updated_at = datetime.utcnow()
            await self._append_event(run.id, "tool_failed", "审批后的工具调用失败", {"error": str(exc)})
            await self.db.flush()
            return run

    async def _resume_waiting_user_input(self, run: AgentRun, resume_payload: Dict[str, Any]) -> AgentRun:
        """Continue a run after the operator answers a missing-information question."""
        action = str(resume_payload.get("action", "")).strip().lower()
        if action not in {"answer", "continue"}:
            run.updated_at = datetime.utcnow()
            await self._append_event(
                run.id,
                "human_input_waiting",
                "等待补充信息或继续执行指令",
                {"received_action": action},
            )
            await self.db.flush()
            return run

        answer = str(
            resume_payload.get("message")
            or resume_payload.get("answer")
            or resume_payload.get("input")
            or ""
        ).strip()
        metadata = self._prepare_metadata(run.metadata_json or {}, run.input_text)
        metadata.setdefault("original_input_text", run.input_text)
        metadata["last_human_input"] = answer
        metadata["resume_from_waiting_user_input"] = True

        if answer:
            run.input_text = f"{metadata['original_input_text']}\n\n用户补充信息：{answer}"
        else:
            run.input_text = f"{metadata['original_input_text']}\n\n用户选择：先按已有信息做初版，不再追问。"

        run.status = "running"
        run.metadata_json = metadata
        run.final_output = ""
        run.error_message = ""
        run.approval_payload = {}
        run.pending_tool_name = ""
        run.pending_tool_payload = {}
        run.finished_at = None
        run.updated_at = datetime.utcnow()
        await self._append_event(
            run.id,
            "human_input_received",
            "已收到补充信息，继续执行 Agent 任务",
            {"answer": answer, "action": action},
        )
        await self.db.flush()
        return await self._run_graph_for_run(run)

    async def run_existing(self, run: AgentRun) -> AgentRun:
        """Run an existing draft run through Agent Core Phase 1."""
        run.status = "running"
        run.plan = []
        run.pending_tool_name = ""
        run.pending_tool_payload = {}
        run.approval_payload = {}
        run.resume_payload = {}
        run.final_output = ""
        run.error_message = ""
        run.finished_at = None
        run.updated_at = datetime.utcnow()
        run.metadata_json = self._prepare_metadata(run.metadata_json or {}, run.input_text)
        await self.db.flush()
        await self.db.commit()

        await self._append_event(
            run.id,
            "run_started",
            "Agent Core Phase 1 任务已从草稿启动",
            {
                "title": run.title,
                "permission_mode": run.metadata_json.get("permission_mode", "full_access"),
                "use_published_skills": run.metadata_json.get("use_published_skills", False),
                "agent_core_version": "phase1",
            },
        )
        return await self._run_graph_for_run(run)

    async def _run_graph_for_run(
        self,
        run: AgentRun,
        initial_tool_history: Optional[List[Dict[str, Any]]] = None,
    ) -> AgentRun:
        initial_state: AgentRuntimeState = {
            "run_id": run.id,
            "input_text": run.input_text,
            "metadata": run.metadata_json,
            "tool_history": initial_tool_history or [],
            "loop_count": len(initial_tool_history or []),
            "retry_count": 0,
        }

        try:
            graph = self._build_graph()
            final_state = await graph.ainvoke(initial_state)
            await self._apply_final_state(run, final_state)
        except Exception as exc:
            run.status = "failed"
            run.error_message = str(exc)
            run.finished_at = datetime.utcnow()
            await self._append_event(run.id, "run_failed", "Agent Core Phase 1 任务执行失败", {"error": str(exc)})

        await self._flush_events()
        run.updated_at = datetime.utcnow()
        await self.db.flush()
        await self.db.commit()
        return run

    def _build_graph(self):
        graph = StateGraph(AgentRuntimeState)
        graph.add_node("context_loader", self._context_loader_node)
        graph.add_node("planner", self._planner_node)
        graph.add_node("action_llm", self._action_llm_node)
        graph.add_node("tool_executor", self._tool_executor_node)
        graph.add_node("verifier", self._verifier_node)
        graph.add_node("evolution_observer", self._evolution_observer_node)
        graph.add_node("responder", self._responder_node)

        graph.add_edge(START, "context_loader")
        graph.add_edge("context_loader", "planner")
        graph.add_edge("planner", "action_llm")
        graph.add_conditional_edges(
            "action_llm",
            self._route_after_tool_call_llm,
            {"tool_executor": "tool_executor", "evolution_observer": "evolution_observer"},
        )
        graph.add_edge("tool_executor", "verifier")
        graph.add_conditional_edges(
            "verifier",
            self._route_after_verifier,
            {"action_llm": "action_llm", "evolution_observer": "evolution_observer"},
        )
        graph.add_edge("evolution_observer", "responder")
        graph.add_edge("responder", END)
        return graph.compile()

    def _prepare_metadata(self, metadata: Dict[str, Any], input_text: str = "") -> Dict[str, Any]:
        prepared = dict(metadata or {})
        prepared["agent_core_version"] = "phase1"
        prepared["budget_profile"] = "mimo_1m_deep"
        prepared["permission_mode"] = normalize_permission_mode(prepared.get("permission_mode", "full_access"))
        inferred_platform = self._infer_platform_from_text(input_text)
        prepared["platform"] = inferred_platform or self._normalize_platform(prepared.get("platform", "auto"))
        prepared["use_published_skills"] = self._as_bool(prepared.get("use_published_skills", False))
        prepared["cost_budget"] = self._budget(prepared).model_dump()
        prepared["cost_usage"] = self._usage(prepared).model_dump()
        prepared["model_route"] = get_llm_router().describe_routes()
        provider_warning = get_llm_router().validate_primary_provider()
        if provider_warning:
            prepared["model_route_warning"] = provider_warning
        return prepared

    async def _context_loader_node(self, state: AgentRuntimeState) -> AgentRuntimeState:
        metadata = self._prepare_metadata(state.get("metadata", {}), state.get("input_text", ""))
        budget = self._budget(metadata)
        usage = self._usage(metadata)
        permission_mode = metadata.get("permission_mode", "full_access")
        memory_context = await self._load_approved_memories(metadata)
        skill_context, skill_versions = await self._load_published_skill_rules(metadata)
        local_skill_context = self._load_local_skill_rules(metadata)
        combined_skill_context = skill_context + local_skill_context
        llm_tools = await tool_registry.list_llm_tools(self.db, self.user, permission_mode)

        await self._append_event(
            state["run_id"],
            "cost_budget_started",
            "已初始化 Agent Core Phase 1 深度推理预算",
            {"cost_budget": budget.model_dump(), "cost_usage": usage.model_dump()},
        )
        await self._append_event(
            state["run_id"],
            "memory_loaded",
            "已读取已批准记忆" if memory_context else "没有匹配的已批准记忆",
            {"count": len(memory_context), "memory_context": memory_context},
        )
        await self._append_event(
            state["run_id"],
            "skills_loaded",
            "已读取已发布 Skill 规则" if skill_context else "未启用或未匹配到已发布 Skill 规则",
            {
                "enabled": bool(metadata.get("use_published_skills", False)),
                "count": len(combined_skill_context),
                "database_skill_count": len(skill_context),
                "local_skill_count": len(local_skill_context),
                "skill_context": combined_skill_context,
                "skill_versions": skill_versions,
            },
        )
        await self._append_event(
            state["run_id"],
            "tools_loaded",
            "已加载可用工具 schema",
            {
                "count": len(llm_tools),
                "tools": [
                    {
                        "name": item.get("registry_name"),
                        "llm_name": item.get("function", {}).get("name"),
                        "policy": item.get("policy"),
                    }
                    for item in llm_tools
                ],
            },
        )
        await self._flush_events()
        return {
            "metadata": metadata,
            "cost_budget": budget.model_dump(),
            "cost_usage": usage.model_dump(),
            "memory_context": memory_context,
            "skill_context": combined_skill_context,
            "skill_versions": skill_versions,
            "llm_tools": llm_tools,
        }

    async def _planner_node(self, state: AgentRuntimeState) -> AgentRuntimeState:
        budget = AgentCostBudget.model_validate(state.get("cost_budget") or {})
        usage = AgentCostUsage.model_validate(state.get("cost_usage") or {})
        available_tools = [item.get("registry_name") for item in state.get("llm_tools", []) if item.get("registry_name")]

        if usage.llm_calls >= budget.max_llm_calls:
            task_plan = self._fallback_task_plan(state, available_tools, "已达到 LLM 调用预算，使用保守计划")
            plan = self._task_plan_to_steps(task_plan)
            return {"plan": plan, "task_plan": task_plan.model_dump()}

        messages = self._build_planner_messages(state, available_tools)
        input_chars = sum(len(str(message.content)) for message in messages)
        usage.llm_calls += 1
        usage.estimated_input_chars += input_chars
        await self._append_event(
            state["run_id"],
            "llm_call_started",
            "开始识别运营任务意图并生成工具链计划",
            {
                "model_route": get_llm_router().describe_routes().get("fast", {}),
                "llm_call_index": usage.llm_calls,
                "estimated_input_chars": input_chars,
                "purpose": "planner",
            },
        )

        try:
            structured_llm = get_llm_router().chat("fast").with_structured_output(AgentTaskPlan)
            parsed = await structured_llm.ainvoke(messages)
            task_plan = parsed if isinstance(parsed, AgentTaskPlan) else AgentTaskPlan.model_validate(parsed)
            task_plan = self._sanitize_task_plan(task_plan, available_tools, state.get("input_text", ""))
        except Exception as exc:
            await self._append_event(
                state["run_id"],
                "planner_fallback_used",
                "规划模型输出格式不稳定，已切换为保守计划",
                {"error": str(exc)},
            )
            task_plan = self._fallback_task_plan(state, available_tools, "已按当前任务生成保守计划")

        usage.estimated_output_chars += len(json.dumps(task_plan.model_dump(), ensure_ascii=False))
        plan = self._task_plan_to_steps(task_plan)
        await self._append_event(
            state["run_id"],
            "plan_created",
            "已识别运营意图并生成工具链计划",
            {"plan": plan, "task_plan": task_plan.model_dump(), "cost_usage": usage.model_dump()},
        )
        await self._append_event(
            state["run_id"],
            "cost_budget_updated",
            "Agent 成本预算已更新",
            {"cost_usage": usage.model_dump(), "cost_budget": budget.model_dump()},
        )
        await self._flush_events()
        return {"plan": plan, "task_plan": task_plan.model_dump(), "cost_usage": usage.model_dump()}

    async def _action_llm_node(self, state: AgentRuntimeState) -> AgentRuntimeState:
        metadata = state.get("metadata", {})
        budget = AgentCostBudget.model_validate(state.get("cost_budget") or {})
        usage = AgentCostUsage.model_validate(state.get("cost_usage") or {})
        tool_history = state.get("tool_history", [])
        task_plan = AgentTaskPlan.model_validate(state.get("task_plan") or {})

        explicit_tool = str(metadata.get("tool_name", "")).strip()
        if explicit_tool and not tool_history:
            payload = self._build_default_tool_payload(
                explicit_tool,
                metadata.get("tool_payload") or {},
                state.get("input_text", ""),
            )
            action = AgentAction(
                action_type="tool_call",
                tool_name=explicit_tool,
                tool_payload=self._inject_context_to_payload(explicit_tool, payload, state),
                reason="用户在工作台中指定了执行能力",
                reasoning_summary=f"你指定了能力「{self._tool_label(explicit_tool)}」，我会直接使用它处理当前任务。",
            )
            await self._append_event(
                state["run_id"],
                "tool_call_decided",
                "按用户指定能力生成工具调用",
                action.model_dump(),
            )
            await self._flush_events()
            return {
                "action": action.model_dump(),
                "selected_tool": action.tool_name,
                "tool_payload": action.tool_payload,
                "error_message": "",
            }

        if self._should_ask_for_missing_info(task_plan, tool_history, state.get("input_text", "")):
            question = self._build_missing_info_question(task_plan)
            action = AgentAction(
                action_type="ask_human",
                question=question,
                reason="规划阶段识别到关键业务信息缺失，需要先和用户确认",
                reasoning_summary="当前任务缺少会明显影响产出的业务信息，继续生成容易跑偏，所以先向你确认。",
            )
            await self._append_event(
                state["run_id"],
                "human_input_required",
                "需要补充关键信息后继续",
                {"question": question, "task_plan": task_plan.model_dump()},
            )
            await self._flush_events()
            return {
                "action": action.model_dump(),
                "selected_tool": "",
                "tool_payload": {},
                "error_message": "",
            }

        if usage.llm_calls >= budget.max_llm_calls:
            usage.budget_exceeded = True
            usage.stop_reason = "已达到 LLM 调用次数上限"
            action = AgentAction(action_type="budget_stop", reason=usage.stop_reason)
            await self._append_event(
                state["run_id"],
                "cost_budget_exceeded",
                "Agent 已达到 LLM 调用预算上限",
                {"cost_usage": usage.model_dump(), "cost_budget": budget.model_dump()},
            )
            await self._flush_events()
            return {"action": action.model_dump(), "cost_usage": usage.model_dump()}

        messages = self._build_action_messages(state)
        input_chars = sum(len(str(message.content)) for message in messages)
        usage.llm_calls += 1
        usage.estimated_input_chars += input_chars
        await self._append_event(
            state["run_id"],
            "llm_call_started",
            "开始进行工具调用决策",
            {
                "model_route": get_llm_router().describe_routes().get("fast", {}),
                "llm_call_index": usage.llm_calls,
                "estimated_input_chars": input_chars,
            },
        )

        try:
            action = await self._call_llm_for_action(state, messages)
            action = self._guard_unknown_tool_action(action, state)
            action = self._guard_repeated_failed_action(action, state.get("tool_history", []))
            action = self._guard_repeated_success_action(
                action,
                state.get("tool_history", []),
                state.get("input_text", ""),
            )
        except Exception as exc:
            action = AgentAction(
                action_type="ask_human",
                final_answer=f"当前模型无法稳定生成工具调用决策：{exc}",
                question="当前模型调用不稳定，请稍后重试或检查模型配置。",
                reason="tool_call_llm_failed",
            )

        usage.estimated_output_chars += len(json.dumps(action.model_dump(), ensure_ascii=False))
        await self._append_event(
            state["run_id"],
            "llm_call_finished",
            "工具调用决策已完成",
            {
                "action": action.model_dump(),
                "cost_usage": usage.model_dump(),
            },
        )
        await self._append_event(
            state["run_id"],
            "cost_budget_updated",
            "Agent 成本预算已更新",
            {"cost_usage": usage.model_dump(), "cost_budget": budget.model_dump()},
        )
        await self._flush_events()
        return {
            "action": action.model_dump(),
            "selected_tool": action.tool_name,
            "tool_payload": action.tool_payload,
            "cost_usage": usage.model_dump(),
            "error_message": "",
        }

    async def _tool_executor_node(self, state: AgentRuntimeState) -> AgentRuntimeState:
        action = AgentAction.model_validate(state.get("action") or {})
        budget = AgentCostBudget.model_validate(state.get("cost_budget") or {})
        usage = AgentCostUsage.model_validate(state.get("cost_usage") or {})
        selected_tool = action.tool_name
        tool_payload = self._inject_context_to_payload(selected_tool, action.tool_payload, state)

        if usage.tool_calls >= budget.max_tool_calls:
            usage.budget_exceeded = True
            usage.stop_reason = "已达到工具调用轮数上限"
            stop_action = AgentAction(action_type="budget_stop", reason=usage.stop_reason)
            await self._append_event(
                state["run_id"],
                "cost_budget_exceeded",
                "Agent 已达到工具调用预算上限",
                {"cost_usage": usage.model_dump(), "cost_budget": budget.model_dump()},
            )
            return {"action": stop_action.model_dump(), "cost_usage": usage.model_dump()}

        permission_mode = normalize_permission_mode(state.get("metadata", {}).get("permission_mode", "full_access"))
        await self._append_event(
            state["run_id"],
            "tool_started",
            "开始调用工具",
            {
                "tool_name": selected_tool,
                "display_name": self._tool_label(selected_tool),
                "tool_payload": tool_payload,
                "decision_reason": action.reason,
                "reasoning_summary": action.reasoning_summary or self._action_reasoning_summary(action),
            },
        )
        try:
            async def emit_tool_delta(content: str) -> None:
                text = str(content or "")
                if not text:
                    return
                await self._append_event(
                    state["run_id"],
                    "tool_delta",
                    "工具生成内容中",
                    {
                        "tool_name": selected_tool,
                        "display_name": self._tool_label(selected_tool),
                        "delta": text,
                    },
                )

            result = await tool_registry.execute_tool_call(
                db=self.db,
                user=self.user,
                tool_name=selected_tool,
                payload=tool_payload,
                run_id=state["run_id"],
                permission_mode=permission_mode,
                decision_reason=action.reason,
                reasoning_summary=action.reasoning_summary or self._action_reasoning_summary(action),
                on_delta=emit_tool_delta,
            )
            if result.get("status") == "approval_required":
                approval_payload = {
                    "tool_name": selected_tool,
                    "tool_payload": tool_payload,
                    "permission_mode": permission_mode,
                    "policy": result.get("policy", {}),
                    "reason": result.get("message", "该工具需要人工审批后执行"),
                    "decision_reason": action.reason,
                    "reasoning_summary": action.reasoning_summary or self._action_reasoning_summary(action),
                }
                await self._append_event(state["run_id"], "approval_required", "工具调用需要人工审批", approval_payload)
                await self._flush_events()
                return {
                    "approval_required": True,
                    "approval_payload": approval_payload,
                    "selected_tool": selected_tool,
                    "tool_payload": tool_payload,
                }

            persisted_contents = await self._persist_tool_outputs(
                run_id=state["run_id"],
                tool_name=selected_tool,
                tool_payload=tool_payload,
                tool_result=result,
                metadata=state.get("metadata", {}),
            )
            if persisted_contents:
                result = {
                    **result,
                    "persisted_content_pieces": persisted_contents,
                }

            usage.tool_calls += 1
            history = list(state.get("tool_history", []))
            history.append(
                {
                    "tool_name": selected_tool,
                    "payload": tool_payload,
                    "result": self._summarize_tool_result(result, budget.max_tool_result_chars),
                    "status": "success",
                    "reason": action.reason,
                    "reasoning_summary": action.reasoning_summary or self._action_reasoning_summary(action),
                }
            )
            await self._append_event(
                state["run_id"],
                "tool_finished",
                "工具调用完成",
                {
                    "tool_name": selected_tool,
                    "display_name": self._tool_label(selected_tool),
                    "reasoning_summary": action.reasoning_summary or self._action_reasoning_summary(action),
                    "input_summary": json.dumps(tool_payload, ensure_ascii=False, default=str)[:200],
                    "output_summary": json.dumps(result, ensure_ascii=False, default=str)[:200],
                    "result": result,
                    "artifact": self._extract_artifact(selected_tool, result),
                    "persisted_content_pieces": persisted_contents,
                    "cost_usage": usage.model_dump(),
                },
            )
            await self._flush_events()
            return {
                "tool_result": result,
                "tool_history": history,
                "loop_count": len(history),
                "cost_usage": usage.model_dump(),
                "error_message": "",
            }
        except Exception as exc:
            retry_count = int(state.get("retry_count", 0)) + 1
            history = list(state.get("tool_history", []))
            history.append(
                {
                    "tool_name": selected_tool,
                    "payload": tool_payload,
                    "result": {"error": str(exc)},
                    "status": "failed",
                    "reason": action.reason,
                    "reasoning_summary": action.reasoning_summary or self._action_reasoning_summary(action),
                }
            )
            await self._append_event(
                state["run_id"],
                "tool_failed",
                "工具调用失败",
                {
                    "tool_name": selected_tool,
                    "display_name": self._tool_label(selected_tool),
                    "tool_payload": tool_payload,
                    "error": str(exc),
                    "retry_count": retry_count,
                    "retry_budget": budget.max_tool_retries,
                    "reasoning_summary": action.reasoning_summary or self._action_reasoning_summary(action),
                    "next_step": "将带错误原因重新规划参数" if retry_count <= budget.max_tool_retries else "已达到重试上限",
                },
            )
            await self._flush_events()
            return {
                "tool_result": {},
                "tool_history": history,
                "error_message": str(exc),
                "retry_count": retry_count,
            }

    async def _verifier_node(self, state: AgentRuntimeState) -> AgentRuntimeState:
        if state.get("approval_required"):
            await self._append_event(
                state["run_id"],
                "verification_waiting",
                "等待人工审批，暂不校验工具结果",
                state.get("approval_payload", {}),
            )
            return {"verified": False}

        budget = AgentCostBudget.model_validate(state.get("cost_budget") or {})
        usage = AgentCostUsage.model_validate(state.get("cost_usage") or {})
        error_message = state.get("error_message", "")
        retry_count = int(state.get("retry_count", 0))
        loop_count = int(state.get("loop_count", 0))

        if error_message and retry_count >= budget.max_tool_retries:
            action = AgentAction(action_type="final_answer", final_answer=f"工具调用失败，已停止重试：{error_message}", reason="tool_retry_limit")
            return {"verified": False, "action": action.model_dump()}

        if error_message:
            await self._append_event(
                state["run_id"],
                "tool_retry_planned",
                "工具调用失败，准备让模型修正参数后重试",
                {"error": error_message, "retry_count": retry_count, "retry_budget": budget.max_tool_retries},
            )
            return {"verified": False}

        if self._topic_request_satisfied(state.get("tool_history", []), state.get("input_text", "")):
            final_answer = self._format_tool_history_result(state.get("tool_history", []))
            action = AgentAction(
                action_type="final_answer",
                final_answer=final_answer,
                reason="topic_request_satisfied",
                reasoning_summary="当前任务只要求生成选题，候选选题已经产出，我会停止继续调用能力。",
            )
            await self._append_event(
                state["run_id"],
                "task_satisfied",
                "选题任务已满足，准备生成最终答复",
                {"reason": action.reason, "reasoning_summary": action.reasoning_summary},
            )
            return {"verified": True, "action": action.model_dump()}

        if loop_count >= budget.max_tool_calls:
            usage.budget_exceeded = True
            usage.stop_reason = "已达到工具调用轮数上限"
            action = AgentAction(action_type="budget_stop", reason=usage.stop_reason)
            await self._append_event(
                state["run_id"],
                "cost_budget_exceeded",
                "Agent 已达到工具调用轮数上限",
                {"cost_usage": usage.model_dump(), "cost_budget": budget.model_dump()},
            )
            return {"verified": True, "action": action.model_dump(), "cost_usage": usage.model_dump()}

        await self._append_event(
            state["run_id"],
            "verification_finished",
            "工具结果已进入下一轮推理",
            {"verified": not bool(error_message), "loop_count": loop_count, "retry_count": retry_count},
        )
        await self._flush_events()
        return {"verified": not bool(error_message)}

    async def _evolution_observer_node(self, state: AgentRuntimeState) -> AgentRuntimeState:
        history = state.get("tool_history", [])
        observation = {
            "completed": (
                not bool(state.get("error_message"))
                and not bool(state.get("approval_required"))
                and AgentAction.model_validate(state.get("action") or {"action_type": "final_answer"}).action_type != "ask_human"
            ),
            "approval_blocked": bool(state.get("approval_required")),
            "waiting_user_input": AgentAction.model_validate(state.get("action") or {"action_type": "final_answer"}).action_type == "ask_human",
            "missing_business_context": not bool(state.get("metadata", {}).get("campaign_id") or state.get("metadata", {}).get("content_piece_id")),
            "failed_tool_calls": sum(1 for item in history if item.get("status") == "failed"),
            "tool_call_count": len(history),
            "used_memory": bool(state.get("memory_context")),
            "used_skill": bool(state.get("skill_context")),
            "budget_exceeded": bool(AgentCostUsage.model_validate(state.get("cost_usage") or {}).budget_exceeded),
        }
        await self._append_event(
            state["run_id"],
            "run_observation_created",
            "已生成低成本自进化观察",
            observation,
        )
        await self._flush_events()
        return {"run_observation": observation}

    async def _responder_node(self, state: AgentRuntimeState) -> AgentRuntimeState:
        action = AgentAction.model_validate(state.get("action") or {"action_type": "final_answer"})
        if state.get("approval_required"):
            final_output = "任务已暂停，等待人工确认后继续执行。"
        elif action.action_type == "final_answer" and action.final_answer:
            final_output = action.final_answer
        elif action.action_type == "ask_human":
            final_output = action.question or "我需要更多业务信息才能继续。"
        elif action.action_type in {"budget_stop", "stop_due_to_budget"}:
            final_output = self._build_budget_stop_output(state)
        elif state.get("tool_history"):
            final_output = self._format_tool_history_result(state["tool_history"])
        elif state.get("error_message"):
            final_output = f"任务执行失败：{state['error_message']}"
        else:
            final_output = "当前没有足够信息或可用能力继续执行。"

        final_output = self._append_final_evidence_note(final_output, state.get("tool_history", []))
        await self._append_event(state["run_id"], "response_created", "Agent Core Phase 1 已生成最终答复", {"final_output": final_output})
        await self._flush_events()
        return {"final_output": final_output}

    def _route_after_tool_call_llm(self, state: AgentRuntimeState) -> str:
        action = AgentAction.model_validate(state.get("action") or {"action_type": "final_answer"})
        if action.action_type == "tool_call" and action.tool_name:
            return "tool_executor"
        return "evolution_observer"

    def _route_after_verifier(self, state: AgentRuntimeState) -> str:
        if state.get("approval_required"):
            return "evolution_observer"
        action = AgentAction.model_validate(state.get("action") or {"action_type": "final_answer"})
        if action.action_type in {"final_answer", "ask_human", "budget_stop", "stop_due_to_budget"}:
            return "evolution_observer"
        return "action_llm"

    async def _call_llm_for_action(self, state: AgentRuntimeState, messages: List[Any]) -> AgentAction:
        tools = [
            {"type": item["type"], "function": item["function"]}
            for item in state.get("llm_tools", [])
            if item.get("type") == "function" and item.get("function")
        ]
        tool_name_by_llm_name = {
            item.get("function", {}).get("name"): item.get("registry_name")
            for item in state.get("llm_tools", [])
            if item.get("function", {}).get("name") and item.get("registry_name")
        }
        if tools:
            try:
                response = await get_llm_router().chat("fast").bind_tools(tools).ainvoke(messages)
                parsed = self._parse_tool_call_response(response, tool_name_by_llm_name)
                if parsed is not None:
                    return parsed
            except Exception as exc:
                await self._append_event(
                    state["run_id"],
                    "tool_call_native_failed",
                    "原生 tool calling 失败，切换 JSON fallback",
                    {"error": str(exc)},
                )

        structured_llm = get_llm_router().chat("fast").with_structured_output(AgentAction)
        parsed = await structured_llm.ainvoke(messages)
        if isinstance(parsed, AgentAction):
            return self._normalize_action_tool_name(parsed, tool_name_by_llm_name)
        return self._normalize_action_tool_name(AgentAction.model_validate(parsed), tool_name_by_llm_name)

    def _parse_tool_call_response(
        self,
        response: Any,
        tool_name_by_llm_name: Dict[str, str],
    ) -> Optional[AgentAction]:
        tool_calls = getattr(response, "tool_calls", None) or []
        if tool_calls:
            call = tool_calls[0]
            name = call.get("name") if isinstance(call, dict) else getattr(call, "name", "")
            args = call.get("args") if isinstance(call, dict) else getattr(call, "args", {})
            registry_name = tool_name_by_llm_name.get(str(name or "")) or tool_registry.from_llm_tool_name(name)
            return AgentAction(
                action_type="tool_call",
                tool_name=registry_name,
                tool_payload=args if isinstance(args, dict) else {},
                reason="模型通过原生 tool calling 选择该工具",
                reasoning_summary=f"模型根据当前任务和可用能力，选择调用「{self._tool_label(registry_name)}」。",
            )

        content = str(getattr(response, "content", "") or "").strip()
        if not content:
            return None
        try:
            return AgentAction.model_validate(json.loads(self._strip_json_fence(content)))
        except Exception:
            return AgentAction(action_type="final_answer", final_answer=content, reason="模型直接返回文本")

    def _normalize_action_tool_name(
        self,
        action: AgentAction,
        tool_name_by_llm_name: Dict[str, str],
    ) -> AgentAction:
        """Map OpenAI-compatible tool names back to registry names."""
        if action.action_type == "tool_call" and action.tool_name in tool_name_by_llm_name:
            action.tool_name = tool_name_by_llm_name[action.tool_name]
        if not action.reasoning_summary:
            action.reasoning_summary = self._action_reasoning_summary(action)
        return action

    def _action_reasoning_summary(self, action: AgentAction) -> str:
        """Return a short user-visible decision summary, not hidden chain-of-thought."""
        if action.action_type == "tool_call" and action.tool_name:
            label = self._tool_label(action.tool_name)
            if action.reason:
                return f"我准备调用「{label}」：{action.reason}"
            return f"我准备调用「{label}」来推进当前任务。"
        if action.action_type == "ask_human":
            return action.reason or "当前缺少关键信息，需要先向你确认。"
        if action.action_type in {"budget_stop", "stop_due_to_budget"}:
            return action.reason or "已达到本次运行预算，先保留当前结果。"
        if action.action_type == "final_answer":
            return action.reason or "当前信息已经足够生成答复。"
        return action.reason or ""

    def _guard_repeated_failed_action(
        self,
        action: AgentAction,
        tool_history: List[Dict[str, Any]],
    ) -> AgentAction:
        """Stop exact duplicate retries after a failed tool call."""
        if action.action_type != "tool_call":
            return action
        latest_failure = self._latest_tool_failure(tool_history)
        if not latest_failure:
            return action
        if action.tool_name != latest_failure.get("tool_name"):
            return action
        if action.tool_payload != latest_failure.get("payload"):
            return action
        return AgentAction(
            action_type="ask_human",
            question=(
                "我尝试修正工具参数时发现模型仍在重复同一组失败参数。"
                "请补充更明确的业务输入，或调整执行能力后再继续。"
            ),
            reason="repeated_failed_tool_payload",
            reasoning_summary="工具参数连续失败且没有被有效修正，继续自动重试价值不高，需要你补充信息。",
        )

    def _guard_unknown_tool_action(self, action: AgentAction, state: AgentRuntimeState) -> AgentAction:
        """Convert hallucinated tool names into final answers or safe stops."""
        if action.action_type != "tool_call" or not action.tool_name:
            return action
        available = {
            str(item.get("registry_name") or "")
            for item in state.get("llm_tools", [])
            if item.get("registry_name")
        }
        if action.tool_name in available:
            return action

        payload = dict(action.tool_payload or {})
        content = str(
            payload.get("content")
            or payload.get("final_answer")
            or payload.get("answer")
            or action.final_answer
            or ""
        ).strip()
        if payload.get("action_type") == "final_answer" and content:
            return AgentAction(
                action_type="final_answer",
                final_answer=content,
                reason="模型返回了最终答复但误用了工具调用格式",
                reasoning_summary="模型已经给出可用答复，我会把它作为最终结果处理，不再调用不存在的能力。",
            )

        if state.get("tool_history"):
            return AgentAction(
                action_type="final_answer",
                final_answer=self._format_tool_history_result(state.get("tool_history", [])),
                reason=f"模型选择了未注册能力：{action.tool_name}",
                reasoning_summary="模型选择了不存在的能力，我会停止调用并整理已有结果。",
            )

        return AgentAction(
            action_type="ask_human",
            question=f"当前模型选择了未注册能力「{action.tool_name}」。请换一种说法，或在能力连接里启用对应工具后再执行。",
            reason="unknown_tool_name",
            reasoning_summary="模型选择了不存在的能力，继续执行会失败，需要先确认可用能力。",
        )

    def _guard_repeated_success_action(
        self,
        action: AgentAction,
        tool_history: List[Dict[str, Any]],
        input_text: str = "",
    ) -> AgentAction:
        """Finish instead of repeating a successful call or over-running topic-only tasks."""
        if action.action_type != "tool_call":
            return action

        if action.tool_name == "content.plan_topics" and self._topic_request_satisfied(tool_history, input_text):
            return AgentAction(
                action_type="final_answer",
                final_answer=self._format_tool_history_result(tool_history),
                reason="选题任务已完成",
                reasoning_summary="当前任务只要求生成选题，候选选题已经产出，我会停止继续调用能力。",
            )

        for item in reversed(tool_history or []):
            if item.get("status") != "success":
                continue
            if action.tool_name == item.get("tool_name") and action.tool_payload == item.get("payload"):
                return AgentAction(
                    action_type="final_answer",
                    final_answer=self._format_tool_history_result(tool_history),
                    reason="已完成相同能力调用，避免重复执行",
                    reasoning_summary="这个能力已经用相同参数成功执行过，我会整理当前结果，避免重复生成。",
                )
        return action

    def _build_action_messages(self, state: AgentRuntimeState) -> List[Any]:
        budget = AgentCostBudget.model_validate(state.get("cost_budget") or {})
        usage = AgentCostUsage.model_validate(state.get("cost_usage") or {})
        tools = [
            {
                "name": item.get("registry_name"),
                "llm_name": item.get("function", {}).get("name"),
                "description": item.get("function", {}).get("description"),
                "schema": item.get("function", {}).get("parameters"),
            }
            for item in state.get("llm_tools", [])
        ]
        payload = {
            "user_task": state.get("input_text", ""),
            "platform": state.get("metadata", {}).get("platform", "auto"),
            "platform_instruction": self._platform_instruction(state.get("metadata", {}).get("platform", "auto")),
            "plan": state.get("plan", []),
            "task_plan": state.get("task_plan", {}),
            "memory_context": state.get("memory_context", [])[:5],
            "skill_context": state.get("skill_context", [])[:3],
            "tools": tools,
            "tool_history": state.get("tool_history", []),
            "latest_tool_failure": self._latest_tool_failure(state.get("tool_history", [])),
            "cost_budget": budget.model_dump(),
            "cost_usage": usage.model_dump(),
            "sandbox_policy": {
                "mode": "e2b_only",
                "local_shell": "disabled",
                "skill_persistence_dir": "~/.self_media_agent/skills/",
            },
        }
        user_payload = json.dumps(payload, ensure_ascii=False, default=str)
        if len(user_payload) > budget.max_input_chars:
            user_payload = user_payload[: budget.max_input_chars] + "\n...[已按成本预算截断]"

        system_prompt = (
            "你是企业级自媒体运营 Agent。你必须基于可用工具 schema 决定下一步，不能臆造工具。\n"
            "目标是在防止死循环的前提下做充分推理，必要时可以多轮调用工具。\n"
            "plan/task_plan 只能作为背景参考，不是固定流程；每一轮都要结合用户任务、工具历史和最新结果重新判断下一步。\n"
            "如需调用工具，优先使用原生 tool call；如果不能使用 tool call，则返回严格 JSON："
            "{\"action_type\":\"tool_call\",\"tool_name\":\"content.plan_topics\",\"tool_payload\":{},"
            "\"reason\":\"...\",\"reasoning_summary\":\"用一句话说明为什么这样做\"}。\n"
            "reasoning_summary 是给运营人员看的简短决策摘要，不要输出隐藏思维链或长篇推理过程。\n"
            "如果 latest_tool_failure 不为空，必须先分析失败原因，并优先修正同一工具的参数；"
            "只有确认该工具不适合时，才换工具或向用户追问。不要原样重复失败 payload。\n"
            "如果已经足够回答，返回 action_type=final_answer。如果缺少关键业务信息，返回 ask_human。"
            "如果预算不足或继续执行价值不高，返回 budget_stop。"
        )
        return [SystemMessage(content=system_prompt), HumanMessage(content=user_payload)]

    def _build_planner_messages(self, state: AgentRuntimeState, available_tools: List[str]) -> List[Any]:
        """Build the structured planning prompt before the tool loop starts."""
        budget = AgentCostBudget.model_validate(state.get("cost_budget") or {})
        tool_summaries = [
            {
                "name": item.get("registry_name"),
                "description": item.get("function", {}).get("description", ""),
                "schema": item.get("function", {}).get("parameters", {}),
                "policy": item.get("policy", {}),
            }
            for item in state.get("llm_tools", [])
            if item.get("registry_name") in set(available_tools)
        ]
        payload = {
            "user_task": state.get("input_text", ""),
            "available_tools": tool_summaries,
            "memory_context": state.get("memory_context", [])[:5],
            "skill_context": state.get("skill_context", [])[:3],
            "metadata": {
                "permission_mode": state.get("metadata", {}).get("permission_mode", "full_access"),
                "platform": state.get("metadata", {}).get("platform", "auto"),
                "platform_instruction": self._platform_instruction(state.get("metadata", {}).get("platform", "auto")),
                "campaign_linked": bool(state.get("metadata", {}).get("campaign_id")),
                "content_record_linked": bool(state.get("metadata", {}).get("content_piece_id")),
                "explicit_tool": state.get("metadata", {}).get("tool_name", ""),
            },
        }
        user_payload = json.dumps(payload, ensure_ascii=False, default=str)
        if len(user_payload) > budget.max_input_chars:
            user_payload = user_payload[: budget.max_input_chars] + "\n...[已按上下文预算截断]"

        system_prompt = (
            "你是自进化自媒体运营 Agent 的任务规划器，负责把运营人员的自然语言需求转成可执行计划。\n"
            "必须只使用 available_tools 中存在的工具名，不要编造工具。\n"
            "请识别 task_intent、objective、suggested_tool_sequence、missing_information、completion_criteria、operator_summary。\n"
            "missing_information 只填写不补就无法继续的关键缺口；目标人群、语气、平台细节如果只是优化项，不要写入。\n"
            "如果已有信息足以先做初版，请让 missing_information 为空，并给出最短可行工具链。\n"
            "遇到真实关键缺口时，要像协作式开发一样先和用户确认，不要凭空补业务事实。\n"
            "意图只能选：content_ops、content_research、asset_lookup、history_review、general_answer、unknown。"
        )
        return [SystemMessage(content=system_prompt), HumanMessage(content=user_payload)]

    def _sanitize_task_plan(
        self,
        task_plan: AgentTaskPlan,
        available_tools: List[str],
        input_text: str = "",
    ) -> AgentTaskPlan:
        """Keep model-generated plans inside the registered tool boundary."""
        available_set = {str(name) for name in available_tools if name}
        sequence: List[str] = []
        for tool_name in task_plan.suggested_tool_sequence:
            normalized = str(tool_name or "").strip()
            if normalized in available_set and normalized not in sequence:
                sequence.append(normalized)

        if not sequence:
            sequence = self._infer_tool_sequence(task_plan.task_intent, task_plan.objective, available_set)

        task_intent = task_plan.task_intent
        if task_intent == "unknown":
            task_intent = self._infer_task_intent(task_plan.objective or "")

        plan_text = "\n".join(
            [
                str(input_text or ""),
                str(task_plan.objective or ""),
                str(task_plan.operator_summary or ""),
                "；".join(task_plan.completion_criteria or []),
            ]
        )
        sequence = self._expand_full_content_sequence(task_intent, sequence, plan_text, available_set)
        sequence = self._prepend_trend_fetch_for_topic_planning(sequence, available_set, plan_text)
        sequence = self._prepend_history_lookup_for_topic_planning(sequence, available_set)

        return AgentTaskPlan(
            task_intent=task_intent,
            objective=str(task_plan.objective or "").strip()[:800],
            suggested_tool_sequence=sequence[:6],
            missing_information=self._compact_text_list(task_plan.missing_information, limit=5, max_chars=80),
            completion_criteria=self._compact_text_list(task_plan.completion_criteria, limit=5, max_chars=100),
            operator_summary=str(task_plan.operator_summary or "").strip()[:500],
        )

    def _fallback_task_plan(
        self,
        state: AgentRuntimeState,
        available_tools: List[str],
        reason: str = "",
    ) -> AgentTaskPlan:
        """Create a conservative plan when the planning model is unavailable."""
        text = str(state.get("input_text", "") or "").strip()
        available_set = {str(name) for name in available_tools if name}
        explicit_tool = str(state.get("metadata", {}).get("tool_name", "") or "").strip()
        intent = self._infer_task_intent(text)
        sequence = [explicit_tool] if explicit_tool in available_set else self._infer_tool_sequence(intent, text, available_set)
        sequence = self._expand_full_content_sequence(intent, sequence, text, available_set)
        sequence = self._prepend_trend_fetch_for_topic_planning(sequence, available_set, text)
        sequence = self._prepend_history_lookup_for_topic_planning(sequence, available_set)

        missing_information: List[str] = []
        if intent == "unknown":
            missing_information.append("你希望完成的具体运营目标")
        elif intent in {"content_ops", "content_research"} and not self._has_actionable_business_context(text):
            missing_information.append("业务主题、产品/服务或内容方向")

        criteria = ["产出可直接给运营人员判断下一步的结果"]
        if sequence:
            criteria.append("工具调用结果清晰可追溯")

        summary = reason or "已按当前输入生成保守执行计划"
        if text:
            summary = f"{summary}：{text[:120]}"
        return AgentTaskPlan(
            task_intent=intent,
            objective=text or "等待用户补充运营任务",
            suggested_tool_sequence=sequence[:6],
            missing_information=missing_information,
            completion_criteria=criteria,
            operator_summary=summary[:500],
        )

    def _task_plan_to_steps(self, task_plan: AgentTaskPlan) -> List[str]:
        """Convert a structured task plan into operator-readable steps."""
        intent_labels = {
            "content_ops": "内容运营",
            "content_research": "趋势/内容调研",
            "asset_lookup": "素材查询",
            "history_review": "历史复盘",
            "general_answer": "直接答复",
            "unknown": "待确认",
        }
        steps = [f"任务意图：{intent_labels.get(task_plan.task_intent, '待确认')}"]
        summary = task_plan.operator_summary or task_plan.objective
        if summary:
            steps.append(f"任务目标：{summary}")
        if task_plan.suggested_tool_sequence:
            tool_names = [self._tool_label(name) for name in task_plan.suggested_tool_sequence]
            steps.append("拟调用能力：" + " -> ".join(tool_names))
        else:
            steps.append("拟执行方式：无需调用工具，直接整理答复")
        if task_plan.missing_information:
            steps.append("需要先确认：" + "；".join(task_plan.missing_information))
        else:
            steps.append("信息状态：可先按当前信息执行初版")
        if task_plan.completion_criteria:
            steps.append("完成标准：" + "；".join(task_plan.completion_criteria[:3]))
        return steps

    def _should_ask_for_missing_info(
        self,
        task_plan: AgentTaskPlan,
        tool_history: List[Dict[str, Any]],
        input_text: str = "",
    ) -> bool:
        """Ask the operator only when the missing information is a true blocker."""
        if tool_history or not task_plan.missing_information:
            return False
        text = str(input_text or "")
        if any(marker in text for marker in ["先按已有信息", "先出初版", "不用问", "不要追问"]):
            return False
        if task_plan.task_intent == "general_answer":
            return False

        blockers = {
            "业务",
            "产品",
            "服务",
            "主题",
            "方向",
            "目标",
            "平台",
            "素材",
            "正文",
            "文章",
            "选题",
            "查询词",
            "关键词",
            "账号",
        }
        optional_markers = {"可选", "建议", "最好", "优化", "补充会更好"}
        for item in task_plan.missing_information:
            normalized = str(item or "").strip()
            if not normalized or any(marker in normalized for marker in optional_markers):
                continue
            if task_plan.task_intent == "unknown" or any(keyword in normalized for keyword in blockers):
                return True
        return False

    def _build_missing_info_question(self, task_plan: AgentTaskPlan) -> str:
        """Build a concise Chinese question for operator collaboration."""
        items = self._compact_text_list(task_plan.missing_information, limit=3, max_chars=80)
        if not items:
            return "我还缺少关键业务信息。请补充目标、主题或素材后，我再继续执行。"

        lines = [f"{index}. {item}" for index, item in enumerate(items, start=1)]
        objective = f"（当前目标：{task_plan.objective}）" if task_plan.objective else ""
        return (
            f"我先停一下{objective}，这里有几项不确认就容易跑偏：\n"
            + "\n".join(lines)
            + "\n请补充这些信息；如果你想先看粗版，也可以直接说“先按已有信息做初版”。"
        )

    def _infer_task_intent(self, text: str) -> str:
        lowered = text.lower()
        if any(keyword in text for keyword in ["历史", "复盘", "指标", "数据表现", "效果"]):
            return "history_review"
        if any(keyword in text for keyword in ["素材", "资料", "案例库", "图片库"]):
            return "asset_lookup"
        if self._is_trend_reference_request(text):
            return "content_research"
        if any(keyword in text for keyword in ["选题", "文案", "草稿", "小红书", "配图", "视觉", "生图", "内容", "运营"]):
            return "content_ops"
        if any(keyword in lowered for keyword in ["topic", "draft", "copy", "content", "campaign"]):
            return "content_ops"
        if len(text.strip()) < 6:
            return "unknown"
        return "general_answer"

    def _infer_tool_sequence(self, intent: str, text: str, available_tools: set[str]) -> List[str]:
        wanted: List[str] = []
        if intent == "asset_lookup":
            wanted = ["content.asset_lookup"]
        elif intent == "history_review":
            wanted = ["content.search_history"]
        elif intent == "content_research":
            wanted = ["content.fetch_trends", "content.search_history", "content.plan_topics"]
        elif intent == "content_ops":
            if any(keyword in text for keyword in ["生图", "生成图片", "生成配图"]):
                wanted = ["content.extract_visual_payload", "content.generate_image"]
            elif any(keyword in text for keyword in ["视觉", "配图", "海报", "封面"]):
                wanted = ["content.extract_visual_payload"]
            elif any(keyword in text for keyword in ["草稿", "文案", "写一篇", "写文"]):
                wanted = ["content.write_draft"]
            elif "选题" in text:
                wanted = ["content.search_history", "content.plan_topics"]
            else:
                wanted = ["content.search_history", "content.plan_topics", "content.write_draft", "content.extract_visual_payload"]

        return [tool_name for tool_name in wanted if tool_name in available_tools]

    def _expand_full_content_sequence(
        self,
        intent: str,
        sequence: List[str],
        text: str,
        available_tools: set[str],
    ) -> List[str]:
        """Expand explicit full-content requests into the existing content tool chain."""
        if intent != "content_ops" or not self._is_full_content_request(text):
            return sequence

        wanted = [
            "content.search_history",
            "content.plan_topics",
            "content.write_draft",
            "content.extract_visual_payload",
        ]
        if self._wants_image_output(text):
            wanted.append("content.generate_image")
        expanded = [tool_name for tool_name in wanted if tool_name in available_tools]
        return expanded or sequence

    def _is_full_content_request(self, text: str) -> bool:
        normalized = str(text or "")
        if any(marker in normalized for marker in ["只要选题", "仅选题", "只生成选题", "只出选题"]):
            return False
        return any(
            marker in normalized
            for marker in [
                "完整",
                "全流程",
                "整套",
                "一条笔记",
                "一篇笔记",
                "小红书笔记",
                "小红书内容",
                "图文",
                "成稿",
                "从选题到",
                "选题到",
            ]
        )

    def _wants_image_output(self, text: str) -> bool:
        normalized = str(text or "")
        return any(
            marker in normalized
            for marker in ["配图", "生图", "生成图片", "生成配图", "出图", "封面", "海报", "图文", "图片"]
        )

    def _topic_request_satisfied(self, tool_history: List[Dict[str, Any]], input_text: str) -> bool:
        text = str(input_text or "")
        if "选题" not in text:
            return False
        if any(keyword in text for keyword in ["草稿", "文案", "写一篇", "写文", "视觉", "配图", "生图", "图片", "完整", "全流程", "图文"]):
            return False
        return any(
            item.get("status") == "success" and item.get("tool_name") == "content.plan_topics"
            for item in tool_history or []
        )

    def _has_actionable_business_context(self, text: str) -> bool:
        stripped = text.strip()
        vague_phrases = ["帮我运营", "写一篇", "做内容", "生成文案", "做小红书", "出选题"]
        if any(phrase in stripped and len(stripped) <= len(phrase) + 4 for phrase in vague_phrases):
            return False
        return len(stripped) >= 6

    def _compact_text_list(self, values: List[str], limit: int, max_chars: int) -> List[str]:
        compacted: List[str] = []
        for value in values or []:
            text = str(value or "").strip()
            if not text or text in compacted:
                continue
            compacted.append(text[:max_chars])
            if len(compacted) >= limit:
                break
        return compacted

    def _tool_label(self, tool_name: str) -> str:
        labels = {
            "content.fetch_trends": "查询今日热点/爆款参考",
            "content.plan_topics": "生成选题",
            "content.write_draft": "撰写草稿",
            "content.extract_visual_payload": "提取视觉要点",
            "content.generate_image": "生成配图",
            "content.search_history": "搜索历史内容",
            "content.asset_lookup": "查询素材资产",
        }
        return labels.get(tool_name, tool_name)

    def _extract_artifact(self, tool_name: str, result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if tool_name == "content.plan_topics":
            topics = result.get("topics") or []
            if topics:
                return {
                    "type": "topics",
                    "items": topics,
                    "topic_evidence": result.get("topic_evidence", []),
                }
        elif tool_name == "content.fetch_trends":
            items = result.get("items") or []
            if items:
                return {
                    "type": "trend_reference",
                    "items": items,
                    "summary": result.get("summary", ""),
                    "evidence_links": result.get("evidence_links", []),
                    "source_health": result.get("source_health", []),
                    "queried_sources": result.get("queried_sources", []),
                    "source_warnings": result.get("source_warnings", []),
                }
        elif tool_name == "content.write_draft":
            content = result.get("article_content") or ""
            if content:
                return {"type": "draft", "content": content}
        elif tool_name == "content.extract_visual_payload":
            points = result.get("visual_points") or []
            if points:
                return {"type": "visual_brief", "items": points}
        elif tool_name == "content.generate_image":
            url = result.get("url") or ""
            if url:
                return {"type": "image", "url": url}
        return None

    def _prepend_history_lookup_for_topic_planning(
        self,
        sequence: List[str],
        available_tools: set[str],
    ) -> List[str]:
        """Use history lookup as context before topic planning when possible."""
        if "content.plan_topics" not in sequence:
            return sequence
        if "content.search_history" not in available_tools:
            return sequence
        if "content.search_history" in sequence:
            return sequence
        index = sequence.index("content.plan_topics")
        return sequence[:index] + ["content.search_history"] + sequence[index:]

    def _prepend_trend_fetch_for_topic_planning(
        self,
        sequence: List[str],
        available_tools: set[str],
        text: str,
    ) -> List[str]:
        """Fetch compliant trend references before topic planning for trend-led tasks."""
        if "content.plan_topics" not in sequence:
            return sequence
        if "content.fetch_trends" not in available_tools or "content.fetch_trends" in sequence:
            return sequence
        if not self._is_trend_reference_request(text):
            return sequence
        index = sequence.index("content.search_history") if "content.search_history" in sequence else sequence.index("content.plan_topics")
        return sequence[:index] + ["content.fetch_trends"] + sequence[index:]

    def _is_trend_reference_request(self, text: str) -> bool:
        normalized = str(text or "")
        return any(
            keyword in normalized
            for keyword in ["今天爆款", "参考爆款", "爆款", "热点", "趋势", "竞品", "最近火", "最近热门", "热榜", "流行"]
        )

    def _first_topic_from_result(self, result: Dict[str, Any]) -> str:
        topics = result.get("topics")
        if isinstance(topics, list):
            for topic in topics:
                text = str(topic or "").strip()
                if text:
                    return text
        return ""

    def _first_topic_from_history(self, tool_history: List[Dict[str, Any]]) -> str:
        for item in tool_history:
            if item.get("tool_name") != "content.plan_topics" or item.get("status") != "success":
                continue
            topic = self._first_topic_from_result(dict(item.get("result") or {}))
            if topic:
                return topic
        return ""

    def _compact_result_text(self, result: Dict[str, Any]) -> str:
        if not result:
            return ""
        for key in ["article_content", "message", "summary", "url"]:
            value = str(result.get(key) or "").strip()
            if value:
                return value[:6000]
        return json.dumps(result, ensure_ascii=False, default=str)[:6000]

    def _history_context_for_topic_planning(self, tool_history: List[Dict[str, Any]]) -> str:
        """Summarize historical content performance for topic planning."""
        history_result: Dict[str, Any] = {}
        for item in reversed(tool_history):
            if item.get("tool_name") == "content.search_history" and item.get("status") == "success":
                history_result = dict(item.get("result") or {})
                break
        if not history_result:
            return ""

        results = history_result.get("results") or []
        if not isinstance(results, list) or not results:
            return str(history_result.get("message") or "")[:600]

        scored: List[tuple[float, Dict[str, Any]]] = []
        unscored: List[Dict[str, Any]] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            metrics = item.get("latest_metrics") or {}
            signal = item.get("performance_signal") or {}
            score = float(signal.get("score") or 0)
            if not score:
                score = float(metrics.get("engagement_rate") or 0) + float(metrics.get("conversion_rate") or 0) * 3
            if metrics or signal:
                scored.append((score, item))
            else:
                unscored.append(item)

        scored.sort(key=lambda pair: pair[0], reverse=True)
        lines: List[str] = []
        for label, items in [("高表现参考", scored[:3]), ("低表现提醒", scored[-2:] if len(scored) > 3 else [])]:
            for score, item in items:
                metrics = item.get("latest_metrics") or {}
                signal = item.get("performance_signal") or {}
                lines.append(
                    f"- {label}: 《{item.get('title') or item.get('topic') or '未命名'}》"
                    f"，反馈 {signal.get('label') or '未分级'}"
                    f"，互动率 {float(metrics.get('engagement_rate') or 0):.2%}"
                    f"，转化率 {float(metrics.get('conversion_rate') or 0):.2%}"
                    f"，主题 {item.get('topic') or '未记录'}"
                    f"，建议 {signal.get('recommendation') or '参考其表达效果'}"
                )
        for item in unscored[:2]:
            lines.append(f"- 可参考内容: 《{item.get('title') or item.get('topic') or '未命名'}》，主题 {item.get('topic') or '未记录'}")
        return "\n".join(lines)[:3000]

    def _trend_context_for_topic_planning(self, tool_history: List[Dict[str, Any]]) -> str:
        """Summarize compliant trend references for topic planning."""
        trend_result: Dict[str, Any] = {}
        for item in reversed(tool_history):
            if item.get("tool_name") == "content.fetch_trends" and item.get("status") == "success":
                trend_result = dict(item.get("result") or {})
                break
        if not trend_result:
            return ""

        items = trend_result.get("items") or []
        warnings = trend_result.get("source_warnings") or []
        lines = ["合规趋势参考，仅作为选题依据，不要声称来自受限平台爬取："]
        if isinstance(items, list) and items:
            for index, item in enumerate(items[:8], start=1):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                source = str(item.get("source") or "未知来源").strip()
                url = str(item.get("url") or "").strip()
                summary = str(item.get("summary") or "").strip()
                if title:
                    link_text = f" 链接：{url}" if url else ""
                    lines.append(f"{index}. 《{title}》 来源：{source}{link_text} 摘要：{summary[:120]}")
        else:
            lines.append(str(trend_result.get("summary") or "趋势源没有返回可用内容。")[:600])

        if isinstance(warnings, list) and warnings:
            lines.append("趋势源告警：" + "；".join(str(item.get("reason") if isinstance(item, dict) else item)[:100] for item in warnings[:3]))
        return "\n".join(lines)[:3000]

    def _latest_tool_failure(self, tool_history: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Return the latest failed tool call for model-side parameter repair."""
        for item in reversed(tool_history or []):
            if item.get("status") != "failed":
                continue
            return {
                "tool_name": item.get("tool_name", ""),
                "payload": item.get("payload", {}),
                "error": (item.get("result") or {}).get("error", ""),
                "reason": item.get("reason", ""),
            }
        return {}

    async def _persist_tool_outputs(
        self,
        run_id: uuid.UUID,
        tool_name: str,
        tool_payload: Dict[str, Any],
        tool_result: Dict[str, Any],
        metadata: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Persist selected content outputs into ContentPiece for future retrieval."""
        platform = self._normalize_platform(metadata.get("platform", "auto"))
        if platform == "auto":
            platform = "xiaohongshu"
        if tool_name == "content.plan_topics":
            topics = tool_result.get("topics") or []
            if not isinstance(topics, list):
                return []
            persisted: List[Dict[str, Any]] = []
            for topic in topics[:8]:
                title = str(topic or "").strip()
                if not title:
                    continue
                content = await self._get_or_create_content_piece(
                    run_id=run_id,
                    metadata=metadata,
                    title=title[:240],
                    topic=title[:240],
                    body="",
                    content_type="topic_candidate",
                    status="idea",
                    platform=platform,
                    source_tool=tool_name,
                    source_payload=tool_payload,
                )
                persisted.append(self._content_piece_ref(content))
            return persisted

        if tool_name == "content.write_draft":
            article_content = str(tool_result.get("article_content") or "").strip()
            if not article_content:
                return []
            topic = str(tool_payload.get("topic") or "").strip()
            title = topic or self._title_from_article(article_content)
            content = await self._get_or_create_content_piece(
                run_id=run_id,
                metadata=metadata,
                title=title[:240],
                topic=topic[:240],
                body=article_content,
                content_type="draft",
                status="draft",
                platform=platform,
                source_tool=tool_name,
                source_payload=tool_payload,
            )
            return [self._content_piece_ref(content)]

        return []

    async def _get_or_create_content_piece(
        self,
        run_id: uuid.UUID,
        metadata: Dict[str, Any],
        title: str,
        topic: str,
        body: str,
        content_type: str,
        status: str,
        platform: str,
        source_tool: str,
        source_payload: Dict[str, Any],
    ) -> ContentPiece:
        existing = await self._find_existing_persisted_content(run_id, title, content_type, source_tool)
        if existing is not None:
            if body and not existing.body:
                existing.body = body
            existing.updated_at = datetime.utcnow()
            return existing

        content = ContentPiece(
            user_id=self.user.id,
            campaign_id=self._parse_uuid_or_none(metadata.get("campaign_id")),
            agent_run_id=run_id,
            title=title or "未命名内容",
            topic=topic or title,
            body=body,
            platform=platform,
            content_type=content_type,
            status=status,
            metadata_json={
                "source": "agent_tool_output",
                "source_run_id": str(run_id),
                "source_tool": source_tool,
                "source_payload": source_payload,
            },
        )
        self.db.add(content)
        await self.db.flush()
        await self._append_event(
            run_id,
            "content_piece_persisted",
            "已将 Agent 产出沉淀为内容记录",
            self._content_piece_ref(content),
        )
        if content_type == "draft":
            await self._ensure_operational_link(run_id, content, metadata)
        return content

    async def _ensure_operational_link(
        self,
        run_id: uuid.UUID,
        content: ContentPiece,
        metadata: Dict[str, Any],
    ) -> None:
        """Bind the run to the primary generated content for reporting and feedback."""
        result = await self.db.execute(
            select(AgentRunOperationalLink)
            .where(
                AgentRunOperationalLink.user_id == self.user.id,
                AgentRunOperationalLink.run_id == run_id,
            )
            .order_by(
                AgentRunOperationalLink.content_piece_id.is_(None),
                AgentRunOperationalLink.created_at.desc(),
            )
            .limit(1)
        )
        link = result.scalars().first()
        campaign_id = content.campaign_id or self._parse_uuid_or_none(metadata.get("campaign_id"))
        if link is None:
            self.db.add(
                AgentRunOperationalLink(
                    user_id=self.user.id,
                    run_id=run_id,
                    campaign_id=campaign_id,
                    content_piece_id=content.id,
                )
            )
            await self.db.flush()
            await self._append_event(
                run_id,
                "operations_link_created",
                "已将 Agent Run 关联到生成内容记录",
                {
                    "campaign_id": str(campaign_id) if campaign_id else None,
                    "content_piece_id": str(content.id),
                },
            )
            return

        changed = False
        if link.content_piece_id is None:
            link.content_piece_id = content.id
            changed = True
        if link.campaign_id is None and campaign_id is not None:
            link.campaign_id = campaign_id
            changed = True
        if changed:
            await self.db.flush()
            await self._append_event(
                run_id,
                "operations_link_updated",
                "已补齐 Agent Run 的运营对象关联",
                {
                    "campaign_id": str(link.campaign_id) if link.campaign_id else None,
                    "content_piece_id": str(link.content_piece_id) if link.content_piece_id else None,
                },
            )

    async def _find_existing_persisted_content(
        self,
        run_id: uuid.UUID,
        title: str,
        content_type: str,
        source_tool: str,
    ) -> Optional[ContentPiece]:
        result = await self.db.execute(
            select(ContentPiece).where(
                ContentPiece.user_id == self.user.id,
                ContentPiece.agent_run_id == run_id,
                ContentPiece.title == title,
                ContentPiece.content_type == content_type,
            )
        )
        for content in result.scalars().all():
            meta = content.metadata_json or {}
            if meta.get("source_tool") == source_tool:
                return content
        return None

    def _content_piece_ref(self, content: ContentPiece) -> Dict[str, Any]:
        return {
            "id": str(content.id),
            "title": content.title,
            "topic": content.topic,
            "content_type": content.content_type,
            "status": content.status,
            "platform": content.platform,
        }

    def _title_from_article(self, article_content: str) -> str:
        for line in article_content.splitlines():
            cleaned = line.strip().lstrip("#").strip()
            if cleaned:
                return cleaned[:80]
        return article_content[:80] or "Agent 生成草稿"

    def _parse_uuid_or_none(self, value: Any) -> Optional[uuid.UUID]:
        if not value:
            return None
        try:
            return uuid.UUID(str(value))
        except (TypeError, ValueError):
            return None

    async def _apply_final_state(self, run: AgentRun, final_state: AgentRuntimeState) -> None:
        run.plan = final_state.get("plan", [])
        run.final_output = final_state.get("final_output", "")
        run.error_message = final_state.get("error_message", "")
        metadata = self._prepare_metadata(final_state.get("metadata", run.metadata_json or {}), run.input_text)
        metadata["cost_budget"] = final_state.get("cost_budget", metadata.get("cost_budget", {}))
        metadata["cost_usage"] = final_state.get("cost_usage", metadata.get("cost_usage", {}))
        metadata["tool_loop_count"] = final_state.get("loop_count", 0)
        metadata["llm_call_count"] = AgentCostUsage.model_validate(metadata.get("cost_usage") or {}).llm_calls
        metadata["run_observation"] = final_state.get("run_observation", {})
        run.metadata_json = metadata

        if final_state.get("approval_required"):
            run.status = "approval_required"
            run.pending_tool_name = final_state.get("selected_tool", "")
            run.pending_tool_payload = final_state.get("tool_payload", {})
            run.approval_payload = final_state.get("approval_payload", {})
            run.finished_at = None
            await self._append_event(
                run.id,
                "run_paused",
                "Agent Core Phase 1 任务已暂停，等待人工审批",
                {
                    "status": run.status,
                    "pending_tool_name": run.pending_tool_name,
                    "approval_payload": run.approval_payload,
                },
            )
            return

        action = AgentAction.model_validate(final_state.get("action") or {"action_type": "final_answer"})
        if action.action_type == "ask_human":
            run.status = "waiting_user_input"
            run.pending_tool_name = ""
            run.pending_tool_payload = {}
            run.approval_payload = {
                "type": "missing_information",
                "question": run.final_output,
                "reason": action.reason,
                "task_plan": final_state.get("task_plan", {}),
            }
            run.finished_at = None
            await self._append_event(
                run.id,
                "run_waiting_user_input",
                "Agent 任务已暂停，等待用户补充信息",
                run.approval_payload,
            )
            return

        usage = AgentCostUsage.model_validate(run.metadata_json.get("cost_usage") or {})
        if run.error_message:
            run.status = "failed"
        elif usage.budget_exceeded:
            run.status = "completed_with_budget_stop"
        else:
            run.status = "completed"
        run.pending_tool_name = ""
        run.pending_tool_payload = {}
        run.approval_payload = {}
        run.finished_at = datetime.utcnow()
        await self._append_event(
            run.id,
            "run_finished",
            "Agent Core Phase 1 任务已完成" if run.status != "failed" else "Agent Core Phase 1 任务失败",
            {"status": run.status, "error_message": run.error_message, "cost_usage": usage.model_dump()},
        )

    def _budget(self, metadata: Dict[str, Any]) -> AgentCostBudget:
        raw = dict(metadata.get("cost_budget") or {})
        try:
            return AgentCostBudget.model_validate(raw)
        except Exception:
            return AgentCostBudget()

    def _usage(self, metadata: Dict[str, Any]) -> AgentCostUsage:
        raw = dict(metadata.get("cost_usage") or {})
        try:
            return AgentCostUsage.model_validate(raw)
        except Exception:
            return AgentCostUsage()

    def _format_tool_result(self, tool_name: str, result: Dict[str, Any]) -> str:
        """Turn a tool result into an operator-readable final answer."""
        if not result:
            return "任务已完成，但没有返回可展示结果。"

        if result.get("status") == "skipped":
            return str(result.get("message") or "本次没有调用具体能力。")

        if tool_name == "content.fetch_trends":
            summary = str(result.get("summary") or "").strip()
            warnings = result.get("source_warnings") or []
            warning_text = ""
            if isinstance(warnings, list) and warnings:
                warning_text = "\n\n数据来源提醒：\n" + "\n".join(
                    f"- {item.get('source_name', '未知来源')}：{item.get('reason', '')}"
                    for item in warnings[:3]
                    if isinstance(item, dict)
                )
            return (summary or "趋势源没有返回可用内容。") + warning_text

        if tool_name == "content.plan_topics":
            topics = result.get("topics") or []
            if topics:
                lines = [f"{index}. {topic}" for index, topic in enumerate(topics, start=1)]
                evidence_text = self._format_topic_evidence(result.get("topic_evidence") or [])
                if evidence_text:
                    return "已生成选题：\n" + "\n".join(lines) + "\n\n参考依据：\n" + evidence_text
                return "已生成选题：\n" + "\n".join(lines)

        if tool_name == "content.write_draft":
            content = str(result.get("article_content") or "").strip()
            if content:
                return content

        if tool_name == "content.extract_visual_payload":
            visual_points = result.get("visual_points") or []
            if visual_points:
                lines = [f"{index}. {point}" for index, point in enumerate(visual_points, start=1)]
                return "已生成视觉要点：\n" + "\n".join(lines)

        if tool_name == "content.generate_image":
            url = str(result.get("url") or "").strip()
            if url:
                return f"配图已生成：{url}"
            return "配图生成未返回可用图片，请查看能力调用记录里的错误或返回值。"

        message = str(result.get("message") or "").strip()
        if message:
            return message

        return "任务已完成，详细结果见能力调用记录。"

    def _format_tool_history_result(self, tool_history: List[Dict[str, Any]]) -> str:
        """Format one or more tool results into a readable operation result."""
        successful = [item for item in tool_history if item.get("status") == "success"]
        if not successful:
            return "任务已完成，但没有返回可展示结果。"
        if len(successful) == 1:
            item = successful[0]
            return self._format_tool_result(item.get("tool_name", ""), item.get("result", {}))

        sections: List[str] = []
        for item in successful:
            tool_name = str(item.get("tool_name") or "")
            result = dict(item.get("result") or {})
            formatted = self._format_tool_result(tool_name, result).strip()
            if not formatted:
                continue
            sections.append(f"【{self._tool_label(tool_name)}】\n{formatted}")
        return "\n\n".join(sections) if sections else "任务已完成，详细结果见能力调用记录。"

    def _format_topic_evidence(self, topic_evidence: List[Dict[str, Any]]) -> str:
        lines: List[str] = []
        for item in topic_evidence[:5]:
            if not isinstance(item, dict):
                continue
            topic = str(item.get("topic") or "").strip()
            reference = str(item.get("reference_title") or "").strip()
            source = str(item.get("source") or "").strip()
            if not topic or not reference:
                continue
            source_text = f" 来源：{source}" if source else ""
            lines.append(f"- 《{topic}》参考《{reference}》。{source_text}")
        return "\n".join(lines)

    def _append_final_evidence_note(self, final_output: str, tool_history: List[Dict[str, Any]]) -> str:
        trend_result: Dict[str, Any] = {}
        topic_evidence: List[Dict[str, Any]] = []
        for item in tool_history or []:
            if item.get("status") != "success":
                continue
            result = dict(item.get("result") or {})
            if item.get("tool_name") == "content.fetch_trends":
                trend_result = result
            elif item.get("tool_name") == "content.plan_topics":
                topic_evidence = result.get("topic_evidence") or topic_evidence

        if not trend_result and not topic_evidence:
            return final_output

        notes: List[str] = []
        source_health = trend_result.get("source_health") or []
        if isinstance(source_health, list) and source_health:
            readable_sources = []
            for source in source_health[:5]:
                if not isinstance(source, dict):
                    continue
                name = str(source.get("source_name") or "").strip()
                if not name:
                    continue
                status = str(source.get("status") or "")
                count = int(source.get("item_count") or 0)
                if status == "failed":
                    readable_sources.append(f"{name} 失败")
                elif status == "empty":
                    readable_sources.append(f"{name} 无结果")
                else:
                    readable_sources.append(f"{name} {count}条")
            if readable_sources:
                notes.append("趋势来源：" + "；".join(readable_sources))

        evidence_text = self._format_topic_evidence(topic_evidence)
        if evidence_text:
            notes.append("选题依据：\n" + evidence_text)

        warnings = trend_result.get("source_warnings") or []
        if isinstance(warnings, list) and warnings:
            warning_lines = [
                f"- {item.get('source_name', '未知来源')}：{item.get('reason', '')}"
                for item in warnings[:3]
                if isinstance(item, dict)
            ]
            if warning_lines:
                notes.append("未成功获取的来源：\n" + "\n".join(warning_lines))

        if not notes:
            return final_output
        if trend_result and not topic_evidence:
            items = trend_result.get("items") or []
            warnings = trend_result.get("source_warnings") or []
            if not items:
                notes.insert(
                    0,
                    "外部趋势证据：未获取到可用外部趋势证据。本次结果不能表述为“今天爆款已验证”或“最近热门数据表明”。",
                )
            elif warnings and len(warnings) >= len(trend_result.get("queried_sources") or warnings):
                notes.insert(
                    0,
                    "外部趋势证据：趋势来源全部或大部分不可用，本次结果主要作为保守初版。",
                )
        if "证据说明：" in final_output:
            return final_output
        return f"{final_output}\n\n证据说明：\n" + "\n".join(notes)

    def _build_budget_stop_output(self, state: AgentRuntimeState) -> str:
        history = state.get("tool_history", [])
        usage = AgentCostUsage.model_validate(state.get("cost_usage") or {})
        if history:
            summary = self._format_tool_history_result(history)
            return f"{summary}\n\n已按成本预算停止继续推理：{usage.stop_reason or '预算已用尽'}。"
        return f"已按成本预算停止继续推理：{usage.stop_reason or '预算已用尽'}。"

    def _summarize_tool_result(self, result: Dict[str, Any], max_chars: int) -> Dict[str, Any]:
        text = json.dumps(result or {}, ensure_ascii=False, default=str)
        if len(text) <= max_chars:
            return dict(result or {})
        return {
            "summary": text[:max_chars] + "\n...[工具结果已按成本预算截断]",
            "truncated": True,
        }

    def _build_default_tool_payload(
        self,
        selected_tool: str,
        payload: Dict[str, Any],
        input_text: str,
    ) -> Dict[str, Any]:
        """Use the task text as the default single-field payload for explicit UI tool runs."""
        payload = dict(payload or {})
        if payload:
            return payload

        text = str(input_text or "").strip()
        if not text:
            return payload

        default_fields = {
            "content.fetch_trends": "query",
            "content.plan_topics": "topic_direction",
            "content.write_draft": "topic",
            "content.extract_visual_payload": "article_content",
            "content.generate_image": "prompt",
            "content.search_history": "query",
            "content.asset_lookup": "query",
        }
        field_name = default_fields.get(selected_tool)
        if field_name:
            payload[field_name] = text
        return payload

    def _normalize_platform(self, value: Any) -> str:
        platform = str(value or "auto").strip().lower()
        aliases = {
            "wechat": "wechat_official_account",
            "weixin": "wechat_official_account",
            "公众号": "wechat_official_account",
            "小红书": "xiaohongshu",
            "抖音": "douyin",
            "视频号": "shipinhao",
        }
        platform = aliases.get(platform, platform)
        allowed = {"auto", "xiaohongshu", "wechat_official_account", "douyin", "shipinhao"}
        return platform if platform in allowed else "auto"

    def _infer_platform_from_text(self, text: str) -> str:
        content = str(text or "").lower()
        if any(keyword in content for keyword in ["公众号", "公号", "微信公众号", "微信公号", "微信文章", "微信公众平台", "订阅号", "服务号", "wechat"]):
            return "wechat_official_account"
        if "小红书" in content or "xiaohongshu" in content:
            return "xiaohongshu"
        if "抖音" in content or "douyin" in content:
            return "douyin"
        if "视频号" in content or "shipinhao" in content:
            return "shipinhao"
        return ""

    def _platform_instruction(self, platform: Any) -> str:
        normalized = self._normalize_platform(platform)
        instructions = {
            "xiaohongshu": "平台要求：小红书。使用小红书内容语气、标题风格和图文节奏。",
            "wechat_official_account": "平台要求：微信公众号。使用公众号文章选题风格，强调深度阅读、方法论、案例、避坑、指南和转发收藏价值，不要套小红书口吻。",
            "douyin": "平台要求：抖音。优先考虑短视频选题、前三秒钩子、脚本节奏和评论互动点。",
            "shipinhao": "平台要求：视频号。优先考虑私域传播、信任背书、案例讲述和转化路径。",
        }
        return instructions.get(normalized, "")

    def _append_platform_instruction(self, text: str, metadata: Dict[str, Any]) -> str:
        instruction = self._platform_instruction(metadata.get("platform", "auto"))
        if not instruction:
            return text
        content = str(text or "").strip()
        if instruction in content:
            return content
        return f"{content}\n\n{instruction}" if content else instruction

    def _inject_context_to_payload(self, selected_tool: str, payload: Dict[str, Any], state: AgentRuntimeState) -> Dict[str, Any]:
        payload = dict(payload or {})
        if selected_tool == "content.plan_topics":
            payload["topic_direction"] = self._append_platform_instruction(str(payload.get("topic_direction", "")), state.get("metadata", {}))
            trend_context = self._trend_context_for_topic_planning(state.get("tool_history", []))
            if trend_context:
                payload["topic_direction"] = self._append_memory_text(str(payload.get("topic_direction", "")), trend_context)
        elif selected_tool == "content.write_draft":
            payload["topic"] = self._append_platform_instruction(str(payload.get("topic", "")), state.get("metadata", {}))
        elif selected_tool == "content.extract_visual_payload":
            payload["topic_direction"] = self._append_platform_instruction(str(payload.get("topic_direction", "")), state.get("metadata", {}))
        elif selected_tool == "content.generate_image":
            payload["prompt"] = self._append_platform_instruction(str(payload.get("prompt", "")), state.get("metadata", {}))
        elif selected_tool == "content.fetch_trends":
            payload["platform"] = self._normalize_platform(payload.get("platform") or state.get("metadata", {}).get("platform", "auto"))
            payload["query"] = str(payload.get("query") or state.get("input_text") or "").strip()
        payload = self._inject_memory_context(selected_tool, payload, state.get("memory_context", []))
        payload = self._inject_skill_context(selected_tool, payload, state.get("skill_context", []))
        return payload

    async def _load_approved_memories(self, metadata: Dict[str, Any]) -> List[str]:
        scopes = ["user"]
        campaign_id = str(metadata.get("campaign_id") or "").strip()
        content_piece_id = str(metadata.get("content_piece_id") or "").strip()
        if campaign_id:
            scopes.append(f"campaign:{campaign_id}")
        if content_piece_id:
            scopes.append(f"content_piece:{content_piece_id}")

        result = await self.db.execute(
            select(AgentMemory)
            .where(
                AgentMemory.user_id == self.user.id,
                AgentMemory.review_status == "approved",
                AgentMemory.scope.in_(scopes),
            )
            .order_by(desc(AgentMemory.confidence), desc(AgentMemory.created_at))
            .limit(5)
        )
        memories = list(result.scalars().all())
        return [f"[{memory.memory_type} / {memory.scope} / {memory.confidence}] {memory.content}" for memory in memories]

    async def _load_published_skill_rules(self, metadata: Dict[str, Any]) -> tuple[List[str], List[Dict[str, Any]]]:
        if not self._as_bool(metadata.get("use_published_skills", False)):
            return [], []

        result = await self.db.execute(
            select(AgentSkill, AgentSkillVersion)
            .join(AgentSkillVersion, AgentSkillVersion.skill_id == AgentSkill.id)
            .where(
                AgentSkill.is_enabled.is_(True),
                AgentSkillVersion.status == "published",
                AgentSkill.key.in_(["content_ops", "visual_template", "agent_runtime"]),
            )
            .order_by(AgentSkill.key.asc(), desc(AgentSkillVersion.version))
        )
        rows = result.all()
        skill_context = []
        skill_versions = []
        seen_keys = set()
        for skill, version in rows:
            if skill.key in seen_keys:
                continue
            seen_keys.add(skill.key)
            skill_context.append(f"[{skill.key} v{version.version}] {version.prompt_rules[:1600]}")
            skill_versions.append(
                {
                    "skill_id": str(skill.id),
                    "skill_key": skill.key,
                    "version_id": str(version.id),
                    "version": version.version,
                    "status": version.status,
                }
            )
        return skill_context, skill_versions

    def _load_local_skill_rules(self, metadata: Dict[str, Any]) -> List[str]:
        """Load local SKILL.md snippets as read-only background context."""
        if not self._as_bool(metadata.get("use_published_skills", False)):
            return []
        return local_skill_store.load_skill_markdown(limit=3, max_chars_per_skill=1800)

    def _inject_memory_context(
        self,
        selected_tool: str,
        tool_payload: Dict[str, Any],
        memory_context: List[str],
    ) -> Dict[str, Any]:
        if not selected_tool or not memory_context:
            return tool_payload

        payload = dict(tool_payload or {})
        memory_text = self._format_memory_context(memory_context)
        if selected_tool == "content.plan_topics":
            payload["topic_direction"] = self._append_memory_text(str(payload.get("topic_direction", "")), memory_text)
        elif selected_tool == "content.write_draft":
            payload["topic"] = self._append_memory_text(str(payload.get("topic", "")), memory_text)
        elif selected_tool == "content.extract_visual_payload":
            payload["article_content"] = self._append_memory_text(str(payload.get("article_content", "")), memory_text)
        elif selected_tool == "content.generate_image":
            payload["prompt"] = self._append_memory_text(str(payload.get("prompt", "")), memory_text)
        return payload

    def _inject_skill_context(
        self,
        selected_tool: str,
        tool_payload: Dict[str, Any],
        skill_context: List[str],
    ) -> Dict[str, Any]:
        if not selected_tool or not skill_context:
            return tool_payload

        payload = dict(tool_payload or {})
        skill_text = self._format_skill_context(skill_context)
        if selected_tool == "content.plan_topics":
            payload["topic_direction"] = self._append_memory_text(str(payload.get("topic_direction", "")), skill_text)
        elif selected_tool == "content.write_draft":
            payload["topic"] = self._append_memory_text(str(payload.get("topic", "")), skill_text)
        elif selected_tool == "content.extract_visual_payload":
            payload["article_content"] = self._append_memory_text(str(payload.get("article_content", "")), skill_text)
        elif selected_tool == "content.generate_image":
            payload["prompt"] = self._append_memory_text(str(payload.get("prompt", "")), skill_text)
        return payload

    def _format_memory_context(self, memory_context: List[str]) -> str:
        lines = "\n".join(f"- {item}" for item in memory_context)
        return f"已批准运营记忆，仅作为策略参考：\n{lines}"

    def _format_skill_context(self, skill_context: List[str]) -> str:
        lines = "\n".join(f"- {item}" for item in skill_context)
        return f"已发布 Skill 规则，仅在本次任务中按开关应用：\n{lines}"

    def _append_memory_text(self, text: str, memory_text: str) -> str:
        if not text:
            return memory_text
        return f"{text}\n\n{memory_text}"

    def _strip_json_fence(self, value: str) -> str:
        text = value.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        return text.strip()

    def _as_bool(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    async def _append_event(
        self,
        run_id: uuid.UUID,
        event_type: str,
        message: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        # 关键事件：立即写入 + NOTIFY
        # 非关键事件：缓存到 _pending_events，由 _flush_events 批量写入
        if event_type not in self._DEFERRED_EVENTS:
            await self._write_event(run_id, event_type, message, payload)
            await notify_agent_run(run_id)
        else:
            self._pending_events.append((run_id, event_type, message, payload or {}))

    async def _write_event(
        self,
        run_id: uuid.UUID,
        event_type: str,
        message: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        async with async_session_factory() as write_session:
            if run_id not in self._event_seq_cache:
                result = await write_session.execute(
                    select(func.count(AgentEvent.id)).where(AgentEvent.run_id == run_id)
                )
                self._event_seq_cache[run_id] = int(result.scalar() or 0)
            self._event_seq_cache[run_id] += 1
            sequence = self._event_seq_cache[run_id]
            write_session.add(
                AgentEvent(
                    run_id=run_id,
                    event_type=event_type,
                    message=message,
                    payload=payload or {},
                    sequence=sequence,
                )
            )
            await write_session.commit()

    async def _flush_events(self) -> None:
        """批量写入所有缓存的非关键事件，发送一次 NOTIFY"""
        if not self._pending_events:
            return
        pending = self._pending_events
        self._pending_events = []
        # 按 run_id 分组写入
        by_run: Dict[uuid.UUID, List] = {}
        for run_id, event_type, message, payload in pending:
            by_run.setdefault(run_id, []).append((event_type, message, payload))
        for run_id, events in by_run.items():
            async with async_session_factory() as write_session:
                if run_id not in self._event_seq_cache:
                    result = await write_session.execute(
                        select(func.count(AgentEvent.id)).where(AgentEvent.run_id == run_id)
                    )
                    self._event_seq_cache[run_id] = int(result.scalar() or 0)
                for event_type, message, payload in events:
                    self._event_seq_cache[run_id] += 1
                    write_session.add(
                        AgentEvent(
                            run_id=run_id,
                            event_type=event_type,
                            message=message,
                            payload=payload,
                            sequence=self._event_seq_cache[run_id],
                        )
                    )
                await write_session.commit()
            await notify_agent_run(run_id)
