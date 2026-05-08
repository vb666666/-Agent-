"""Self-evolution candidate API."""
import hashlib
import json
from datetime import datetime
from typing import Any, Dict, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.runtime import AgentRuntime
from app.core.db import get_async_session
from app.dependencies.auth import get_current_user
from app.api.v1.skills import CONVERSION_SCORE_WEIGHT, _evaluate_skill_version
from app.models.agent import AgentEvent, AgentMemory, AgentRun, AgentSkill, AgentSkillVersion, EvolutionCandidate
from app.models.operations import AgentRunOperationalLink, ContentPiece, MetricSnapshot
from app.models.user import User
from app.services.llm_service import llm_service

router = APIRouter(prefix="/evolution", tags=["Evolution"])


class EvolutionCandidateCreateRequest(BaseModel):
    candidate_type: str = Field(..., min_length=1, max_length=40)
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="")
    proposed_change: Dict[str, Any] = Field(default_factory=dict)
    eval_result: Dict[str, Any] = Field(default_factory=dict)


class EvolutionGenerateRequest(BaseModel):
    max_memories: int = Field(default=8, ge=1, le=30)


class EvolutionExperimentCreateRequest(BaseModel):
    count: int = Field(default=3, ge=1, le=5)


class EvolutionCandidateResponse(BaseModel):
    id: str
    candidate_type: str
    title: str
    description: str
    proposed_change: Dict[str, Any]
    eval_result: Dict[str, Any]
    status: str
    source_run_id: str | None = None
    created_at: str
    reviewed_at: str | None = None


class EvolutionCandidateImpactResponse(BaseModel):
    candidate: EvolutionCandidateResponse
    source_run: Dict[str, Any] = Field(default_factory=dict)
    published_skill: Dict[str, Any] = Field(default_factory=dict)
    current_evaluation: Dict[str, Any] = Field(default_factory=dict)
    baseline_evaluation: Dict[str, Any] = Field(default_factory=dict)
    comparison: Dict[str, Any] = Field(default_factory=dict)
    experiment_summary: Dict[str, Any] = Field(default_factory=dict)
    experiment_runs: List[Dict[str, Any]] = Field(default_factory=list)
    lifecycle_status: str
    next_actions: List[str]


class EvolutionExperimentReviewFinding(BaseModel):
    category: str = Field(..., description="finding category")
    severity: str = Field(..., description="low/medium/high/critical")
    evidence: str = Field(..., description="evidence from experiment data")
    analysis: str = Field(..., description="analysis based only on evidence")


class EvolutionExperimentReview(BaseModel):
    overall_judgement: str = Field(..., description="overall experiment review")
    evidence_level: str = Field(..., description="insufficient/low/medium/high")
    recommended_decision: str = Field(..., description="continue_sampling/adopt_candidate/revise_candidate/rollback_candidate/no_decision")
    confidence: int = Field(..., ge=0, le=100)
    key_findings: List[EvolutionExperimentReviewFinding] = Field(default_factory=list)
    risks: List[str] = Field(default_factory=list)
    next_actions: List[str] = Field(default_factory=list)
    followup_proposal: Dict[str, Any] = Field(default_factory=dict)
    guardrail: str = Field(default="review_only_no_auto_publish")


class EvolutionExperimentReviewResponse(BaseModel):
    candidate: EvolutionCandidateResponse
    review: EvolutionExperimentReview
    context_summary: Dict[str, Any] = Field(default_factory=dict)
    saved: bool
    reason: str


class EvolutionReviewCandidateCreateResponse(BaseModel):
    candidate: EvolutionCandidateResponse
    created: bool
    reason: str


class EvolutionLineageNodeResponse(BaseModel):
    id: str
    node_type: str
    title: str
    status: str = ""
    ref_id: str = ""
    created_at: str | None = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class EvolutionLineageEdgeResponse(BaseModel):
    from_id: str
    to_id: str
    label: str


class EvolutionCandidateLineageResponse(BaseModel):
    candidate: EvolutionCandidateResponse
    nodes: List[EvolutionLineageNodeResponse]
    edges: List[EvolutionLineageEdgeResponse]
    summary: Dict[str, Any] = Field(default_factory=dict)


def _candidate_to_response(candidate: EvolutionCandidate) -> EvolutionCandidateResponse:
    return EvolutionCandidateResponse(
        id=str(candidate.id),
        candidate_type=candidate.candidate_type,
        title=candidate.title,
        description=candidate.description or "",
        proposed_change=candidate.proposed_change or {},
        eval_result=candidate.eval_result or {},
        status=candidate.status,
        source_run_id=str(candidate.source_run_id) if candidate.source_run_id else None,
        created_at=candidate.created_at.isoformat(),
        reviewed_at=candidate.reviewed_at.isoformat() if candidate.reviewed_at else None,
    )


def _model_to_dict(model: Any) -> Dict[str, Any]:
    if model is None:
        return {}
    if hasattr(model, "model_dump"):
        return model.model_dump()
    if hasattr(model, "dict"):
        return model.dict()
    return dict(model)


def _safe_uuid(value: Any) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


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


def _node_id(node_type: str, ref_id: Any) -> str:
    return f"{node_type}:{ref_id}"


def _add_lineage_node(
    nodes: Dict[str, EvolutionLineageNodeResponse],
    node_type: str,
    ref_id: Any,
    title: str,
    status_text: str = "",
    created_at: str | None = None,
    metadata: Dict[str, Any] | None = None,
) -> str:
    node_id = _node_id(node_type, ref_id)
    if node_id not in nodes:
        nodes[node_id] = EvolutionLineageNodeResponse(
            id=node_id,
            node_type=node_type,
            title=_truncate_text(title, 160),
            status=status_text or "",
            ref_id=str(ref_id),
            created_at=created_at,
            metadata=_redact_sensitive(metadata or {}),
        )
    return node_id


def _add_lineage_edge(
    edges: List[EvolutionLineageEdgeResponse],
    from_id: str,
    to_id: str,
    label: str,
) -> None:
    if not from_id or not to_id:
        return
    if any(edge.from_id == from_id and edge.to_id == to_id and edge.label == label for edge in edges):
        return
    edges.append(EvolutionLineageEdgeResponse(from_id=from_id, to_id=to_id, label=label))


def _compare_evaluations(current: Dict[str, Any], baseline: Dict[str, Any]) -> Dict[str, Any]:
    if not current or not baseline:
        return {
            "direction": "not_enough_data",
            "weighted_score_delta": 0,
            "relative_score_delta": 0,
            "reason": "缺少当前版本或基线版本评估",
        }

    current_score = float(current.get("weighted_performance_score") or 0)
    baseline_score = float(baseline.get("weighted_performance_score") or 0)
    absolute_delta = current_score - baseline_score
    if baseline_score > 0:
        relative_delta = absolute_delta / baseline_score
    elif current_score > 0:
        relative_delta = 1.0
    else:
        relative_delta = 0.0

    if current.get("confidence_level") == "low" or baseline.get("confidence_level") == "low":
        direction = "not_enough_data"
        reason = "当前版本或基线版本置信度不足"
    elif absolute_delta >= 0.01 or relative_delta >= 0.2:
        direction = "improved"
        reason = "当前版本综合表现优于基线版本"
    elif absolute_delta <= -0.01 or relative_delta <= -0.2:
        direction = "regressed"
        reason = "当前版本综合表现弱于基线版本"
    else:
        direction = "neutral"
        reason = "当前版本相对基线变化不明显"

    return {
        "direction": direction,
        "weighted_score_delta": absolute_delta,
        "relative_score_delta": relative_delta,
        "current_weighted_performance_score": current_score,
        "baseline_weighted_performance_score": baseline_score,
        "reason": reason,
    }


