"""Tool registry and audited tool execution for the enterprise agent."""
import asyncio
import re
import shlex
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Type
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentRun, AgentTool, AgentToolCall, MCPServer, MCPTool
from app.models.operations import CreativeAsset, ContentPiece, MetricSnapshot, TrendSource
from app.models.user import User
from app.services import get_image_service, get_llm_service, get_trend_service
from app.services.trend_service import fetch_text, validate_public_http_url


MCP_TOOL_TIMEOUT_SECONDS = 60
PERMISSION_MODE_DEFAULT = "default"
PERMISSION_MODE_AUTO_REVIEW = "auto_review"
PERMISSION_MODE_FULL_ACCESS = "full_access"
ALLOWED_PERMISSION_MODES = {
    PERMISSION_MODE_DEFAULT,
    PERMISSION_MODE_AUTO_REVIEW,
    PERMISSION_MODE_FULL_ACCESS,
}
TREND_CONTEXT_MARKER = "合规趋势参考，仅作为选题依据"


class PlanTopicsArgs(BaseModel):
    """Arguments for generating content topics."""

    topic_direction: str = Field(..., min_length=1, description="业务主题、内容方向或运营目标")


class WriteDraftArgs(BaseModel):
    """Arguments for writing a platform-aware content draft."""

    topic: str = Field(..., min_length=1, description="已选定的内容选题")


class ExtractVisualPayloadArgs(BaseModel):
    """Arguments for extracting visual briefs from article content."""

    article_content: str = Field(..., min_length=1, description="用于提炼视觉要点的正文内容")
    topic_direction: str = Field(default="", description="可选：业务主题或内容方向")
    selected_topic: str = Field(default="", description="可选：选题标题")


class GenerateImageArgs(BaseModel):
    """Arguments for generating one supporting image."""

    prompt: str = Field(..., min_length=1, description="图片生成提示词或视觉 brief")


class QueryArgs(BaseModel):
    """Arguments for lookup-style tools."""

    query: str = Field(..., min_length=1, description="查询关键词")


class FetchTrendsArgs(BaseModel):
    """Arguments for fetching compliant trend references."""

    platform: str = Field(default="auto", description="平台：auto/all/xiaohongshu/wechat_official_account/douyin/shipinhao")
    query: str = Field(default="", description="趋势关键词或业务主题")
    source_ids: List[str] = Field(default_factory=list, description="可选：指定趋势数据来源 ID")
    limit: int = Field(default=10, ge=1, le=30, description="最多返回条数")


class ToolRiskPolicy(BaseModel):
    """Permission policy applied to a tool call."""

    action: str = Field(..., description="allow or approval_required")
    approval_status: str = Field(..., description="audit approval status")
    permission_mode: str = Field(..., description="runtime permission mode")
    reason: str = Field(..., description="human-readable policy reason")


class ToolResult(BaseModel):
    """Unified result envelope for future external tools."""

    ok: bool = True
    data: Dict[str, Any] = Field(default_factory=dict)
    error: str = ""
    usage: Dict[str, Any] = Field(default_factory=dict)


class ToolCallAction(BaseModel):
    """Structured tool call action used by JSON Mode fallback."""

    tool_name: str = Field(..., min_length=1)
    tool_payload: Dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


def normalize_permission_mode(permission_mode: str) -> str:
    """Normalize Codex-like permission mode names."""
    mode = str(permission_mode or "").strip().lower()
    if mode in ALLOWED_PERMISSION_MODES:
        return mode
    return PERMISSION_MODE_DEFAULT


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    display_name: str
    description: str
    args_schema: Type[BaseModel]
    risk_level: str = "low"
    requires_approval: bool = False
    tool_type: str = "internal_tool"

    @property
    def input_schema(self) -> Dict[str, Any]:
        """Return the JSON Schema generated from the Pydantic args model."""
        return self.args_schema.model_json_schema()


