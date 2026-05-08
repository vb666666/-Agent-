"""Enterprise Agent API."""
import hashlib
import asyncio
import json
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.runtime import AgentRuntime
from app.core.config import settings
from app.core.db import async_session_factory, get_async_session, agent_run_channel
from app.dependencies.auth import get_current_user
from app.models.agent import AgentEvent, AgentRun, AgentToolCall, EvolutionCandidate
from app.models.operations import AgentRunOperationalLink, Campaign, ContentPiece, MetricSnapshot
from app.models.user import User
from app.services.llm_service import llm_service

router = APIRouter(prefix="/agent", tags=["Agent"])


async def _run_agent_in_background(run_id: UUID, user_id: UUID) -> None:
    """Run an Agent task after the async-start endpoint has returned."""
    async with async_session_factory() as db:
        try:
            run_result = await db.execute(
                select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id)
            )
            run = run_result.scalar_one_or_none()
            user_result = await db.execute(select(User).where(User.id == user_id))
            user = user_result.scalar_one_or_none()
            if run is None or user is None:
                return
            runtime = AgentRuntime(db=db, user=user)
            await runtime.run_existing(run)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            async with async_session_factory() as fail_db:
                result = await fail_db.execute(select(AgentRun).where(AgentRun.id == run_id))
                failed_run = result.scalar_one_or_none()
                if failed_run is not None and failed_run.status not in {
                    "completed",
                    "completed_with_budget_stop",
                    "approval_required",
                    "waiting_user_input",
                    "rejected",
                    "failed",
                }:
                    failed_run.status = "failed"
                    failed_run.error_message = str(exc)
                    failed_run.finished_at = datetime.utcnow()
                    failed_run.updated_at = datetime.utcnow()
                    sequence_result = await fail_db.execute(
                        select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(AgentEvent.run_id == run_id)
                    )
                    fail_db.add(
                        AgentEvent(
                            run_id=run_id,
                            event_type="run_failed",
                            message="后台 Agent 任务启动或执行失败",
                            payload={"status": "failed", "error": str(exc)},
                            sequence=int(sequence_result.scalar() or 0) + 1,
                        )
                    )
                    await fail_db.commit()


class AgentRunCreateRequest(BaseModel):
    input_text: str = Field(..., min_length=1, description="用户任务")
    title: str = Field(default="Agent Task", description="任务标题")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="运行元数据，可包含 tool_name/tool_payload")


class AgentRunResumeRequest(BaseModel):
    data: Dict[str, Any] = Field(default_factory=dict, description="人工恢复输入")


class AgentRunResponse(BaseModel):
    id: str
    title: str
    input_text: str
    status: str
    plan: List[str]
    pending_tool_name: str
    pending_tool_payload: Dict[str, Any]
    approval_payload: Dict[str, Any]
    resume_payload: Dict[str, Any]
    final_output: str
    error_message: str
    metadata: Dict[str, Any]
    permission_mode: str
    operations_context: Dict[str, Optional[str]]
    created_at: str
    updated_at: str
    finished_at: Optional[str] = None


class AgentToolCallResponse(BaseModel):
    id: str
    run_id: Optional[str] = None
    tool_name: str
    tool_type: str
    status: str
    input_payload: Dict[str, Any]
    output_payload: Dict[str, Any]
    error_message: str
    approval_status: str
    duration_ms: int
    created_at: str
    finished_at: Optional[str] = None


class AgentRunReportEventResponse(BaseModel):
    id: str
    type: str
    message: str
    payload: Dict[str, Any]
    sequence: int
    created_at: str


class AgentRunReportSummaryResponse(BaseModel):
    duration_ms: Optional[int] = None
    plan_step_count: int
    event_count: int
    tool_call_count: int
    failed_tool_call_count: int
    approval_required_count: int
    approved_tool_call_count: int
    memory_count: int
    skill_count: int
    metric_snapshot_count: int
    latest_engagement_rate: Optional[float] = None
    latest_conversion_rate: Optional[float] = None


class AgentRunReportOperationsResponse(BaseModel):
    campaign: Dict[str, Any] = Field(default_factory=dict)
    content_piece: Dict[str, Any] = Field(default_factory=dict)
    latest_metrics: Dict[str, Any] = Field(default_factory=dict)
    metric_count: int = 0


class AgentRunReportErrorResponse(BaseModel):
    source: str
    message: str
    created_at: str


class AgentRunReportIssueResponse(BaseModel):
    category: str
    severity: str
    impact: int
    title: str
    evidence: str
    recommendation: str


class AgentRunReportQualityScoreResponse(BaseModel):
    score: int
    level: str
    label: str
    issues: List[AgentRunReportIssueResponse]
    strengths: List[str]
    recommended_actions: List[str]


class AgentRunReportResponse(BaseModel):
    run: AgentRunResponse
    summary: AgentRunReportSummaryResponse
    quality_score: AgentRunReportQualityScoreResponse
    event_counts: Dict[str, int]
    memory_context: List[str]
    skill_context: List[str]
    skill_versions: List[Dict[str, Any]]
    operations: AgentRunReportOperationsResponse
    tool_calls: List[AgentToolCallResponse]
    recent_events: List[AgentRunReportEventResponse]
    recent_errors: List[AgentRunReportErrorResponse]