def _impact_next_actions(
    candidate: EvolutionCandidate,
    current_evaluation: Dict[str, Any],
    comparison: Dict[str, Any],
) -> List[str]:
    if candidate.status == "candidate":
        return ["先人工审核该候选；通过后才允许发布为 Skill Version。"]
    if candidate.status == "approved":
        return ["如确认风险可控，发布为 Skill Version；发布后用新 Run 显式启用 published Skill 采样。"]
    if candidate.status == "rejected":
        return ["候选已拒绝；如判断有价值，需要重新从 Run 评估或记忆生成新候选。"]
    if candidate.status != "published":
        return ["等待候选进入 approved 或 published 状态后再追踪效果。"]

    if not current_evaluation:
        return ["该候选已发布，但未找到 Skill Version；请检查发布记录。"]
    if int(current_evaluation.get("run_count") or 0) == 0:
        return ["该 Skill Version 尚未被后续 Run 使用；运行 Agent 时启用 published Skill，并绑定内容上下文。"]
    if int(current_evaluation.get("metric_snapshot_count") or 0) == 0:
        return ["已有 Run 使用该 Skill Version，但缺少运营指标；写入内容曝光、互动和转化快照。"]

    direction = comparison.get("direction")
    if direction == "improved":
        return ["当前版本表现优于基线；继续扩大样本，并考虑将有效规则沉淀到下一版 Skill。"]
    if direction == "regressed":
        return ["当前版本表现弱于基线；优先复盘或回滚到旧版本，再生成修正候选。"]
    if direction == "neutral":
        return ["当前版本变化不明显；继续采样，或让 AI 评估器分析更细的业务/工具/视觉原因。"]
    return ["样本或置信度不足；继续积累 Run 和指标快照后再判断影响。"]