DEFAULT_INTERNAL_TOOLS: List[ToolDefinition] = [
    ToolDefinition(
        name="content.plan_topics",
        display_name="生成内容选题",
        description="根据主题方向生成候选内容选题。",
        args_schema=PlanTopicsArgs,
    ),
    ToolDefinition(
        name="content.write_draft",
        display_name="撰写内容草稿",
        description="根据选题和平台要求生成内容草稿。",
        args_schema=WriteDraftArgs,
    ),
    ToolDefinition(
        name="content.extract_visual_payload",
        display_name="提取视觉内容",
        description="从文章中生成结构化视觉 brief 或海报要点。",
        args_schema=ExtractVisualPayloadArgs,
    ),
    ToolDefinition(
        name="content.generate_image",
        display_name="生成配图",
        description="根据视觉 brief 调用图片模型生成单张配图。",
        args_schema=GenerateImageArgs,
        risk_level="medium",
        requires_approval=True,
    ),
    ToolDefinition(
        name="content.search_history",
        display_name="搜索历史内容",
        description="搜索当前用户历史内容任务。第一版返回占位结果。",
        args_schema=QueryArgs,
    ),
    ToolDefinition(
        name="content.asset_lookup",
        display_name="查询素材资产",
        description="查询业务素材资产。第一版返回占位结果。",
        args_schema=QueryArgs,
    ),
    ToolDefinition(
        name="content.fetch_trends",
        display_name="今日热点 / 爆款参考",
        description="从用户配置的合规数据源获取趋势、热点和爆款参考，不逆向抓取受限平台。",
        args_schema=FetchTrendsArgs,
    ),
]