class AgentRunAIEvaluationIssueResponse(BaseModel):
    category: str = Field(..., description="问题分类")
    severity: str = Field(..., description="low/medium/high/critical")
    evidence: str = Field(..., description="必须来自 Run report 的证据")
    analysis: str = Field(..., description="问题原因分析")
    recommendation: str = Field(..., description="下一步建议")


class AgentRunAIEvolutionProposalResponse(BaseModel):
    candidate_type: str = Field(..., description="prompt_improvement/visual_template_improvement/workflow_strategy/skill_improvement")
    title: str = Field(..., description="候选标题")
    description: str = Field(..., description="候选说明")
    target: str = Field(..., description="改进目标，例如 content_ops.prompt_rules")
    action: str = Field(..., description="建议动作")
    expected_impact: str = Field(..., description="预期影响")
    confidence: int = Field(..., ge=0, le=100, description="置信度")


class AgentRunAIEvaluationResponse(BaseModel):
    overall_judgement: str = Field(..., description="整体判断")
    completion_assessment: str = Field(..., description="任务完成度判断")
    business_alignment_score: int = Field(..., ge=0, le=100)
    tool_use_score: int = Field(..., ge=0, le=100)
    memory_skill_score: int = Field(..., ge=0, le=100)
    evolution_priority: str = Field(..., description="low/medium/high")
    issues: List[AgentRunAIEvaluationIssueResponse] = Field(default_factory=list)
    proposal: Optional[AgentRunAIEvolutionProposalResponse] = None


class AgentRunAIEvaluateResponse(BaseModel):
    ai_evaluation: AgentRunAIEvaluationResponse
    created_candidate: Optional[Dict[str, Any]] = None
    created: bool
    reason: str


def _run_to_response(run: AgentRun) -> AgentRunResponse:
    return AgentRunResponse(
        id=str(run.id),
        title=run.title,
        input_text=run.input_text,
        status=run.status,
        plan=run.plan or [],
        pending_tool_name=run.pending_tool_name or "",
        pending_tool_payload=run.pending_tool_payload or {},
        approval_payload=run.approval_payload or {},
        resume_payload=run.resume_payload or {},
        final_output=run.final_output or "",
        error_message=run.error_message or "",
        metadata=run.metadata_json or {},
        permission_mode=str((run.metadata_json or {}).get("permission_mode", "full_access")),
        operations_context={},
        created_at=run.created_at.isoformat(),
        updated_at=run.updated_at.isoformat(),
        finished_at=run.finished_at.isoformat() if run.finished_at else None,
    )


def _tool_call_to_response(call: AgentToolCall) -> AgentToolCallResponse:
    return AgentToolCallResponse(
        id=str(call.id),
        run_id=str(call.run_id) if call.run_id else None,
        tool_name=call.tool_name,
        tool_type=call.tool_type,
        status=call.status,
        input_payload=call.input_payload or {},
        output_payload=call.output_payload or {},
        error_message=call.error_message or "",
        approval_status=call.approval_status,
        duration_ms=call.duration_ms or 0,
        created_at=call.created_at.isoformat(),
        finished_at=call.finished_at.isoformat() if call.finished_at else None,
    )


def _event_to_report_response(event: AgentEvent) -> AgentRunReportEventResponse:
    return AgentRunReportEventResponse(
        id=str(event.id),
        type=event.event_type,
        message=event.message,
        payload=event.payload or {},
        sequence=event.sequence,
        created_at=event.created_at.isoformat(),
    )


def _campaign_to_report(campaign: Campaign) -> Dict[str, Any]:
    return {
        "id": str(campaign.id),
        "name": campaign.name,
        "objective": campaign.objective or "",
        "description": campaign.description or "",
        "status": campaign.status,
        "metadata": campaign.metadata_json or {},
        "created_at": campaign.created_at.isoformat(),
        "updated_at": campaign.updated_at.isoformat(),
    }


def _content_piece_to_report(content: ContentPiece) -> Dict[str, Any]:
    return {
        "id": str(content.id),
        "campaign_id": str(content.campaign_id) if content.campaign_id else None,
        "agent_run_id": str(content.agent_run_id) if content.agent_run_id else None,
        "title": content.title,
        "topic": content.topic or "",
        "platform": content.platform or "",
        "content_type": content.content_type,
        "status": content.status,
        "published_url": content.published_url or "",
        "metadata": content.metadata_json or {},
        "created_at": content.created_at.isoformat(),
        "updated_at": content.updated_at.isoformat(),
        "published_at": content.published_at.isoformat() if content.published_at else None,
    }


def _metric_snapshot_to_report(metric: MetricSnapshot) -> Dict[str, Any]:
    return {
        "id": str(metric.id),
        "content_piece_id": str(metric.content_piece_id),
        "platform": metric.platform or "",
        "impressions": metric.impressions or 0,
        "views": metric.views or 0,
        "likes": metric.likes or 0,
        "saves": metric.saves or 0,
        "comments": metric.comments or 0,
        "shares": metric.shares or 0,
        "clicks": metric.clicks or 0,
        "conversions": metric.conversions or 0,
        "engagement_rate": float(metric.engagement_rate or 0),
        "conversion_rate": float(metric.conversion_rate or 0),
        "raw_metrics": metric.raw_metrics or {},
        "captured_at": metric.captured_at.isoformat(),
        "created_at": metric.created_at.isoformat(),
    }