def _run_to_experiment_response(run: AgentRun) -> Dict[str, Any]:
    metadata = run.metadata_json or {}
    return {
        "id": str(run.id),
        "title": run.title,
        "input_text": run.input_text,
        "status": run.status,
        "experiment_variant": metadata.get("experiment_variant", ""),
        "campaign_id": metadata.get("campaign_id"),
        "content_piece_id": metadata.get("content_piece_id"),
        "source_run_id": metadata.get("source_run_id"),
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def _experiment_tool_config(candidate: EvolutionCandidate, input_text: str) -> tuple[str, Dict[str, Any]]:
    proposed_change = candidate.proposed_change or {}
    target = str(proposed_change.get("target", ""))
    if target.startswith("visual_template."):
        return "content.extract_visual_payload", {
            "article_content": input_text,
            "selected_topic": candidate.title[:80],
        }
    return "content.write_draft", {"topic": input_text}


def _ensure_experiment_tool_config(run: AgentRun, candidate: EvolutionCandidate) -> None:
    metadata = dict(run.metadata_json or {})
    if not metadata.get("tool_name"):
        tool_name, tool_payload = _experiment_tool_config(candidate, run.input_text)
        metadata["tool_name"] = tool_name
        metadata["tool_payload"] = tool_payload
    if not metadata.get("permission_mode"):
        metadata["permission_mode"] = "full_access"
    metadata["use_published_skills"] = True
    run.metadata_json = metadata


def _experiment_summary_next_action(summary: Dict[str, Any]) -> str:
    if summary["total_count"] == 0:
        return "先生成实验任务草稿。"
    if summary["draft_count"] > 0:
        return "启动草稿实验，收集第一批 Agent 输出样本。"
    if summary["approval_required_count"] > 0:
        return "处理等待审批的实验工具调用。"
    if summary["running_count"] > 0:
        return "等待运行中的实验完成后再做归因。"
    if summary["completed_count"] > summary["linked_content_count"]:
        return "为已完成实验绑定内容记录，再写入真实运营指标。"
    if summary["linked_content_count"] > summary["metric_snapshot_count"]:
        return "为已绑定内容写入曝光、互动和转化指标快照。"
    if summary["metric_snapshot_count"] < 3:
        return "继续扩大样本，至少形成 3 条带指标的实验记录。"
    return "样本已可进入候选影响追踪和人工复盘。"


async def _build_experiment_summary(
    db: AsyncSession,
    user: User,
    runs: List[AgentRun],
) -> Dict[str, Any]:
    statuses = [run.status for run in runs]
    run_ids = [run.id for run in runs]
    status_counts = {status: statuses.count(status) for status in set(statuses)}

    contents: List[ContentPiece] = []
    if run_ids:
        content_result = await db.execute(
            select(ContentPiece).where(
                ContentPiece.user_id == user.id,
                ContentPiece.agent_run_id.in_(run_ids),
            )
        )
        contents = list(content_result.scalars().all())

    latest_metrics: Dict[UUID, MetricSnapshot] = {}
    content_ids = [content.id for content in contents]
    if content_ids:
        metric_result = await db.execute(
            select(MetricSnapshot)
            .where(
                MetricSnapshot.user_id == user.id,
                MetricSnapshot.content_piece_id.in_(content_ids),
            )
            .order_by(MetricSnapshot.captured_at.desc())
        )
        for metric in metric_result.scalars().all():
            latest_metrics.setdefault(metric.content_piece_id, metric)

    metrics = list(latest_metrics.values())
    total_impressions = sum(metric.impressions or 0 for metric in metrics)
    total_views = sum(metric.views or 0 for metric in metrics)
    total_conversions = sum(metric.conversions or 0 for metric in metrics)
    total_exposure_basis = sum(metric.impressions or metric.views or 0 for metric in metrics)
    if total_exposure_basis:
        average_engagement_rate = sum(
            float(metric.engagement_rate or 0) * (metric.impressions or metric.views or 0)
            for metric in metrics
        ) / total_exposure_basis
    elif metrics:
        average_engagement_rate = sum(float(metric.engagement_rate or 0) for metric in metrics) / len(metrics)
    else:
        average_engagement_rate = 0.0
    average_conversion_rate = total_conversions / total_exposure_basis if total_exposure_basis else 0.0

    summary = {
        "total_count": len(runs),
        "draft_count": status_counts.get("experiment_draft", 0),
        "running_count": status_counts.get("running", 0),
        "approval_required_count": status_counts.get("approval_required", 0),
        "completed_count": status_counts.get("completed", 0),
        "failed_count": status_counts.get("failed", 0) + status_counts.get("rejected", 0),
        "linked_content_count": len(contents),
        "metric_snapshot_count": len(metrics),
        "total_impressions": total_impressions,
        "total_views": total_views,
        "total_conversions": total_conversions,
        "total_exposure_basis": total_exposure_basis,
        "average_engagement_rate": average_engagement_rate,
        "average_conversion_rate": average_conversion_rate,
        "weighted_performance_score": average_engagement_rate + (average_conversion_rate * CONVERSION_SCORE_WEIGHT),
    }
    summary["next_action"] = _experiment_summary_next_action(summary)
    return summary


def _content_to_review_context(content: ContentPiece) -> Dict[str, Any]:
    return {
        "id": str(content.id),
        "title": content.title,
        "topic": content.topic or "",
        "platform": content.platform or "",
        "content_type": content.content_type,
        "status": content.status,
        "body": _truncate_text(content.body, 1000),
        "created_at": content.created_at.isoformat(),
        "published_at": content.published_at.isoformat() if content.published_at else None,
        "metadata": _redact_sensitive(content.metadata_json or {}),
    }


def _metric_to_review_context(metric: MetricSnapshot) -> Dict[str, Any]:
    return {
        "id": str(metric.id),
        "content_piece_id": str(metric.content_piece_id),
        "platform": metric.platform,
        "impressions": metric.impressions,
        "views": metric.views,
        "likes": metric.likes,
        "saves": metric.saves,
        "comments": metric.comments,
        "shares": metric.shares,
        "clicks": metric.clicks,
        "conversions": metric.conversions,
        "engagement_rate": float(metric.engagement_rate or 0),
        "conversion_rate": float(metric.conversion_rate or 0),
        "captured_at": metric.captured_at.isoformat(),
    }


async def _build_experiment_review_context(
    db: AsyncSession,
    user: User,
    candidate: EvolutionCandidate,
    runs: List[AgentRun],
    summary: Dict[str, Any],
) -> Dict[str, Any]:
    run_ids = [run.id for run in runs]
    contents_by_run: Dict[UUID, List[ContentPiece]] = {}
    latest_metrics: Dict[UUID, MetricSnapshot] = {}

    if run_ids:
        content_result = await db.execute(
            select(ContentPiece)
            .where(ContentPiece.user_id == user.id, ContentPiece.agent_run_id.in_(run_ids))
            .order_by(ContentPiece.created_at.desc())
        )
        contents = list(content_result.scalars().all())
        for content in contents:
            if content.agent_run_id:
                contents_by_run.setdefault(content.agent_run_id, []).append(content)

        content_ids = [content.id for content in contents]
        if content_ids:
            metric_result = await db.execute(
                select(MetricSnapshot)
                .where(MetricSnapshot.user_id == user.id, MetricSnapshot.content_piece_id.in_(content_ids))
                .order_by(MetricSnapshot.captured_at.desc())
            )
            for metric in metric_result.scalars().all():
                latest_metrics.setdefault(metric.content_piece_id, metric)

    events_by_run: Dict[UUID, List[AgentEvent]] = {}
    if run_ids:
        event_result = await db.execute(
            select(AgentEvent)
            .where(AgentEvent.run_id.in_(run_ids))
            .order_by(AgentEvent.run_id.asc(), AgentEvent.sequence.asc())
        )
        for event in event_result.scalars().all():
            events_by_run.setdefault(event.run_id, []).append(event)

    samples = []
    for run in runs[:12]:
        run_contents = contents_by_run.get(run.id, [])
        content_payloads = []
        for content in run_contents[:3]:
            metric = latest_metrics.get(content.id)
            content_payloads.append(
                {
                    "content": _content_to_review_context(content),
                    "latest_metrics": _metric_to_review_context(metric) if metric else {},
                }
            )
        samples.append(
            {
                "run_id": str(run.id),
                "title": run.title,
                "status": run.status,
                "variant": (run.metadata_json or {}).get("experiment_variant", ""),
                "tool_name": (run.metadata_json or {}).get("tool_name", ""),
                "permission_mode": (run.metadata_json or {}).get("permission_mode", "full_access"),
                "input_text": _truncate_text(run.input_text, 800),
                "final_output": _truncate_text(run.final_output, 1200),
                "error_message": _truncate_text(run.error_message, 600),
                "created_at": run.created_at.isoformat(),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                "contents": content_payloads,
                "recent_events": [
                    {
                        "type": event.event_type,
                        "message": _truncate_text(event.message, 240),
                        "sequence": event.sequence,
                    }
                    for event in events_by_run.get(run.id, [])[-8:]
                ],
            }
        )

    return _redact_sensitive(
        {
            "candidate": {
                "id": str(candidate.id),
                "title": candidate.title,
                "candidate_type": candidate.candidate_type,
                "description": _truncate_text(candidate.description, 1000),
                "status": candidate.status,
                "proposed_change": candidate.proposed_change or {},
            },
            "experiment_summary": summary,
            "samples": samples,
            "guardrails": [
                "review_only_no_auto_publish",
                "do_not_change_candidate_status",
                "do_not_publish_or_rollback_skill",
                "do_not_invent_metrics",
            ],
        }
    )


async def _load_latest_metrics_for_contents(
    db: AsyncSession,
    user: User,
    content_ids: List[UUID],
) -> Dict[UUID, MetricSnapshot]:
    latest_metrics: Dict[UUID, MetricSnapshot] = {}
    if not content_ids:
        return latest_metrics
    metric_result = await db.execute(
        select(MetricSnapshot)
        .where(MetricSnapshot.user_id == user.id, MetricSnapshot.content_piece_id.in_(content_ids))
        .order_by(MetricSnapshot.captured_at.desc())
    )
    for metric in metric_result.scalars().all():
        latest_metrics.setdefault(metric.content_piece_id, metric)
    return latest_metrics


async def _build_candidate_lineage(
    db: AsyncSession,
    user: User,
    candidate: EvolutionCandidate,
) -> EvolutionCandidateLineageResponse:
    nodes: Dict[str, EvolutionLineageNodeResponse] = {}
    edges: List[EvolutionLineageEdgeResponse] = []
    proposed_change = candidate.proposed_change or {}
    eval_result = candidate.eval_result or {}

    candidate_node = _add_lineage_node(
        nodes,
        "candidate",
        candidate.id,
        candidate.title,
        candidate.status,
        candidate.created_at.isoformat(),
        {
            "candidate_type": candidate.candidate_type,
            "target": proposed_change.get("target", ""),
            "guardrail": proposed_change.get("guardrail", ""),
        },
    )

    parent_candidate_id = _safe_uuid(proposed_change.get("source_candidate_id"))
    if parent_candidate_id:
        parent_result = await db.execute(
            select(EvolutionCandidate).where(EvolutionCandidate.id == parent_candidate_id, EvolutionCandidate.user_id == user.id)
        )
        parent = parent_result.scalar_one_or_none()
        if parent is not None:
            parent_node = _add_lineage_node(
                nodes,
                "candidate",
                parent.id,
                parent.title,
                parent.status,
                parent.created_at.isoformat(),
                {"candidate_type": parent.candidate_type},
            )
            _add_lineage_edge(edges, parent_node, candidate_node, "复盘衍生")

    if candidate.source_run_id:
        run_result = await db.execute(
            select(AgentRun).where(AgentRun.id == candidate.source_run_id, AgentRun.user_id == user.id)
        )
        source_run = run_result.scalar_one_or_none()
        if source_run is not None:
            run_node = _add_lineage_node(
                nodes,
                "agent_run",
                source_run.id,
                source_run.title,
                source_run.status,
                source_run.created_at.isoformat(),
                {
                    "permission_mode": (source_run.metadata_json or {}).get("permission_mode", ""),
                    "input_text": _truncate_text(source_run.input_text, 240),
                },
            )
            if eval_result.get("evaluator") == "llm_structured_output" or proposed_change.get("ai_evaluation"):
                eval_node = _add_lineage_node(
                    nodes,
                    "ai_evaluation",
                    f"{candidate.id}:run_eval",
                    "AI Run 评估",
                    str(eval_result.get("evolution_priority", "")),
                    candidate.created_at.isoformat(),
                    {
                        "business_alignment_score": eval_result.get("business_alignment_score"),
                        "tool_use_score": eval_result.get("tool_use_score"),
                        "memory_skill_score": eval_result.get("memory_skill_score"),
                    },
                )
                _add_lineage_edge(edges, run_node, eval_node, "生成报告")
                _add_lineage_edge(edges, eval_node, candidate_node, "提出候选")
            else:
                _add_lineage_edge(edges, run_node, candidate_node, "来源 Run")

    memory_ids = [_safe_uuid(item) for item in proposed_change.get("source_memory_ids", [])]
    memory_ids = [memory_id for memory_id in memory_ids if memory_id is not None]
    if memory_ids:
        memory_result = await db.execute(
            select(AgentMemory).where(AgentMemory.user_id == user.id, AgentMemory.id.in_(memory_ids)).limit(8)
        )
        for memory in memory_result.scalars().all():
            memory_node = _add_lineage_node(
                nodes,
                "memory",
                memory.id,
                _truncate_text(memory.content, 80),
                memory.review_status,
                memory.created_at.isoformat(),
                {
                    "memory_type": memory.memory_type,
                    "scope": memory.scope,
                    "confidence": memory.confidence,
                },
            )
            _add_lineage_edge(edges, memory_node, candidate_node, "记忆证据")

    published_skill_id = _safe_uuid(proposed_change.get("published_skill_id"))
    published_version_id = _safe_uuid(proposed_change.get("published_version_id"))
    skill_version_node = ""
    if published_skill_id and published_version_id:
        skill_result = await db.execute(select(AgentSkill).where(AgentSkill.id == published_skill_id))
        skill = skill_result.scalar_one_or_none()
        version_result = await db.execute(
            select(AgentSkillVersion).where(
                AgentSkillVersion.id == published_version_id,
                AgentSkillVersion.skill_id == published_skill_id,
            )
        )
        version = version_result.scalar_one_or_none()
        if skill is not None and version is not None:
            skill_node = _add_lineage_node(
                nodes,
                "skill",
                skill.id,
                skill.name,
                "enabled" if skill.is_enabled else "disabled",
                skill.created_at.isoformat(),
                {"skill_key": skill.key},
            )
            skill_version_node = _add_lineage_node(
                nodes,
                "skill_version",
                version.id,
                f"{skill.key} v{version.version}",
                version.status,
                version.created_at.isoformat(),
                {
                    "skill_id": str(skill.id),
                    "published_at": version.published_at.isoformat() if version.published_at else None,
                },
            )
            _add_lineage_edge(edges, skill_node, skill_version_node, "版本")
            _add_lineage_edge(edges, candidate_node, skill_version_node, "发布为")

    experiment_runs = await _load_candidate_experiment_runs(db, user, candidate.id)
    run_ids = [run.id for run in experiment_runs]
    contents_by_run: Dict[UUID, List[ContentPiece]] = {}
    if run_ids:
        content_result = await db.execute(
            select(ContentPiece)
            .where(ContentPiece.user_id == user.id, ContentPiece.agent_run_id.in_(run_ids))
            .order_by(ContentPiece.created_at.desc())
        )
        for content in content_result.scalars().all():
            if content.agent_run_id:
                contents_by_run.setdefault(content.agent_run_id, []).append(content)
    content_ids = [content.id for contents in contents_by_run.values() for content in contents]
    latest_metrics = await _load_latest_metrics_for_contents(db, user, content_ids)

    for run in experiment_runs:
        run_node = _add_lineage_node(
            nodes,
            "experiment_run",
            run.id,
            run.title,
            run.status,
            run.created_at.isoformat(),
            {
                "variant": (run.metadata_json or {}).get("experiment_variant", ""),
                "tool_name": (run.metadata_json or {}).get("tool_name", ""),
            },
        )
        _add_lineage_edge(edges, skill_version_node or candidate_node, run_node, "实验验证")
        for content in contents_by_run.get(run.id, [])[:3]:
            content_node = _add_lineage_node(
                nodes,
                "content_piece",
                content.id,
                content.title,
                content.status,
                content.created_at.isoformat(),
                {
                    "platform": content.platform,
                    "content_type": content.content_type,
                },
            )
            _add_lineage_edge(edges, run_node, content_node, "产出内容")
            metric = latest_metrics.get(content.id)
            if metric is not None:
                metric_node = _add_lineage_node(
                    nodes,
                    "metric_snapshot",
                    metric.id,
                    f"指标快照 {metric.captured_at.date().isoformat()}",
                    "captured",
                    metric.captured_at.isoformat(),
                    {
                        "content_piece_id": str(content.id),
                        "impressions": metric.impressions,
                        "views": metric.views,
                        "engagement_rate": float(metric.engagement_rate or 0),
                        "conversion_rate": float(metric.conversion_rate or 0),
                        "conversions": metric.conversions,
                    },
                )
                _add_lineage_edge(edges, content_node, metric_node, "指标反馈")

    review = eval_result.get("experiment_review") or {}
    review_context = eval_result.get("experiment_review_context") or {}
    review_node = ""
    if isinstance(review, dict) and review:
        review_node = _add_lineage_node(
            nodes,
            "experiment_review",
            f"{candidate.id}:experiment_review",
            "AI 实验复盘",
            str(review.get("recommended_decision", "")),
            review_context.get("reviewed_at"),
            {
                "evidence_level": review.get("evidence_level", ""),
                "confidence": review.get("confidence", 0),
                "source_fingerprint": review_context.get("source_fingerprint", ""),
            },
        )
        _add_lineage_edge(edges, candidate_node, review_node, "复盘")
        for run in experiment_runs:
            _add_lineage_edge(edges, _node_id("experiment_run", run.id), review_node, "实验样本")

    child_result = await db.execute(
        select(EvolutionCandidate)
        .where(EvolutionCandidate.user_id == user.id)
        .order_by(EvolutionCandidate.created_at.desc())
    )
    child_count = 0
    for child in child_result.scalars().all():
        child_change = child.proposed_change or {}
        if str(child_change.get("source_candidate_id", "")) != str(candidate.id):
            continue
        child_count += 1
        child_node = _add_lineage_node(
            nodes,
            "candidate",
            child.id,
            child.title,
            child.status,
            child.created_at.isoformat(),
            {
                "candidate_type": child.candidate_type,
                "target": child_change.get("target", ""),
            },
        )
        _add_lineage_edge(edges, review_node or candidate_node, child_node, "后续候选")

    summary = {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "experiment_run_count": len(experiment_runs),
        "content_piece_count": len(content_ids),
        "metric_snapshot_count": len(latest_metrics),
        "child_candidate_count": child_count,
        "has_review": bool(review_node),
    }
    return EvolutionCandidateLineageResponse(
        candidate=_candidate_to_response(candidate),
        nodes=list(nodes.values()),
        edges=edges,
        summary=summary,
    )


def _experiment_review_fingerprint(candidate_id: UUID, context: Dict[str, Any]) -> str:
    raw = json.dumps(
        {
            "kind": "experiment_review",
            "candidate_id": str(candidate_id),
            "summary": context.get("experiment_summary", {}),
            "samples": [
                {
                    "run_id": sample.get("run_id"),
                    "status": sample.get("status"),
                    "variant": sample.get("variant"),
                    "contents": [
                        {
                            "content_id": item.get("content", {}).get("id"),
                            "latest_metrics": item.get("latest_metrics", {}),
                        }
                        for item in sample.get("contents", [])
                    ],
                }
                for sample in context.get("samples", [])
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _review_followup_candidate_type(target: str, decision: str) -> str:
    if str(target or "").startswith("visual_template."):
        return "visual_template_improvement"
    if decision == "rollback_candidate":
        return "workflow_strategy"
    if str(target or "").startswith("agent_runtime."):
        return "workflow_strategy"
    return "skill_improvement"


def _review_followup_fingerprint(
    candidate: EvolutionCandidate,
    review_context: Dict[str, Any],
    review: Dict[str, Any],
    proposal: Dict[str, Any],
) -> str:
    raw = json.dumps(
        {
            "kind": "experiment_review_followup",
            "source_candidate_id": str(candidate.id),
            "review_fingerprint": review_context.get("source_fingerprint", ""),
            "decision": review.get("recommended_decision", ""),
            "proposal": {
                "target": proposal.get("target", ""),
                "action": proposal.get("action", ""),
                "expected_impact": proposal.get("expected_impact", ""),
            },
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _review_followup_payload(candidate: EvolutionCandidate) -> tuple[str, str, str, Dict[str, Any], Dict[str, Any]]:
    eval_result = candidate.eval_result or {}
    review = eval_result.get("experiment_review") or {}
    review_context = eval_result.get("experiment_review_context") or {}
    proposal = review.get("followup_proposal") or {}
    if not isinstance(review, dict) or not review:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先完成 AI 实验复盘")
    if not isinstance(proposal, dict):
        proposal = {}

    decision = str(review.get("recommended_decision") or "no_decision")
    target = str(proposal.get("target") or (candidate.proposed_change or {}).get("target") or "agent_runtime.planner_strategy")
    action = str(proposal.get("action") or "").strip()
    if not action:
        next_actions = review.get("next_actions") or []
        action = str(next_actions[0]) if next_actions else ""
    if not action:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="AI 复盘没有可转化的 followup action")

    try:
        confidence = int(proposal.get("confidence") or review.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0
    confidence = max(0, min(confidence, 100))
    candidate_type = str(proposal.get("candidate_type") or _review_followup_candidate_type(target, decision))
    allowed_types = {"prompt_improvement", "visual_template_improvement", "workflow_strategy", "skill_improvement"}
    if candidate_type not in allowed_types:
        candidate_type = "workflow_strategy"

    title = str(proposal.get("title") or f"实验复盘后续候选：{candidate.title}")[:200]
    description = str(
        proposal.get("description")
        or review.get("overall_judgement")
        or "基于已保存的 AI 实验复盘生成的后续改进候选。"
    )
    fingerprint = f"experiment_review_followup:{_review_followup_fingerprint(candidate, review_context, review, proposal)}"

    proposed_change = {
        "target": target,
        "action": action,
        "expected_impact": str(proposal.get("expected_impact") or "基于实验复盘修正后续 Skill 或工作流策略。"),
        "confidence": confidence,
        "source_candidate_id": str(candidate.id),
        "source_review_fingerprint": review_context.get("source_fingerprint", ""),
        "source_fingerprint": fingerprint,
        "guardrail": "candidate_only_no_auto_publish",
        "review_recommended_decision": decision,
        "review_evidence_level": review.get("evidence_level", ""),
        "review_followup_proposal": proposal,
    }
    eval_payload = {
        "status": "experiment_review_pending_human_review",
        "evaluator": "llm_experiment_review",
        "requires_human_review": True,
        "source_candidate_id": str(candidate.id),
        "source_review_fingerprint": review_context.get("source_fingerprint", ""),
        "recommended_decision": decision,
        "evidence_level": review.get("evidence_level", ""),
        "confidence": confidence,
        "guardrail": "candidate_only_no_auto_publish",
    }
    return candidate_type, title, description, proposed_change, eval_payload


async def _run_ai_experiment_reviewer(context: Dict[str, Any]) -> EvolutionExperimentReview:
    messages = [
        SystemMessage(
            content=(
                "你是企业级自进化 Agent 的实验复盘器。"
                "你只能基于用户提供的实验样本、内容记录和指标快照做判断，不能编造不存在的数据。"
                "如果样本量不足或指标不足，必须把 evidence_level 标为 insufficient 或 low。"
                "recommended_decision 只能是 continue_sampling、adopt_candidate、revise_candidate、rollback_candidate、no_decision 之一。"
                "你的结论只是一份人工复盘建议，不允许自动判胜负、不允许自动发布 Skill、不允许自动回滚、不允许自动改代码。"
                "followup_proposal 只能放建议字段，例如 target/action/expected_impact/confidence，不能声称已经执行。"
            )
        ),
        HumanMessage(
            content=(
                "请基于以下实验上下文输出结构化复盘。重点关注：样本是否足够、不同 variant 的业务效果、"
                "指标是否支持候选继续推进、需要继续采样还是修正 Skill。\n\n"
                f"{json.dumps(context, ensure_ascii=False, indent=2)}"
            )
        ),
    ]
    structured_llm = llm_service.llm_extract.with_structured_output(EvolutionExperimentReview, include_raw=True)
    result = await structured_llm.ainvoke(messages)
    parsed = result.get("parsed") if isinstance(result, dict) else result
    if not isinstance(parsed, EvolutionExperimentReview):
        raise ValueError("AI 实验复盘返回结构无效")
    if parsed.recommended_decision not in {
        "continue_sampling",
        "adopt_candidate",
        "revise_candidate",
        "rollback_candidate",
        "no_decision",
    }:
        parsed.recommended_decision = "no_decision"
    parsed.guardrail = "review_only_no_auto_publish"
    return parsed


async def _load_candidate_experiment_runs(
    db: AsyncSession,
    user: User,
    candidate_id: UUID,
    limit: int = 20,
) -> List[AgentRun]:
    result = await db.execute(
        select(AgentRun)
        .where(AgentRun.user_id == user.id)
        .order_by(AgentRun.created_at.desc())
        .limit(200)
    )
    runs = [
        run
        for run in result.scalars().all()
        if str((run.metadata_json or {}).get("experiment_candidate_id", "")) == str(candidate_id)
    ]
    return runs[:limit]


async def _source_run_context(
    db: AsyncSession,
    user: User,
    candidate: EvolutionCandidate,
) -> tuple[Dict[str, Any], AgentRunOperationalLink | None]:
    if not candidate.source_run_id:
        return {}, None
    run_result = await db.execute(
        select(AgentRun).where(AgentRun.id == candidate.source_run_id, AgentRun.user_id == user.id)
    )
    run = run_result.scalar_one_or_none()
    if run is None:
        return {}, None
    link_result = await db.execute(
        select(AgentRunOperationalLink)
        .where(
            AgentRunOperationalLink.run_id == run.id,
            AgentRunOperationalLink.user_id == user.id,
        )
        .order_by(
            AgentRunOperationalLink.content_piece_id.is_(None),
            AgentRunOperationalLink.created_at.desc(),
        )
        .limit(1)
    )
    link = link_result.scalars().first()
    return {
        "id": str(run.id),
        "title": run.title,
        "status": run.status,
        "input_text": run.input_text,
        "campaign_id": str(link.campaign_id) if link and link.campaign_id else None,
        "content_piece_id": str(link.content_piece_id) if link and link.content_piece_id else None,
        "created_at": run.created_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }, link


def _experiment_input_text(candidate: EvolutionCandidate, variant_index: int) -> str:
    proposed_change = candidate.proposed_change or {}
    target = str(proposed_change.get("target", "agent_runtime.planner_strategy"))
    action = str(proposed_change.get("action", ""))
    variants = [
        "保持原业务目标，使用已发布 Skill 生成一版标准内容方案，并记录关键决策依据。",
        "保持同一业务上下文，强化目标人群和痛点表达，生成一版对照内容方案。",
        "保持同一业务上下文，强化转化路径或互动钩子，生成一版对照内容方案。",
        "保持同一业务上下文，强化视觉 brief 和首屏承诺，生成一版对照内容方案。",
        "保持同一业务上下文，生成一版更保守的低风险内容方案，用作安全基线。",
    ]
    variant = variants[(variant_index - 1) % len(variants)]
    return "\n".join(
        [
            f"实验任务：验证进化候选《{candidate.title}》发布后的 Skill 效果。",
            f"实验变体：variant_{variant_index}",
            f"改进目标：{target}",
            f"候选动作：{action}",
            f"执行要求：{variant}",
            "请显式使用已发布 Skill，并在输出中保留可复盘的业务假设、工具选择理由和后续指标采集建议。",
        ]
    )


def _target_to_skill(target: str) -> tuple[str, str, str]:
    if target.startswith("visual_template."):
        return ("visual_template", "视觉模板 Agent Skill", "视觉要点、模板约束和生图策略。")
    if target.startswith("agent_runtime."):
        return ("agent_runtime", "Agent Runtime 策略 Skill", "Agent 计划、工具选择、记忆读取和执行策略。")
    return ("content_ops", "内容运营 Agent Skill", "内容选题、写作、视觉 brief、配图生成与复盘。")


async def _get_or_create_skill_for_target(
    db: AsyncSession,
    user: User,
    target: str,
) -> AgentSkill:
    key, name, description = _target_to_skill(target)
    result = await db.execute(select(AgentSkill).where(AgentSkill.key == key))
    skill = result.scalar_one_or_none()
    if skill is not None:
        return skill

    skill = AgentSkill(
        key=key,
        name=name,
        description=description,
        status="active",
        is_enabled=True,
        created_by=user.id,
    )
    db.add(skill)
    await db.flush()
    return skill


async def _latest_skill_version(db: AsyncSession, skill_id: UUID) -> AgentSkillVersion | None:
    result = await db.execute(
        select(AgentSkillVersion)
        .where(AgentSkillVersion.skill_id == skill_id)
        .order_by(AgentSkillVersion.version.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def _build_published_prompt_rules(candidate: EvolutionCandidate) -> str:
    proposed_change = candidate.proposed_change or {}
    return "\n".join(
        [
            f"# {candidate.title}",
            "",
            candidate.description or "",
            "",
            "## 发布动作",
            str(proposed_change.get("action", "")),
            "",
            "## 发布门禁",
            "- 来源：Evolution Candidate",
            f"- 候选 ID：{candidate.id}",
            "- 不自动改代码；不自动部署；仅作为 Skill Version 版本记录。",
        ]
    )


async def _get_owned_candidate(db: AsyncSession, user: User, candidate_id: UUID) -> EvolutionCandidate:
    result = await db.execute(
        select(EvolutionCandidate).where(
            EvolutionCandidate.id == candidate_id,
            EvolutionCandidate.user_id == user.id,
        )
    )
    candidate = result.scalar_one_or_none()
    if candidate is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Evolution Candidate")
    return candidate


def _fingerprint(candidate_type: str, memories: List[AgentMemory]) -> str:
    raw = "|".join([candidate_type, *[str(memory.id) for memory in memories]])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _memory_summary(memories: List[AgentMemory]) -> List[Dict[str, Any]]:
    return [
        {
            "id": str(memory.id),
            "type": memory.memory_type,
            "scope": memory.scope,
            "confidence": memory.confidence,
            "content": memory.content[:240],
        }
        for memory in memories
    ]


def _build_candidate_payload(
    candidate_type: str,
    title: str,
    description: str,
    memories: List[AgentMemory],
    target: str,
    action: str,
) -> Dict[str, Any]:
    return {
        "candidate_type": candidate_type,
        "title": title,
        "description": description,
        "proposed_change": {
            "target": target,
            "action": action,
            "source_memory_ids": [str(memory.id) for memory in memories],
            "source_fingerprint": _fingerprint(candidate_type, memories),
            "guardrail": "candidate_only_no_auto_publish",
        },
        "eval_result": {
            "status": "pending_eval",
            "evidence_count": len(memories),
            "source_memories": _memory_summary(memories),
            "requires_human_review": True,
        },
    }


def _build_memory_evolution_payloads(memories: List[AgentMemory]) -> List[Dict[str, Any]]:
    if not memories:
        return []

    prompt_memories = memories[: min(5, len(memories))]
    visual_memories = [
        memory
        for memory in memories
        if any(keyword in memory.content for keyword in ["视觉", "配图", "首屏", "场景", "模板", "业务"])
    ][:5] or prompt_memories
    workflow_memories = [
        memory
        for memory in memories
        if any(keyword in memory.content for keyword in ["互动率", "转化", "表现", "Campaign", "复盘", "反馈"])
    ][:6] or prompt_memories

    return [
        _build_candidate_payload(
            candidate_type="prompt_improvement",
            title="将已批准运营记忆注入内容生成 Prompt",
            description="基于已审核的运营反馈，建议强化选题、标题钩子和正文生成时对业务场景、目标人群与历史表现的引用。",
            memories=prompt_memories,
            target="content_ops.prompt_rules",
            action="在内容生成 Prompt 中加入已批准记忆摘要、业务场景约束、历史高互动表达方式和低互动避坑点。",
        ),
        _build_candidate_payload(
            candidate_type="visual_template_improvement",
            title="强化视觉模板的业务场景约束",
            description="基于已审核记忆，建议让视觉要点和模板更明确地绑定业务对象、用户痛点、使用场景和首屏信息。",
            memories=visual_memories,
            target="visual_template.prompt_rules",
            action="要求视觉模板输入必须包含目标人群、业务动作、真实场景道具、首屏承诺和禁止泛化素材清单。",
        ),
        _build_candidate_payload(
            candidate_type="workflow_strategy",
            title="按历史反馈调整内容运营工作流策略",
            description="基于已审核记忆，建议在 Agent 计划阶段优先读取 Campaign 与内容级反馈，并把表现差异用于工具选择和生成参数。",
            memories=workflow_memories,
            target="agent_runtime.planner_strategy",
            action="在 planner 阶段优先汇总 user/campaign/content_piece 记忆，针对高互动内容复制表达策略，针对低互动内容触发复盘约束。",
        ),
    ]


async def _load_approved_memories(db: AsyncSession, user: User, limit: int) -> List[AgentMemory]:
    result = await db.execute(
        select(AgentMemory)
        .where(AgentMemory.user_id == user.id, AgentMemory.review_status == "approved")
        .order_by(AgentMemory.confidence.desc(), AgentMemory.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def _existing_source_fingerprints(db: AsyncSession, user: User) -> set[str]:
    result = await db.execute(select(EvolutionCandidate).where(EvolutionCandidate.user_id == user.id))
    fingerprints = set()
    for candidate in result.scalars().all():
        fingerprint = (candidate.proposed_change or {}).get("source_fingerprint")
        if fingerprint:
            fingerprints.add(str(fingerprint))
    return fingerprints


@router.get("/candidates", response_model=List[EvolutionCandidateResponse])
async def list_evolution_candidates(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[EvolutionCandidateResponse]:
    result = await db.execute(
        select(EvolutionCandidate)
        .where(EvolutionCandidate.user_id == current_user.id)
        .order_by(EvolutionCandidate.created_at.desc())
    )
    return [_candidate_to_response(candidate) for candidate in result.scalars().all()]


@router.post("/candidates", response_model=EvolutionCandidateResponse)
async def create_evolution_candidate(
    request: EvolutionCandidateCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionCandidateResponse:
    candidate = EvolutionCandidate(
        user_id=current_user.id,
        candidate_type=request.candidate_type,
        title=request.title,
        description=request.description,
        proposed_change=request.proposed_change,
        eval_result=request.eval_result,
        status="candidate",
    )
    db.add(candidate)
    await db.flush()
    return _candidate_to_response(candidate)


@router.post("/candidates/generate-from-memories", response_model=List[EvolutionCandidateResponse])
async def generate_evolution_candidates_from_memories(
    request: EvolutionGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[EvolutionCandidateResponse]:
    memories = await _load_approved_memories(db, current_user, request.max_memories)
    payloads = _build_memory_evolution_payloads(memories)
    if not payloads:
        return []

    existing_fingerprints = await _existing_source_fingerprints(db, current_user)
    created: List[EvolutionCandidate] = []
    for payload in payloads:
        fingerprint = payload["proposed_change"]["source_fingerprint"]
        if fingerprint in existing_fingerprints:
            continue
        candidate = EvolutionCandidate(
            user_id=current_user.id,
            candidate_type=payload["candidate_type"],
            title=payload["title"],
            description=payload["description"],
            proposed_change=payload["proposed_change"],
            eval_result=payload["eval_result"],
            status="candidate",
        )
        db.add(candidate)
        created.append(candidate)

    await db.flush()
    return [_candidate_to_response(candidate) for candidate in created]


@router.get("/candidates/{candidate_id}/impact", response_model=EvolutionCandidateImpactResponse)
async def get_evolution_candidate_impact(
    candidate_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionCandidateImpactResponse:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    proposed_change = candidate.proposed_change or {}

    source_run = {}
    if candidate.source_run_id:
        run_result = await db.execute(
            select(AgentRun).where(AgentRun.id == candidate.source_run_id, AgentRun.user_id == current_user.id)
        )
        run = run_result.scalar_one_or_none()
        if run is not None:
            source_run = {
                "id": str(run.id),
                "title": run.title,
                "status": run.status,
                "created_at": run.created_at.isoformat(),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            }

    published_skill = {}
    current_evaluation: Dict[str, Any] = {}
    baseline_evaluation: Dict[str, Any] = {}
    comparison: Dict[str, Any] = {
        "direction": "not_published",
        "weighted_score_delta": 0,
        "relative_score_delta": 0,
        "reason": "候选尚未发布为 Skill Version",
    }

    published_skill_id = proposed_change.get("published_skill_id")
    published_version_id = proposed_change.get("published_version_id")
    if published_skill_id and published_version_id:
        skill_result = await db.execute(select(AgentSkill).where(AgentSkill.id == UUID(str(published_skill_id))))
        skill = skill_result.scalar_one_or_none()
        version_result = await db.execute(
            select(AgentSkillVersion).where(
                AgentSkillVersion.id == UUID(str(published_version_id)),
                AgentSkillVersion.skill_id == UUID(str(published_skill_id)),
            )
        )
        version = version_result.scalar_one_or_none()
        if skill is not None and version is not None:
            published_skill = {
                "skill_id": str(skill.id),
                "skill_key": skill.key,
                "skill_name": skill.name,
                "version_id": str(version.id),
                "version": version.version,
                "version_status": version.status,
                "published_at": version.published_at.isoformat() if version.published_at else None,
                "runtime_auto_apply": bool(proposed_change.get("runtime_auto_apply", False)),
            }
            current_evaluation = _model_to_dict(await _evaluate_skill_version(db, current_user, skill.id, version))

            baseline_result = await db.execute(
                select(AgentSkillVersion)
                .where(
                    AgentSkillVersion.skill_id == skill.id,
                    AgentSkillVersion.version < version.version,
                )
                .order_by(AgentSkillVersion.version.desc())
                .limit(1)
            )
            baseline_version = baseline_result.scalar_one_or_none()
            if baseline_version is not None:
                baseline_evaluation = _model_to_dict(
                    await _evaluate_skill_version(db, current_user, skill.id, baseline_version)
                )
            comparison = _compare_evaluations(current_evaluation, baseline_evaluation)

    if candidate.status == "published":
        lifecycle_status = "published_tracking"
    elif candidate.status == "approved":
        lifecycle_status = "ready_to_publish"
    elif candidate.status == "candidate":
        lifecycle_status = "waiting_review"
    else:
        lifecycle_status = candidate.status

    experiment_runs = await _load_candidate_experiment_runs(db, current_user, candidate.id)
    return EvolutionCandidateImpactResponse(
        candidate=_candidate_to_response(candidate),
        source_run=source_run,
        published_skill=published_skill,
        current_evaluation=current_evaluation,
        baseline_evaluation=baseline_evaluation,
        comparison=comparison,
        experiment_summary=await _build_experiment_summary(db, current_user, experiment_runs),
        experiment_runs=[_run_to_experiment_response(run) for run in experiment_runs],
        lifecycle_status=lifecycle_status,
        next_actions=_impact_next_actions(candidate, current_evaluation, comparison),
    )


@router.get("/candidates/{candidate_id}/lineage", response_model=EvolutionCandidateLineageResponse)
async def get_evolution_candidate_lineage(
    candidate_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionCandidateLineageResponse:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    return await _build_candidate_lineage(db, current_user, candidate)


@router.post("/candidates/{candidate_id}/experiments", response_model=List[Dict[str, Any]])
async def create_evolution_candidate_experiments(
    candidate_id: UUID,
    request: EvolutionExperimentCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[Dict[str, Any]]:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    proposed_change = candidate.proposed_change or {}
    if candidate.status != "published":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="候选发布为 Skill Version 后才能生成实验任务")

    published_skill_id = proposed_change.get("published_skill_id")
    published_version_id = proposed_change.get("published_version_id")
    if not published_skill_id or not published_version_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="候选缺少已发布 Skill Version 信息")

    existing_runs = await _load_candidate_experiment_runs(db, current_user, candidate.id)
    if len(existing_runs) >= request.count:
        return [_run_to_experiment_response(run) for run in existing_runs[: request.count]]

    source_context, source_link = await _source_run_context(db, current_user, candidate)
    campaign_id = source_link.campaign_id if source_link and source_link.campaign_id else None
    content_piece_id = source_link.content_piece_id if source_link and source_link.content_piece_id else None
    created_runs: List[AgentRun] = []

    for index in range(len(existing_runs) + 1, request.count + 1):
        input_text = _experiment_input_text(candidate, index)
        tool_name, tool_payload = _experiment_tool_config(candidate, input_text)
        metadata = {
            "permission_mode": "full_access",
            "use_published_skills": True,
            "tool_name": tool_name,
            "tool_payload": tool_payload,
            "experiment_candidate_id": str(candidate.id),
            "experiment_skill_id": str(published_skill_id),
            "experiment_skill_version_id": str(published_version_id),
            "experiment_skill_key": proposed_change.get("published_skill_key", ""),
            "experiment_variant": f"variant_{index}",
            "experiment_group": "candidate_skill_validation",
            "source_run_id": str(candidate.source_run_id) if candidate.source_run_id else None,
            "campaign_id": str(campaign_id) if campaign_id else None,
            "content_piece_id": str(content_piece_id) if content_piece_id else None,
            "source_content_piece_id": str(content_piece_id) if content_piece_id else None,
            "candidate_target": proposed_change.get("target", ""),
            "candidate_action": proposed_change.get("action", ""),
            "source_context": source_context,
        }
        run = AgentRun(
            user_id=current_user.id,
            title=f"Experiment {index}: {candidate.title[:120]}",
            input_text=input_text,
            status="experiment_draft",
            plan=[
                "确认实验业务上下文",
                "启用已发布 Skill Version",
                "运行 Agent 生成实验输出",
                "绑定内容记录并写入指标快照",
                "回到候选影响追踪做对比",
            ],
            metadata_json=metadata,
        )
        db.add(run)
        await db.flush()
        db.add(
            AgentEvent(
                run_id=run.id,
                event_type="experiment_draft_created",
                message="已从进化候选生成实验任务草稿",
                payload={
                    "candidate_id": str(candidate.id),
                    "candidate_title": candidate.title,
                    "skill_id": str(published_skill_id),
                    "skill_version_id": str(published_version_id),
                    "variant": f"variant_{index}",
                },
                sequence=1,
            )
        )
        if campaign_id:
            db.add(
                AgentRunOperationalLink(
                    user_id=current_user.id,
                    run_id=run.id,
                    campaign_id=campaign_id,
                    content_piece_id=None,
                )
            )
        created_runs.append(run)

    await db.flush()
    return [_run_to_experiment_response(run) for run in [*existing_runs, *created_runs]]


@router.post("/candidates/{candidate_id}/experiments/{run_id}/start", response_model=Dict[str, Any])
async def start_evolution_candidate_experiment(
    candidate_id: UUID,
    run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Dict[str, Any]:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    if candidate.status != "published":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="候选发布为 Skill Version 后才能启动实验任务")

    result = await db.execute(
        select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == current_user.id)
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到实验任务")

    metadata = run.metadata_json or {}
    if str(metadata.get("experiment_candidate_id", "")) != str(candidate.id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该实验任务不属于当前进化候选")
    if run.status != "experiment_draft":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="只有实验草稿可以启动")

    _ensure_experiment_tool_config(run, candidate)
    run.metadata_json = {
        **(run.metadata_json or {}),
        "experiment_started_at": datetime.utcnow().isoformat(),
    }
    await db.execute(
        update(AgentRunOperationalLink)
        .where(
            AgentRunOperationalLink.run_id == run.id,
            AgentRunOperationalLink.user_id == current_user.id,
        )
        .values(content_piece_id=None)
    )
    runtime = AgentRuntime(db=db, user=current_user)
    updated_run = await runtime.run_existing(run)
    return _run_to_experiment_response(updated_run)


@router.post("/candidates/{candidate_id}/experiments/review", response_model=EvolutionExperimentReviewResponse)
async def review_evolution_candidate_experiments(
    candidate_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionExperimentReviewResponse:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    if candidate.status != "published":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="候选发布为 Skill Version 后才能复盘实验结果")

    experiment_runs = await _load_candidate_experiment_runs(db, current_user, candidate.id)
    summary = await _build_experiment_summary(db, current_user, experiment_runs)
    if summary["total_count"] == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先生成并启动实验任务")
    if summary["metric_snapshot_count"] == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="实验复盘需要至少 1 条绑定到实验 Run 的内容指标快照")

    context = await _build_experiment_review_context(db, current_user, candidate, experiment_runs, summary)
    context_fingerprint = _experiment_review_fingerprint(candidate.id, context)
    try:
        review = await _run_ai_experiment_reviewer(context)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"AI 实验复盘失败: {exc}")

    candidate.eval_result = {
        **(candidate.eval_result or {}),
        "experiment_review": _model_to_dict(review),
        "experiment_review_context": {
            "source_fingerprint": context_fingerprint,
            "summary": summary,
            "sample_count": len(context.get("samples", [])),
            "reviewed_at": datetime.utcnow().isoformat(),
            "guardrail": "review_only_no_auto_publish",
        },
    }
    await db.flush()

    return EvolutionExperimentReviewResponse(
        candidate=_candidate_to_response(candidate),
        review=review,
        context_summary=candidate.eval_result["experiment_review_context"],
        saved=True,
        reason="AI 实验复盘已保存为候选评估建议，未改变候选状态，未发布或回滚 Skill。",
    )


@router.post("/candidates/{candidate_id}/experiments/review/create-candidate", response_model=EvolutionReviewCandidateCreateResponse)
async def create_candidate_from_experiment_review(
    candidate_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionReviewCandidateCreateResponse:
    source_candidate = await _get_owned_candidate(db, current_user, candidate_id)
    candidate_type, title, description, proposed_change, eval_payload = _review_followup_payload(source_candidate)
    source_fingerprint = str(proposed_change.get("source_fingerprint", ""))

    result = await db.execute(
        select(EvolutionCandidate).where(EvolutionCandidate.user_id == current_user.id)
    )
    for existing in result.scalars().all():
        if str((existing.proposed_change or {}).get("source_fingerprint", "")) == source_fingerprint:
            return EvolutionReviewCandidateCreateResponse(
                candidate=_candidate_to_response(existing),
                created=False,
                reason="该实验复盘建议已经转成候选，未重复创建。",
            )

    candidate = EvolutionCandidate(
        user_id=current_user.id,
        candidate_type=candidate_type,
        title=title,
        description=description,
        proposed_change=proposed_change,
        eval_result=eval_payload,
        status="candidate",
        source_run_id=source_candidate.source_run_id,
    )
    db.add(candidate)
    await db.flush()
    return EvolutionReviewCandidateCreateResponse(
        candidate=_candidate_to_response(candidate),
        created=True,
        reason="已从 AI 实验复盘建议创建人工候选，仍需人工审核和发布。",
    )


@router.post("/candidates/{candidate_id}/approve", response_model=EvolutionCandidateResponse)
async def approve_evolution_candidate(
    candidate_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionCandidateResponse:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    candidate.status = "approved"
    candidate.reviewed_at = datetime.utcnow()
    await db.flush()
    return _candidate_to_response(candidate)


@router.post("/candidates/{candidate_id}/reject", response_model=EvolutionCandidateResponse)
async def reject_evolution_candidate(
    candidate_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionCandidateResponse:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    candidate.status = "rejected"
    candidate.reviewed_at = datetime.utcnow()
    await db.flush()
    return _candidate_to_response(candidate)


@router.post("/candidates/{candidate_id}/publish", response_model=EvolutionCandidateResponse)
async def publish_evolution_candidate(
    candidate_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> EvolutionCandidateResponse:
    candidate = await _get_owned_candidate(db, current_user, candidate_id)
    if candidate.status == "published":
        return _candidate_to_response(candidate)
    if candidate.status != "approved":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="进化候选必须先通过审核才能发布")

    proposed_change = candidate.proposed_change or {}
    target = str(proposed_change.get("target", "content_ops.prompt_rules"))
    skill = await _get_or_create_skill_for_target(db, current_user, target)
    latest_version = await _latest_skill_version(db, skill.id)
    next_version = (latest_version.version if latest_version else 0) + 1
    tool_policy = dict(latest_version.tool_policy or {}) if latest_version else {}

    await db.execute(
        update(AgentSkillVersion)
        .where(AgentSkillVersion.skill_id == skill.id, AgentSkillVersion.status == "published")
        .values(status="deprecated")
    )

    version = AgentSkillVersion(
        skill_id=skill.id,
        version=next_version,
        prompt_rules=_build_published_prompt_rules(candidate),
        tool_policy=tool_policy,
        eval_result={
            **(candidate.eval_result or {}),
            "status": "published_without_runtime_auto_apply",
            "source_candidate_id": str(candidate.id),
            "target": target,
        },
        status="published",
        created_by=current_user.id,
        published_at=datetime.utcnow(),
    )
    db.add(version)
    await db.flush()

    candidate.status = "published"
    candidate.reviewed_at = datetime.utcnow()
    candidate.proposed_change = {
        **proposed_change,
        "published_skill_id": str(skill.id),
        "published_skill_key": skill.key,
        "published_version_id": str(version.id),
        "published_version": version.version,
        "runtime_auto_apply": False,
    }
    skill.status = "active"
    skill.updated_at = datetime.utcnow()
    await db.flush()
    return _candidate_to_response(candidate)