class ToolRegistry:
    """Registry for internal, MCP, and HTTP tools."""

    @staticmethod
    def to_llm_tool_name(tool_name: str) -> str:
        """Convert a registry tool name into an OpenAI-compatible function name."""
        safe = str(tool_name or "")
        safe = safe.replace("_", "__u__").replace("-", "__dash__").replace(".", "__dot__")
        safe = re.sub(r"[^a-zA-Z0-9_]", "_", safe)
        return safe[:64] or "unknown_tool"

    @staticmethod
    def from_llm_tool_name(llm_tool_name: str) -> str:
        """Convert an OpenAI-compatible function name back to the registry name."""
        name = str(llm_tool_name or "")
        return name.replace("__dot__", ".").replace("__dash__", "-").replace("__u__", "_")

    async def list_llm_tools(
        self,
        db: AsyncSession,
        user: User,
        permission_mode: str = PERMISSION_MODE_DEFAULT,
    ) -> List[Dict[str, Any]]:
        """Return enabled tools in OpenAI-compatible tool schema format."""
        tools: List[AgentTool] = []
        for tool in await self.list_tools(db):
            if not tool.is_enabled:
                continue
            if tool.tool_type == "mcp_tool":
                server_id = self._parse_uuid(tool.source_ref)
                if server_id is None:
                    continue
                server_result = await db.execute(
                    select(MCPServer.id).where(
                        MCPServer.id == server_id,
                        MCPServer.user_id == user.id,
                        MCPServer.is_enabled.is_(True),
                    )
                )
                if server_result.scalar_one_or_none() is None:
                    continue
            tools.append(tool)

        llm_tools: List[Dict[str, Any]] = []
        for tool in tools:
            policy = self.evaluate_tool_policy(tool, permission_mode)
            schema = tool.input_schema or {"type": "object", "properties": {}}
            if schema.get("type") != "object":
                schema = {"type": "object", "properties": {}}
            description = (
                f"{tool.description or tool.display_name}\n"
                f"Registry name: {tool.name}. Risk: {tool.risk_level}. "
                f"Policy under current permission mode: {policy['action']}."
            )
            llm_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": self.to_llm_tool_name(tool.name),
                        "description": description[:1000],
                        "parameters": schema,
                    },
                    "registry_name": tool.name,
                    "policy": policy,
                }
            )
        return llm_tools

    async def validate_tool_payload(
        self,
        db: AsyncSession,
        tool_name: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Validate a payload against the registered JSON schema subset we use."""
        tool = await self.get_tool(db, tool_name)
        if tool is None or not tool.is_enabled:
            raise ValueError(f"工具不可用: {tool_name}")
        if not isinstance(payload, dict):
            raise ValueError("工具参数必须是 JSON object")

        schema = tool.input_schema or {}
        required = schema.get("required") or []
        properties = schema.get("properties") or {}
        for field in required:
            if field not in payload or payload[field] in (None, ""):
                raise ValueError(f"工具参数缺少必填字段: {field}")

        for field, value in payload.items():
            expected = properties.get(field)
            if not isinstance(expected, dict) or value is None:
                continue
            expected_type = expected.get("type")
            if expected_type == "string" and not isinstance(value, str):
                raise ValueError(f"工具参数 {field} 必须是字符串")
            if expected_type == "object" and not isinstance(value, dict):
                raise ValueError(f"工具参数 {field} 必须是对象")
            if expected_type == "array" and not isinstance(value, list):
                raise ValueError(f"工具参数 {field} 必须是数组")
            if expected_type == "boolean" and not isinstance(value, bool):
                raise ValueError(f"工具参数 {field} 必须是布尔值")
            if expected_type in {"integer", "number"} and not isinstance(value, (int, float)):
                raise ValueError(f"工具参数 {field} 必须是数字")
        return dict(payload)

    async def execute_tool_call(
        self,
        db: AsyncSession,
        user: User,
        tool_name: str,
        payload: Dict[str, Any],
        run_id: Optional[UUID] = None,
        permission_mode: str = PERMISSION_MODE_DEFAULT,
        decision_reason: str = "",
        reasoning_summary: str = "",
        on_delta: Optional[Callable[[str], Any]] = None,
        approval_status: str = "not_required",
        skip_approval_check: bool = False,
    ) -> Dict[str, Any]:
        """Validate and invoke a tool through the unified audited path."""
        validated_payload = await self.validate_tool_payload(db, tool_name, payload)
        return await self.invoke_tool(
            db=db,
            user=user,
            tool_name=tool_name,
            payload=validated_payload,
            run_id=run_id,
            approval_status=approval_status,
            skip_approval_check=skip_approval_check,
            permission_mode=permission_mode,
            decision_reason=decision_reason,
            reasoning_summary=reasoning_summary,
            on_delta=on_delta,
        )

    def evaluate_tool_policy(self, tool: AgentTool, permission_mode: str) -> Dict[str, Any]:
        """Evaluate whether a tool can run under the requested permission mode."""
        mode = normalize_permission_mode(permission_mode)
        risk_level = str(tool.risk_level or "low").lower()
        requires_approval = bool(tool.requires_approval)

        if mode == PERMISSION_MODE_FULL_ACCESS:
            return {
                "action": "allow",
                "approval_status": "full_access",
                "permission_mode": mode,
                "reason": "完全访问权限：已启用工具自动执行并记录审计",
            }

        if mode == PERMISSION_MODE_AUTO_REVIEW:
            if risk_level in {"low", "medium"}:
                return {
                    "action": "allow",
                    "approval_status": "auto_reviewed",
                    "permission_mode": mode,
                    "reason": "自动审查通过：低/中风险已启用工具可自动执行",
                }
            return {
                "action": "approval_required",
                "approval_status": "pending",
                "permission_mode": mode,
                "reason": "自动审查未放行：高风险工具需要人工审批",
            }

        if requires_approval or risk_level in {"medium", "high", "critical"}:
            return {
                "action": "approval_required",
                "approval_status": "pending",
                "permission_mode": mode,
                "reason": "默认权限：中高风险或标记审批的工具需要人工审批",
            }

        return {
            "action": "allow",
            "approval_status": "not_required",
            "permission_mode": mode,
            "reason": "默认权限：低风险已启用工具可自动执行",
        }

    async def ensure_default_tools(self, db: AsyncSession) -> None:
        """Create built-in safe tools if they do not exist."""
        for definition in DEFAULT_INTERNAL_TOOLS:
            result = await db.execute(select(AgentTool).where(AgentTool.name == definition.name))
            existing = result.scalar_one_or_none()
            if existing:
                existing.display_name = definition.display_name
                existing.description = definition.description
                existing.input_schema = definition.input_schema
                existing.risk_level = definition.risk_level
                existing.requires_approval = definition.requires_approval
                existing.source_ref = existing.source_ref or "builtin"
                continue

            db.add(
                AgentTool(
                    name=definition.name,
                    display_name=definition.display_name,
                    tool_type=definition.tool_type,
                    description=definition.description,
                    input_schema=definition.input_schema,
                    risk_level=definition.risk_level,
                    requires_approval=definition.requires_approval,
                    is_enabled=True,
                    source_ref="builtin",
                )
            )

    async def list_tools(self, db: AsyncSession) -> List[AgentTool]:
        await self.ensure_default_tools(db)
        result = await db.execute(select(AgentTool).order_by(AgentTool.name.asc()))
        return list(result.scalars().all())

    async def get_tool(self, db: AsyncSession, tool_name: str) -> Optional[AgentTool]:
        await self.ensure_default_tools(db)
        result = await db.execute(select(AgentTool).where(AgentTool.name == tool_name))
        return result.scalar_one_or_none()

    async def invoke_tool(
        self,
        db: AsyncSession,
        user: User,
        tool_name: str,
        payload: Dict[str, Any],
        run_id: Optional[UUID] = None,
        approval_status: str = "not_required",
        skip_approval_check: bool = False,
        permission_mode: str = PERMISSION_MODE_DEFAULT,
        decision_reason: str = "",
        reasoning_summary: str = "",
        on_delta: Optional[Callable[[str], Any]] = None,
    ) -> Dict[str, Any]:
        """Invoke a registered tool and persist an audit record."""
        tool = await self.get_tool(db, tool_name)
        if tool is None or not tool.is_enabled:
            raise ValueError(f"工具不可用: {tool_name}")

        policy = self.evaluate_tool_policy(tool, permission_mode)
        effective_approval_status = approval_status
        if approval_status == "not_required":
            effective_approval_status = policy["approval_status"]

        call = AgentToolCall(
            run_id=run_id,
            user_id=user.id,
            tool_name=tool.name,
            tool_type=tool.tool_type,
            status="running",
            input_payload=payload,
            approval_status=effective_approval_status,
        )
        db.add(call)

        if policy["action"] == "approval_required" and not skip_approval_check:
            call.status = "approval_required"
            call.output_payload = {
                "policy": policy,
                "decision_reason": decision_reason,
                "reasoning_summary": reasoning_summary,
            }
            call.finished_at = datetime.utcnow()
            return {
                "status": "approval_required",
                "tool_name": tool.name,
                "policy": policy,
                "message": "该工具需要人工审批后执行",
            }

        started_at = time.perf_counter()
        try:
            if tool.tool_type == "internal_tool":
                output = await self._invoke_internal(db, user, tool.name, payload, on_delta=on_delta)
            elif tool.tool_type == "mcp_tool":
                output = await self._invoke_mcp_tool(db, user, tool, payload)
            else:
                output = await self._invoke_http_tool(db, user, tool, payload)

            call.status = "success"
            call.output_payload = self._with_audit(output, policy, decision_reason, reasoning_summary)
            return output
        except Exception as exc:
            call.status = "failed"
            call.error_message = str(exc)
            raise
        finally:
            call.duration_ms = int((time.perf_counter() - started_at) * 1000)
            call.finished_at = datetime.utcnow()

    def _with_audit(
        self,
        output: Dict[str, Any],
        policy: Dict[str, Any],
        decision_reason: str,
        reasoning_summary: str = "",
    ) -> Dict[str, Any]:
        """Attach audit metadata without hiding the tool's original fields."""
        payload = dict(output or {})
        payload["_audit"] = {
            "policy": policy,
            "decision_reason": decision_reason,
            "reasoning_summary": reasoning_summary,
        }
        return payload

    async def _invoke_internal(
        self,
        db: AsyncSession,
        user: User,
        tool_name: str,
        payload: Dict[str, Any],
        on_delta: Optional[Callable[[str], Any]] = None,
    ) -> Dict[str, Any]:
        if tool_name == "content.plan_topics":
            topic_direction = str(payload.get("topic_direction", "")).strip()
            if not topic_direction:
                raise ValueError("topic_direction 不能为空")
            topics_response, usage = await get_llm_service().stream_plan_topics_with_usage(
                topic_direction,
                on_chunk=on_delta,
            )
            topics = [item.title for item in topics_response.topics]
            return {
                "topics": topics,
                "topic_evidence": build_topic_evidence(topics, payload),
                "usage": usage.__dict__,
            }

        if tool_name == "content.write_draft":
            topic = str(payload.get("topic", "")).strip()
            if not topic:
                raise ValueError("topic 不能为空")
            stream_result = await get_llm_service().stream_write_draft_with_usage(topic, on_chunk=on_delta)
            content = stream_result.content
            usage = stream_result.usage
            return {"article_content": content, "usage": usage.__dict__}

        if tool_name == "content.extract_visual_payload":
            article_content = str(payload.get("article_content", "")).strip()
            if not article_content:
                raise ValueError("article_content 不能为空")
            visual_points, usage = await get_llm_service().extract_visual_points(
                article_content=article_content,
                topic_direction=str(payload.get("topic_direction", "")),
                selected_topic=str(payload.get("selected_topic", "")),
            )
            return {"visual_points": visual_points, "usage": usage.__dict__}

        if tool_name == "content.generate_image":
            prompt = str(payload.get("prompt", "")).strip()
            if not prompt:
                raise ValueError("prompt 不能为空")
            url = await get_image_service().generate_single_image(prompt)
            return {"url": url, "success": url is not None}

        if tool_name == "content.search_history":
            return await self._search_history(db, user, str(payload.get("query", "")).strip())

        if tool_name == "content.asset_lookup":
            return await self._asset_lookup(db, user, str(payload.get("query", "")).strip())

        if tool_name == "content.fetch_trends":
            return await get_trend_service().fetch_trends(
                db=db,
                user=user,
                platform=str(payload.get("platform", "auto")),
                query=str(payload.get("query", "")),
                source_ids=[str(item) for item in payload.get("source_ids", []) if str(item).strip()],
                limit=int(payload.get("limit", 10) or 10),
            )

        raise ValueError(f"未知内部工具: {tool_name}")

    async def _invoke_http_tool(
        self,
        db: AsyncSession,
        user: User,
        tool: AgentTool,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Invoke a configured HTTP tool through user-owned TrendSource records only."""
        source_id = self._parse_uuid(tool.source_ref or str(payload.get("source_id", "")))
        if source_id is None:
            raise ValueError("HTTP 工具必须绑定一个趋势数据来源 source_ref，不能由模型任意传 URL")

        result = await db.execute(
            select(TrendSource).where(
                TrendSource.id == source_id,
                TrendSource.user_id == user.id,
                TrendSource.status == "active",
            )
        )
        source = result.scalar_one_or_none()
        if source is None:
            raise ValueError("HTTP 工具绑定的数据来源不可用或无权访问")

        await validate_public_http_url(source.url)
        try:
            content = await fetch_text(source.url, headers=source.headers_json or {})
            source.last_error = ""
            source.last_checked_at = datetime.utcnow()
            return {
                "status": "success",
                "tool_name": tool.name,
                "source_id": str(source.id),
                "source_name": source.name,
                "content_preview": self._truncate(content, 4000),
            }
        except (httpx.HTTPError, ValueError) as exc:
            source.last_error = str(exc)[:1000]
            source.last_checked_at = datetime.utcnow()
            raise

    async def _search_history(self, db: AsyncSession, user: User, query: str) -> Dict[str, Any]:
        if not query:
            raise ValueError("query 不能为空")

        contents = await self._search_content_pieces(db, user, query, limit=8)
        latest_metrics = await self._latest_metrics_by_content(db, user, [item.id for item in contents])
        runs = await self._search_agent_runs(db, user, query, limit=5)

        content_results = [
            self._content_history_item(content, latest_metrics.get(content.id))
            for content in contents
        ]
        run_results = [
            {
                "id": str(run.id),
                "title": run.title,
                "status": run.status,
                "input_text": self._truncate(run.input_text, 240),
                "final_output": self._truncate(run.final_output, 360),
                "created_at": run.created_at.isoformat(),
                "updated_at": run.updated_at.isoformat(),
            }
            for run in runs
        ]
        return {
            "query": query,
            "results": content_results,
            "runs": run_results,
            "count": len(content_results) + len(run_results),
            "message": "已检索历史内容、指标和 Agent 任务记录" if content_results or run_results else "没有找到匹配的历史记录",
        }

    async def _asset_lookup(self, db: AsyncSession, user: User, query: str) -> Dict[str, Any]:
        if not query:
            raise ValueError("query 不能为空")

        asset_result = await db.execute(
            select(CreativeAsset)
            .where(
                CreativeAsset.user_id == user.id,
                or_(
                    CreativeAsset.uri.ilike(f"%{query}%"),
                    CreativeAsset.source.ilike(f"%{query}%"),
                ),
            )
            .order_by(desc(CreativeAsset.created_at))
            .limit(8)
        )
        assets = list(asset_result.scalars().all())
        contents = await self._search_content_pieces(db, user, query, limit=6)
        latest_metrics = await self._latest_metrics_by_content(db, user, [item.id for item in contents])

        return {
            "query": query,
            "assets": [
                {
                    "id": str(asset.id),
                    "content_piece_id": str(asset.content_piece_id) if asset.content_piece_id else None,
                    "asset_type": asset.asset_type,
                    "uri": asset.uri,
                    "source": asset.source,
                    "metadata": asset.metadata_json or {},
                    "created_at": asset.created_at.isoformat(),
                }
                for asset in assets
            ],
            "content_references": [
                self._content_history_item(content, latest_metrics.get(content.id))
                for content in contents
            ],
            "count": len(assets) + len(contents),
            "message": "已检索素材记录和可复用内容案例" if assets or contents else "没有找到匹配素材；可先在运营反馈中沉淀内容记录或素材地址",
        }

    async def _search_content_pieces(
        self,
        db: AsyncSession,
        user: User,
        query: str,
        limit: int,
    ) -> List[ContentPiece]:
        result = await db.execute(
            select(ContentPiece)
            .where(
                ContentPiece.user_id == user.id,
                or_(
                    ContentPiece.title.ilike(f"%{query}%"),
                    ContentPiece.topic.ilike(f"%{query}%"),
                    ContentPiece.body.ilike(f"%{query}%"),
                    ContentPiece.platform.ilike(f"%{query}%"),
                    ContentPiece.status.ilike(f"%{query}%"),
                ),
            )
            .order_by(desc(ContentPiece.updated_at), desc(ContentPiece.created_at))
            .limit(limit)
        )
        return list(result.scalars().all())

    async def _search_agent_runs(
        self,
        db: AsyncSession,
        user: User,
        query: str,
        limit: int,
    ) -> List[AgentRun]:
        result = await db.execute(
            select(AgentRun)
            .where(
                AgentRun.user_id == user.id,
                or_(
                    AgentRun.title.ilike(f"%{query}%"),
                    AgentRun.input_text.ilike(f"%{query}%"),
                    AgentRun.final_output.ilike(f"%{query}%"),
                ),
            )
            .order_by(desc(AgentRun.updated_at), desc(AgentRun.created_at))
            .limit(limit)
        )
        return list(result.scalars().all())

    async def _latest_metrics_by_content(
        self,
        db: AsyncSession,
        user: User,
        content_ids: List[UUID],
    ) -> Dict[UUID, MetricSnapshot]:
        if not content_ids:
            return {}
        result = await db.execute(
            select(MetricSnapshot)
            .where(MetricSnapshot.user_id == user.id, MetricSnapshot.content_piece_id.in_(content_ids))
            .order_by(desc(MetricSnapshot.captured_at), desc(MetricSnapshot.created_at))
        )
        latest: Dict[UUID, MetricSnapshot] = {}
        for metric in result.scalars().all():
            latest.setdefault(metric.content_piece_id, metric)
        return latest

    def _content_history_item(
        self,
        content: ContentPiece,
        metric: Optional[MetricSnapshot],
    ) -> Dict[str, Any]:
        return {
            "id": str(content.id),
            "title": content.title,
            "topic": content.topic,
            "platform": content.platform,
            "content_type": content.content_type,
            "status": content.status,
            "body_preview": self._truncate(content.body, 360),
            "published_url": content.published_url,
            "created_at": content.created_at.isoformat(),
            "updated_at": content.updated_at.isoformat(),
            "performance_signal": self._performance_signal(metric, content.metadata_json or {}) if metric else (content.metadata_json or {}).get("latest_metric_feedback", {}).get("signal", {}),
            "latest_metrics": self._metric_item(metric) if metric else {},
        }

    def _metric_item(self, metric: MetricSnapshot) -> Dict[str, Any]:
        return {
            "id": str(metric.id),
            "platform": metric.platform,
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
            "captured_at": metric.captured_at.isoformat(),
        }

    def _performance_signal(self, metric: MetricSnapshot, metadata: Dict[str, Any]) -> Dict[str, Any]:
        existing = (metadata.get("latest_metric_feedback") or {}).get("signal")
        if isinstance(existing, dict) and existing:
            return existing
        engagement_rate = float(metric.engagement_rate or 0)
        conversion_rate = float(metric.conversion_rate or 0)
        level = "weak"
        label = "表现偏弱"
        if engagement_rate >= 0.08 or metric.conversions > 0:
            level = "strong"
            label = "表现较好"
        elif engagement_rate >= 0.03:
            level = "medium"
            label = "表现中等"
        return {
            "level": level,
            "label": label,
            "score": engagement_rate + conversion_rate * 3,
            "engagement_rate": engagement_rate,
            "conversion_rate": conversion_rate,
            "sample_size": metric.impressions or metric.views or 0,
        }

    def _truncate(self, value: str, max_chars: int) -> str:
        text = str(value or "").strip()
        return text if len(text) <= max_chars else text[:max_chars] + "..."

    async def _invoke_mcp_tool(
        self,
        db: AsyncSession,
        user: User,
        tool: AgentTool,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        server_id = self._parse_uuid(tool.source_ref)
        if server_id is None:
            raise ValueError(f"MCP 工具缺少有效 server 引用: {tool.name}")

        server_result = await db.execute(
            select(MCPServer).where(MCPServer.id == server_id, MCPServer.user_id == user.id)
        )
        server = server_result.scalar_one_or_none()
        if server is None or not server.is_enabled:
            raise ValueError(f"MCP Server 不可用: {tool.source_ref}")

        mcp_tool_name = self._extract_mcp_tool_name(tool.name, server.name)
        mcp_tool_result = await db.execute(
            select(MCPTool).where(
                MCPTool.server_id == server.id,
                MCPTool.name == mcp_tool_name,
            )
        )
        mcp_tool = mcp_tool_result.scalar_one_or_none()
        if mcp_tool is None or not mcp_tool.is_enabled:
            raise ValueError(f"MCP 工具未启用: {mcp_tool_name}")

        try:
            from langchain_mcp_adapters.client import MultiServerMCPClient
        except ImportError as exc:
            raise RuntimeError("缺少 langchain-mcp-adapters 依赖，请先安装 requirements.txt") from exc

        client = MultiServerMCPClient(self._build_mcp_client_config(server))
        langchain_tools = await asyncio.wait_for(
            client.get_tools(server_name=server.name),
            timeout=MCP_TOOL_TIMEOUT_SECONDS,
        )
        matched_tool = next((item for item in langchain_tools if item.name == mcp_tool.name), None)
        if matched_tool is None:
            raise ValueError(f"MCP Server 未返回工具: {mcp_tool.name}")

        result = await asyncio.wait_for(
            matched_tool.ainvoke(payload),
            timeout=MCP_TOOL_TIMEOUT_SECONDS,
        )
        return {
            "status": "success",
            "tool_name": tool.name,
            "mcp_server": server.name,
            "mcp_tool": mcp_tool.name,
            "result": self._to_jsonable(result),
        }

    def _build_mcp_client_config(self, server: MCPServer) -> Dict[str, Any]:
        if server.transport == "stdio":
            if not server.command:
                raise ValueError("stdio MCP server 需要 command")
            parts = shlex.split(server.command)
            if not parts:
                raise ValueError("stdio MCP server command 不能为空")
            return {
                server.name: {
                    "transport": "stdio",
                    "command": parts[0],
                    "args": parts[1:],
                    "env": server.env or {},
                }
            }

        if server.transport in ("streamable_http", "sse"):
            if not server.url:
                raise ValueError(f"{server.transport} MCP server 需要 url")
            return {
                server.name: {
                    "transport": server.transport,
                    "url": server.url,
                }
            }

        raise ValueError(f"不支持的 MCP transport: {server.transport}")

    def _extract_mcp_tool_name(self, registry_name: str, server_name: str) -> str:
        prefix = f"mcp.{server_name}."
        if registry_name.startswith(prefix):
            return registry_name[len(prefix):]
        return registry_name.rsplit(".", 1)[-1]

    def _parse_uuid(self, value: str) -> Optional[UUID]:
        try:
            return UUID(str(value))
        except (TypeError, ValueError):
            return None

    def _to_jsonable(self, value: Any) -> Any:
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {str(key): self._to_jsonable(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [self._to_jsonable(item) for item in value]
        if hasattr(value, "model_dump"):
            return self._to_jsonable(value.model_dump())
        if hasattr(value, "dict"):
            return self._to_jsonable(value.dict())
        return str(value)


def build_topic_evidence(topics: List[str], payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Attach lightweight trend evidence hints to generated topics."""
    topic_direction = str((payload or {}).get("topic_direction") or "")
    references = extract_trend_references(topic_direction)
    if not references:
        return []

    evidence: List[Dict[str, Any]] = []
    for index, topic in enumerate(topics):
        ref = references[index % len(references)]
        evidence.append(
            {
                "topic": topic,
                "reference_title": ref.get("title", ""),
                "source": ref.get("source", ""),
                "summary": ref.get("summary", ""),
                "url": ref.get("url", ""),
                "note": "该选题参考了已配置趋势来源中的公开信息线索，不代表直接复刻外部标题。",
            }
        )
    return evidence


def extract_trend_references(topic_direction: str) -> List[Dict[str, str]]:
    if TREND_CONTEXT_MARKER not in topic_direction:
        return []

    references: List[Dict[str, str]] = []
    pattern = re.compile(
        r"\d+\.\s*《(?P<title>[^》]+)》\s*来源：(?P<source>[^\\n]+?)(?:\s*链接：(?P<url>\\S+))?\s*摘要：(?P<summary>.*)"
    )
    for line in topic_direction.splitlines():
        match = pattern.search(line.strip())
        if not match:
            continue
        references.append(
            {
                "title": match.group("title").strip(),
                "source": match.group("source").strip(),
                "url": (match.group("url") or "").strip(),
                "summary": match.group("summary").strip()[:240],
            }
        )
        if len(references) >= 8:
            break
    return references


tool_registry = ToolRegistry()