def _run_duration_ms(run: AgentRun) -> Optional[int]:
    if not run.finished_at:
        return None
    return max(int((run.finished_at - run.created_at).total_seconds() * 1000), 0)


def _latest_event_payload(events: List[AgentEvent], event_type: str) -> Dict[str, Any]:
    for event in reversed(events):
        if event.event_type == event_type:
            return event.payload or {}
    return {}


async def _get_run_report_operations(
    db: AsyncSession,
    user: User,
    run_id: UUID,
) -> AgentRunReportOperationsResponse:
    link = await _get_primary_operations_link(db, user, run_id)
    campaign_id = link.campaign_id if link else None
    content_piece_id = link.content_piece_id if link else None

    content_piece = None
    if content_piece_id:
        content_result = await db.execute(
            select(ContentPiece).where(ContentPiece.id == content_piece_id, ContentPiece.user_id == user.id)
        )
        content_piece = content_result.scalar_one_or_none()

    if content_piece is None:
        content_result = await db.execute(
            select(ContentPiece)
            .where(ContentPiece.agent_run_id == run_id, ContentPiece.user_id == user.id)
            .order_by(desc(ContentPiece.created_at))
            .limit(1)
        )
        content_piece = content_result.scalar_one_or_none()

    if content_piece is not None and campaign_id is None:
        campaign_id = content_piece.campaign_id

    campaign = None
    if campaign_id:
        campaign_result = await db.execute(
            select(Campaign).where(Campaign.id == campaign_id, Campaign.user_id == user.id)
        )
        campaign = campaign_result.scalar_one_or_none()

    metrics: List[MetricSnapshot] = []
    if content_piece is not None:
        metric_result = await db.execute(
            select(MetricSnapshot)
            .where(
                MetricSnapshot.content_piece_id == content_piece.id,
                MetricSnapshot.user_id == user.id,
            )
            .order_by(desc(MetricSnapshot.captured_at))
        )
        metrics = list(metric_result.scalars().all())

    return AgentRunReportOperationsResponse(
        campaign=_campaign_to_report(campaign) if campaign else {},
        content_piece=_content_piece_to_report(content_piece) if content_piece else {},
        latest_metrics=_metric_snapshot_to_report(metrics[0]) if metrics else {},
        metric_count=len(metrics),
    )


def _quality_level(score: int) -> tuple[str, str]:
    if score >= 85:
        return "healthy", "健康"
    if score >= 70:
        return "watch", "需观察"
    if score >= 50:
        return "risk", "有风险"
    return "critical", "高风险"


def _build_run_quality_score(
    run: AgentRun,
    summary: AgentRunReportSummaryResponse,
    operations: AgentRunReportOperationsResponse,
    tool_calls: List[AgentToolCall],
) -> AgentRunReportQualityScoreResponse:
    score = 100
    issues: List[AgentRunReportIssueResponse] = []
    strengths: List[str] = []

    def add_issue(
        category: str,
        severity: str,
        impact: int,
        title: str,
        evidence: str,
        recommendation: str,
    ) -> None:
        nonlocal score
        safe_impact = max(0, min(int(impact), 100))
        score -= safe_impact
        issues.append(
            AgentRunReportIssueResponse(
                category=category,
                severity=severity,
                impact=safe_impact,
                title=title,
                evidence=evidence,
                recommendation=recommendation,
            )
        )

    if run.status == "completed":
        strengths.append("Run 已完成，具备可复盘的最终状态。")
    elif run.status == "failed":
        add_issue(
            "execution",
            "critical",
            40,
            "Run 执行失败",
            run.error_message or "Run status=failed",
            "优先查看最近错误和失败工具调用，修复后重新运行同一任务。",
        )
    elif run.status == "rejected":
        add_issue(
            "execution",
            "high",
            35,
            "Run 被人工拒绝",
            run.error_message or "Run status=rejected",
            "复盘拒绝原因，将高风险动作拆成更小的可审批步骤。",
        )
    elif run.status == "approval_required":
        add_issue(
            "approval",
            "medium",
            15,
            "Run 停在人工审批",
            run.pending_tool_name or "存在待审批工具",
            "补充审批结论，或调整工具风险策略与权限模式。",
        )
    else:
        add_issue(
            "execution",
            "low",
            8,
            "Run 尚未形成终态",
            f"Run status={run.status}",
            "等待运行结束后再判断效果，必要时检查后台任务是否卡住。",
        )

    if summary.event_count > 0:
        strengths.append("事件流已记录，后续可以审计每个关键节点。")
    else:
        add_issue(
            "observability",
            "high",
            20,
            "缺少事件流",
            "event_count=0",
            "检查 AgentRuntime 事件写入，确保 planner/tool/human_gate/responder 都有事件。",
        )

    if summary.tool_call_count == 0:
        add_issue(
            "tooling",
            "medium",
            10,
            "没有工具调用记录",
            "tool_call_count=0",
            "确认工具选择器是否命中任务意图；企业级 Agent 应尽量留下可审计动作。",
        )
    else:
        strengths.append("工具调用已进入审计日志。")

    if summary.failed_tool_call_count > 0:
        add_issue(
            "tooling",
            "critical" if summary.failed_tool_call_count >= 2 else "high",
            min(summary.failed_tool_call_count * 15, 35),
            "存在失败工具调用",
            f"failed_tool_call_count={summary.failed_tool_call_count}",
            "优先处理失败工具的输入 schema、鉴权、超时和外部服务错误。",
        )

    if summary.approval_required_count > 0:
        add_issue(
            "approval",
            "medium",
            min(summary.approval_required_count * 8, 20),
            "存在审批阻塞",
            f"approval_required_count={summary.approval_required_count}",
            "把常用低风险动作降为自动执行，把中高风险动作保留审批并给出更清晰理由。",
        )

    if summary.memory_count > 0:
        strengths.append("本次 Run 使用了已批准记忆。")
    else:
        add_issue(
            "memory",
            "low",
            5,
            "没有使用已批准记忆",
            "memory_count=0",
            "审批高价值记忆，或给任务绑定 Campaign/内容上下文以命中更具体记忆。",
        )

    use_published_skills = bool((run.metadata_json or {}).get("use_published_skills"))
    if summary.skill_count > 0:
        strengths.append("本次 Run 使用了已发布 Skill。")
    elif use_published_skills:
        add_issue(
            "skill",
            "low",
            8,
            "已启用 Skill 但未命中规则",
            "use_published_skills=true, skill_count=0",
            "检查 published Skill 是否存在、是否启用，以及 Skill key 是否覆盖当前任务。",
        )
    else:
        add_issue(
            "skill",
            "low",
            4,
            "未启用已发布 Skill",
            "use_published_skills=false",
            "对需要稳定复用的任务，建议启用已发布 Skill 后再运行。",
        )

    has_campaign = bool(operations.campaign.get("id"))
    has_content = bool(operations.content_piece.get("id"))
    if has_content:
        strengths.append("Run 已绑定内容记录，可继续沉淀运营反馈。")
    else:
        add_issue(
            "operations",
            "medium",
            10,
            "未绑定内容记录",
            "content_piece is empty",
            "将 Run 绑定到 ContentPiece，便于后续指标、记忆和 Skill 评估闭环。",
        )

    if has_content and not has_campaign:
        add_issue(
            "operations",
            "low",
            4,
            "内容未归属 Campaign",
            "campaign is empty",
            "把内容归入 Campaign，后续才能做主题级、业务级复盘。",
        )

    if summary.metric_snapshot_count > 0:
        strengths.append("已有指标快照，可进行效果评估。")
    elif run.status == "completed":
        add_issue(
            "metrics",
            "medium",
            12,
            "缺少运营指标反馈",
            "metric_snapshot_count=0",
            "发布或验证内容后写入曝光、互动和转化指标，避免 Agent 只有产出没有反馈。",
        )

    if summary.latest_engagement_rate is not None:
        if summary.latest_engagement_rate < 0.01:
            add_issue(
                "metrics",
                "medium",
                10,
                "最新互动率偏低",
                f"engagement_rate={summary.latest_engagement_rate:.4f}",
                "复盘选题、封面/首图、标题钩子和目标人群匹配度。",
            )
        elif summary.latest_engagement_rate < 0.03:
            add_issue(
                "metrics",
                "low",
                5,
                "最新互动率一般",
                f"engagement_rate={summary.latest_engagement_rate:.4f}",
                "优先优化标题钩子、视觉要点和正文前 3 秒信息密度。",
            )

    objective = str((operations.campaign or {}).get("objective") or "").lower()
    conversion_objective = any(keyword in objective for keyword in ["转化", "conversion", "lead", "获客", "成交"])
    if conversion_objective and summary.latest_conversion_rate is not None and summary.latest_conversion_rate <= 0:
        add_issue(
            "metrics",
            "medium",
            8,
            "转化目标下没有转化信号",
            f"objective={operations.campaign.get('objective')}, conversion_rate=0",
            "补充行动入口、私信引导、落地页路径或转化事件埋点。",
        )

    score = max(0, min(score, 100))
    level, label = _quality_level(score)
    issues.sort(key=lambda item: item.impact, reverse=True)
    recommended_actions = [issue.recommendation for issue in issues[:5]]
    if not recommended_actions:
        recommended_actions = ["继续积累指标快照，用更多真实反馈验证本次 Run 的长期效果。"]

    return AgentRunReportQualityScoreResponse(
        score=score,
        level=level,
        label=label,
        issues=issues,
        strengths=strengths[:5],
        recommended_actions=recommended_actions,
    )


def _model_to_dict(model: BaseModel) -> Dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump()
    return model.dict()


def _truncate_text(value: Any, limit: int = 800) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return text[:limit] + "...[truncated]"


def _redact_sensitive(value: Any) -> Any:
    sensitive_parts = ("api_key", "token", "secret", "password", "authorization", "access_key", "private_key")
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            lower_key = str(key).lower()
            if any(part in lower_key for part in sensitive_parts):
                redacted[key] = "[REDACTED]"
            else:
                redacted[key] = _redact_sensitive(item)
        return redacted
    if isinstance(value, list):
        return [_redact_sensitive(item) for item in value[:20]]
    if isinstance(value, str):
        return _truncate_text(value, 600)
    return value


def _build_ai_evaluation_context(report: AgentRunReportResponse) -> Dict[str, Any]:
    report_data = _model_to_dict(report)
    tool_calls = []
    for call in report.tool_calls[:12]:
        tool_calls.append(
            {
                "tool_name": call.tool_name,
                "tool_type": call.tool_type,
                "status": call.status,
                "approval_status": call.approval_status,
                "duration_ms": call.duration_ms,
                "error_message": _truncate_text(call.error_message, 500),
                "input_payload": _redact_sensitive(call.input_payload),
                "output_payload": _redact_sensitive(call.output_payload),
            }
        )

    return _redact_sensitive(
        {
            "run": {
                "id": report.run.id,
                "title": report.run.title,
                "input_text": _truncate_text(report.run.input_text, 800),
                "status": report.run.status,
                "permission_mode": report.run.permission_mode,
                "use_published_skills": bool((report.run.metadata or {}).get("use_published_skills")),
                "plan": report.run.plan[:10],
                "final_output": _truncate_text(report.run.final_output, 1200),
                "error_message": _truncate_text(report.run.error_message, 600),
            },
            "deterministic_summary": report_data.get("summary", {}),
            "deterministic_quality_score": report_data.get("quality_score", {}),
            "event_counts": report.event_counts,
            "operations": {
                "campaign": report.operations.campaign,
                "content_piece": report.operations.content_piece,
                "latest_metrics": report.operations.latest_metrics,
                "metric_count": report.operations.metric_count,
            },
            "memory_context": report.memory_context[:8],
            "skill_context": report.skill_context[:8],
            "skill_versions": report.skill_versions[:8],
            "tool_calls": tool_calls,
            "recent_events": [
                {
                    "type": event.type,
                    "message": _truncate_text(event.message, 240),
                    "payload": _redact_sensitive(event.payload),
                    "sequence": event.sequence,
                }
                for event in report.recent_events[-12:]
            ],
            "recent_errors": report_data.get("recent_errors", []),
        }
    )


def _candidate_to_report(candidate: EvolutionCandidate) -> Dict[str, Any]:
    return {
        "id": str(candidate.id),
        "candidate_type": candidate.candidate_type,
        "title": candidate.title,
        "description": candidate.description or "",
        "proposed_change": candidate.proposed_change or {},
        "eval_result": candidate.eval_result or {},
        "status": candidate.status,
        "source_run_id": str(candidate.source_run_id) if candidate.source_run_id else None,
        "created_at": candidate.created_at.isoformat(),
        "reviewed_at": candidate.reviewed_at.isoformat() if candidate.reviewed_at else None,
    }


def _ai_eval_fingerprint(run_id: UUID, evaluation: AgentRunAIEvaluationResponse) -> str:
    data = _model_to_dict(evaluation)
    proposal = data.get("proposal") or {}
    raw = json.dumps(
        {
            "kind": "ai_run_evaluation",
            "run_id": str(run_id),
            "priority": data.get("evolution_priority"),
            "proposal": {
                "candidate_type": proposal.get("candidate_type"),
                "target": proposal.get("target"),
                "action": proposal.get("action"),
            },
            "issues": [issue.get("evidence") for issue in data.get("issues", [])[:5] if isinstance(issue, dict)],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


async def _existing_ai_eval_candidate(
    db: AsyncSession,
    user: User,
    run_id: UUID,
    source_fingerprint: str,
) -> Optional[EvolutionCandidate]:
    result = await db.execute(
        select(EvolutionCandidate).where(
            EvolutionCandidate.user_id == user.id,
            EvolutionCandidate.source_run_id == run_id,
        )
    )
    for candidate in result.scalars().all():
        proposed_change = candidate.proposed_change or {}
        if proposed_change.get("source_fingerprint") == source_fingerprint:
            return candidate
    return None


async def _run_ai_evaluator(report: AgentRunReportResponse) -> AgentRunAIEvaluationResponse:
    context = _build_ai_evaluation_context(report)
    messages = [
        SystemMessage(
            content=(
                "你是企业级自进化 Agent 的评估器。"
                "你只能基于用户提供的 Run report 做判断，不能编造不存在的证据。"
                "确定性评分是事实底座，你需要补充业务贴合度、工具选择、记忆/Skill 使用质量和可进化方向。"
                "如果证据不足，必须明确写证据不足。"
                "proposal 只能是候选建议，不允许自动改代码、不允许自动发布、不允许绕过人工审核。"
                "当没有明确可执行改进时，proposal 设为 null。"
            )
        ),
        HumanMessage(
            content=(
                "请对以下 Agent Run 进行结构化 AI 评估，并在有明确改进价值时给出一个 evolution proposal。\n\n"
                f"{json.dumps(context, ensure_ascii=False, indent=2)}"
            )
        ),
    ]
    structured_llm = llm_service.llm_extract.with_structured_output(AgentRunAIEvaluationResponse, include_raw=True)
    result = await structured_llm.ainvoke(messages)
    parsed = result.get("parsed") if isinstance(result, dict) else result
    if not isinstance(parsed, AgentRunAIEvaluationResponse):
        raise ValueError("AI 评估返回结构无效")
    return parsed


async def _get_owned_run(db: AsyncSession, user: User, run_id: UUID) -> AgentRun:
    result = await db.execute(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user.id)
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Agent Run")
    return run


async def _get_operations_context(db: AsyncSession, user: User, run_id: UUID) -> Dict[str, Optional[str]]:
    link = await _get_primary_operations_link(db, user, run_id)
    if link is None:
        return {"campaign_id": None, "content_piece_id": None}
    return {
        "campaign_id": str(link.campaign_id) if link.campaign_id else None,
        "content_piece_id": str(link.content_piece_id) if link.content_piece_id else None,
    }


async def _get_primary_operations_link(
    db: AsyncSession,
    user: User,
    run_id: UUID,
) -> Optional[AgentRunOperationalLink]:
    result = await db.execute(
        select(AgentRunOperationalLink)
        .where(
            AgentRunOperationalLink.run_id == run_id,
            AgentRunOperationalLink.user_id == user.id,
        )
        .order_by(
            AgentRunOperationalLink.content_piece_id.is_(None),
            AgentRunOperationalLink.created_at.desc(),
        )
        .limit(1)
    )
    return result.scalars().first()


async def _run_to_owned_response(db: AsyncSession, user: User, run: AgentRun) -> AgentRunResponse:
    response = _run_to_response(run)
    response.operations_context = await _get_operations_context(db, user, run.id)
    return response


async def _create_operations_link_if_needed(
    db: AsyncSession,
    user: User,
    run: AgentRun,
    metadata: Dict[str, Any],
) -> None:
    campaign_id = _parse_optional_uuid(metadata.get("campaign_id"))
    content_piece_id = _parse_optional_uuid(metadata.get("content_piece_id"))
    if campaign_id is None and content_piece_id is None:
        return

    if campaign_id is not None:
        campaign_result = await db.execute(select(Campaign.id).where(Campaign.id == campaign_id, Campaign.user_id == user.id))
        if campaign_result.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Campaign")

    if content_piece_id is not None:
        content_result = await db.execute(
            select(ContentPiece.id).where(ContentPiece.id == content_piece_id, ContentPiece.user_id == user.id)
        )
        if content_result.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Content Piece")

    existing = await _get_primary_operations_link(db, user, run.id)
    if existing is not None:
        changed = False
        if existing.campaign_id is None and campaign_id is not None:
            existing.campaign_id = campaign_id
            changed = True
        if existing.content_piece_id is None and content_piece_id is not None:
            existing.content_piece_id = content_piece_id
            changed = True
        if changed:
            await db.flush()
        return

    db.add(
        AgentRunOperationalLink(
            user_id=user.id,
            run_id=run.id,
            campaign_id=campaign_id,
            content_piece_id=content_piece_id,
        )
    )
    await db.flush()


def _parse_optional_uuid(value: Any) -> Optional[UUID]:
    if not value:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="运营对象 ID 格式无效")


@router.post("/runs", response_model=AgentRunResponse)
async def create_agent_run(
    request: AgentRunCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> AgentRunResponse:
    runtime = AgentRuntime(db=db, user=current_user)
    run = await runtime.create_and_run(
        input_text=request.input_text,
        title=request.title,
        metadata=request.metadata,
    )
    await _create_operations_link_if_needed(db, current_user, run, request.metadata)
    return await _run_to_owned_response(db, current_user, run)


@router.post("/runs/async", response_model=AgentRunResponse)
async def create_agent_run_async(
    request: AgentRunCreateRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> AgentRunResponse:
    metadata = AgentRuntime(db=db, user=current_user)._prepare_metadata(request.metadata or {}, request.input_text)
    run = AgentRun(
        id=uuid.uuid4(),
        user_id=current_user.id,
        title=request.title or "Agent Task",
        input_text=request.input_text,
        status="queued",
        metadata_json=metadata,
        updated_at=datetime.utcnow(),
    )
    db.add(run)
    await db.flush()
    await _create_operations_link_if_needed(db, current_user, run, metadata)
    await db.commit()
    await db.refresh(run)
    background_tasks.add_task(_run_agent_in_background, run.id, current_user.id)
    return await _run_to_owned_response(db, current_user, run)


@router.get("/runs", response_model=List[AgentRunResponse])
async def list_agent_runs(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[AgentRunResponse]:
    result = await db.execute(
        select(AgentRun)
        .where(AgentRun.user_id == current_user.id)
        .order_by(AgentRun.created_at.desc())
        .limit(limit)
    )
    return [await _run_to_owned_response(db, current_user, run) for run in result.scalars().all()]


@router.get("/runs/{run_id}", response_model=AgentRunResponse)
async def get_agent_run(
    run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> AgentRunResponse:
    run = await _get_owned_run(db, current_user, run_id)
    return await _run_to_owned_response(db, current_user, run)


async def _build_agent_run_report(
    db: AsyncSession,
    current_user: User,
    run_id: UUID,
) -> AgentRunReportResponse:
    run = await _get_owned_run(db, current_user, run_id)

    event_result = await db.execute(
        select(AgentEvent)
        .where(AgentEvent.run_id == run_id)
        .order_by(AgentEvent.sequence.asc(), AgentEvent.created_at.asc())
    )
    events = list(event_result.scalars().all())

    tool_call_result = await db.execute(
        select(AgentToolCall)
        .where(AgentToolCall.run_id == run_id, AgentToolCall.user_id == current_user.id)
        .order_by(AgentToolCall.created_at.asc())
    )
    tool_calls = list(tool_call_result.scalars().all())

    operations = await _get_run_report_operations(db, current_user, run_id)
    event_counts: Dict[str, int] = {}
    for event in events:
        event_counts[event.event_type] = event_counts.get(event.event_type, 0) + 1

    memory_payload = _latest_event_payload(events, "memory_loaded")
    memory_context = memory_payload.get("memory_context") or []
    if not isinstance(memory_context, list):
        memory_context = []
    memory_count = memory_payload.get("count")
    if not isinstance(memory_count, int):
        memory_count = len(memory_context)

    skill_payload = _latest_event_payload(events, "skills_loaded")
    skill_context = skill_payload.get("skill_context") or []
    if not isinstance(skill_context, list):
        skill_context = []
    skill_count = skill_payload.get("count")
    if not isinstance(skill_count, int):
        skill_count = len(skill_context)
    skill_versions = [
        item
        for item in (skill_payload.get("skill_versions") or [])
        if isinstance(item, dict)
    ]

    failed_tool_calls = [
        call
        for call in tool_calls
        if call.status in {"failed", "failure", "error", "rejected"} or bool(call.error_message)
    ]
    approval_required_count = sum(
        1
        for call in tool_calls
        if call.status == "approval_required" or call.approval_status == "pending"
    )
    approved_tool_call_count = sum(
        1
        for call in tool_calls
        if call.status == "success" and call.approval_status in {"approved", "auto_reviewed", "full_access", "not_required"}
    )

    recent_errors = [
        AgentRunReportErrorResponse(
            source=f"tool:{call.tool_name}",
            message=call.error_message or call.status,
            created_at=call.finished_at.isoformat() if call.finished_at else call.created_at.isoformat(),
        )
        for call in failed_tool_calls[-5:]
    ]
    if run.error_message:
        recent_errors.insert(
            0,
            AgentRunReportErrorResponse(
                source="run",
                message=run.error_message,
                created_at=run.finished_at.isoformat() if run.finished_at else run.updated_at.isoformat(),
            ),
        )

    latest_metrics = operations.latest_metrics or {}
    summary = AgentRunReportSummaryResponse(
        duration_ms=_run_duration_ms(run),
        plan_step_count=len(run.plan or []),
        event_count=len(events),
        tool_call_count=len(tool_calls),
        failed_tool_call_count=len(failed_tool_calls),
        approval_required_count=approval_required_count,
        approved_tool_call_count=approved_tool_call_count,
        memory_count=memory_count,
        skill_count=skill_count,
        metric_snapshot_count=operations.metric_count,
        latest_engagement_rate=latest_metrics.get("engagement_rate") if latest_metrics else None,
        latest_conversion_rate=latest_metrics.get("conversion_rate") if latest_metrics else None,
    )

    return AgentRunReportResponse(
        run=await _run_to_owned_response(db, current_user, run),
        summary=summary,
        quality_score=_build_run_quality_score(
            run=run,
            summary=summary,
            operations=operations,
            tool_calls=tool_calls,
        ),
        event_counts=event_counts,
        memory_context=[str(item) for item in memory_context if item],
        skill_context=[str(item) for item in skill_context if item],
        skill_versions=skill_versions,
        operations=operations,
        tool_calls=[_tool_call_to_response(call) for call in tool_calls],
        recent_events=[_event_to_report_response(event) for event in events[-12:]],
        recent_errors=recent_errors,
    )


@router.get("/runs/{run_id}/report", response_model=AgentRunReportResponse)
async def get_agent_run_report(
    run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> AgentRunReportResponse:
    return await _build_agent_run_report(db, current_user, run_id)


@router.post("/runs/{run_id}/ai-evaluate", response_model=AgentRunAIEvaluateResponse)
async def ai_evaluate_agent_run(
    run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> AgentRunAIEvaluateResponse:
    report = await _build_agent_run_report(db, current_user, run_id)
    try:
        evaluation = await _run_ai_evaluator(report)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"AI 评估失败: {exc}")

    proposal = evaluation.proposal
    if proposal is None:
        return AgentRunAIEvaluateResponse(
            ai_evaluation=evaluation,
            created_candidate=None,
            created=False,
            reason="AI 评估未发现明确可执行的进化候选",
        )

    if proposal.confidence < 50 or evaluation.evolution_priority == "low":
        return AgentRunAIEvaluateResponse(
            ai_evaluation=evaluation,
            created_candidate=None,
            created=False,
            reason="AI 评估优先级或置信度不足，仅保留评估结果，不生成候选",
        )

    candidate_type = proposal.candidate_type
    allowed_types = {"prompt_improvement", "visual_template_improvement", "workflow_strategy", "skill_improvement"}
    if candidate_type not in allowed_types:
        candidate_type = "workflow_strategy"

    source_fingerprint = f"ai_run_eval:{run_id}:{_ai_eval_fingerprint(run_id, evaluation)}"
    existing = await _existing_ai_eval_candidate(db, current_user, run_id, source_fingerprint)
    if existing is not None:
        return AgentRunAIEvaluateResponse(
            ai_evaluation=evaluation,
            created_candidate=_candidate_to_report(existing),
            created=False,
            reason="相同 Run 的 AI 评估候选已存在，未重复创建",
        )

    candidate = EvolutionCandidate(
        user_id=current_user.id,
        candidate_type=candidate_type,
        title=(proposal.title or "AI Run 评估候选")[:200],
        description=proposal.description,
        proposed_change={
            "target": proposal.target or "agent_runtime.planner_strategy",
            "action": proposal.action,
            "expected_impact": proposal.expected_impact,
            "confidence": proposal.confidence,
            "source_run_id": str(run_id),
            "source_fingerprint": source_fingerprint,
            "guardrail": "candidate_only_no_auto_publish",
            "ai_evaluation": _model_to_dict(evaluation),
            "deterministic_quality_score": _model_to_dict(report.quality_score),
        },
        eval_result={
            "status": "ai_evaluated_pending_human_review",
            "evaluator": "llm_structured_output",
            "business_alignment_score": evaluation.business_alignment_score,
            "tool_use_score": evaluation.tool_use_score,
            "memory_skill_score": evaluation.memory_skill_score,
            "evolution_priority": evaluation.evolution_priority,
            "requires_human_review": True,
            "source_run_id": str(run_id),
        },
        status="candidate",
        source_run_id=run_id,
    )
    db.add(candidate)
    await db.flush()
    return AgentRunAIEvaluateResponse(
        ai_evaluation=evaluation,
        created_candidate=_candidate_to_report(candidate),
        created=True,
        reason="AI 评估已生成进化候选，仍需人工审核和发布",
    )


@router.get("/runs/{run_id}/tool-calls", response_model=List[AgentToolCallResponse])
async def list_agent_run_tool_calls(
    run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[AgentToolCallResponse]:
    await _get_owned_run(db, current_user, run_id)
    result = await db.execute(
        select(AgentToolCall)
        .where(AgentToolCall.run_id == run_id, AgentToolCall.user_id == current_user.id)
        .order_by(AgentToolCall.created_at.asc())
    )
    return [_tool_call_to_response(call) for call in result.scalars().all()]


@router.post("/runs/{run_id}/resume", response_model=AgentRunResponse)
async def resume_agent_run(
    run_id: UUID,
    request: AgentRunResumeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> AgentRunResponse:
    run = await _get_owned_run(db, current_user, run_id)
    runtime = AgentRuntime(db=db, user=current_user)
    updated_run = await runtime.resume_run(run, request.data)
    return await _run_to_owned_response(db, current_user, updated_run)


@router.get("/runs/{run_id}/events")
async def stream_agent_run_events(
    run_id: UUID,
    follow: bool = Query(default=False),
    after: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
):
    await _get_owned_run(db, current_user, run_id)
    channel = agent_run_channel(run_id)
    terminal_statuses = {"completed", "completed_with_budget_stop", "approval_required", "waiting_user_input", "rejected", "failed"}

    async def generate():
        await db.commit()
        last_sequence = after
        idle_ticks = 0
        notified = asyncio.Event()

        async def listener():
            try:
                async with await psycopg.AsyncConnection.connect(
                    settings.postgres_uri, autocommit=True
                ) as listen_conn:
                    await listen_conn.execute(f"LISTEN {channel}")
                    async for _ in listen_conn.notifies():
                        notified.set()
            except asyncio.CancelledError:
                pass

        listen_task = asyncio.create_task(listener())
        try:
            while True:
                notified.clear()
                try:
                    await asyncio.wait_for(notified.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass

                await db.rollback()
                result = await db.execute(
                    select(AgentEvent)
                    .where(AgentEvent.run_id == run_id, AgentEvent.sequence > last_sequence)
                    .order_by(AgentEvent.sequence.asc(), AgentEvent.created_at.asc())
                )
                events = list(result.scalars().all())
                for event in events:
                    last_sequence = max(last_sequence, event.sequence)
                    payload = {
                        "id": str(event.id),
                        "type": event.event_type,
                        "message": event.message,
                        "payload": event.payload or {},
                        "sequence": event.sequence,
                        "created_at": event.created_at.isoformat(),
                    }
                    yield f"event: {event.event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

                run = await _get_owned_run(db, current_user, run_id)
                if not follow or run.status in terminal_statuses:
                    yield "event: done\ndata: {}\n\n"
                    break

                if events:
                    idle_ticks = 0
                else:
                    idle_ticks += 1
                    if idle_ticks >= 15:
                        yield f"event: heartbeat\ndata: {json.dumps({'sequence': last_sequence}, ensure_ascii=False)}\n\n"
                        idle_ticks = 0
        finally:
            listen_task.cancel()
            try:
                await listen_task
            except asyncio.CancelledError:
                pass

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
