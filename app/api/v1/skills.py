"""Agent Skill management API."""
import hashlib
from datetime import datetime
from typing import Any, Dict, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.dependencies.auth import get_current_user
from app.models.agent import AgentEvent, AgentRun, AgentSkill, AgentSkillVersion, EvolutionCandidate
from app.models.operations import AgentRunOperationalLink, ContentPiece, MetricSnapshot
from app.models.user import User

router = APIRouter(prefix="/skills", tags=["Skills"])


DEFAULT_CONTENT_OPS_PROMPT = """content_ops 是内容运营 Skill，负责选题、文章草稿、视觉 brief、配图生成与复盘建议。
第一版仅允许调用安全内容工具，不允许 Shell、Git、部署或数据库写入。"""
CONVERSION_SCORE_WEIGHT = 3.0


class SkillCreateRequest(BaseModel):
    key: str = Field(..., min_length=3, max_length=120)
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="")
    prompt_rules: str = Field(default="")
    tool_policy: Dict[str, Any] = Field(default_factory=dict)


class SkillResponse(BaseModel):
    id: str
    key: str
    name: str
    description: str
    status: str
    is_enabled: bool
    created_at: str
    updated_at: str


class SkillVersionResponse(BaseModel):
    id: str
    skill_id: str
    version: int
    prompt_rules: str
    tool_policy: Dict[str, Any]
    eval_result: Dict[str, Any]
    status: str
    created_at: str
    published_at: str | None = None


class SkillVersionEvaluationRunResponse(BaseModel):
    run_id: str
    title: str
    status: str
    created_at: str
    used_at: str


class SkillVersionEvaluationResponse(BaseModel):
    skill_id: str
    version_id: str
    version: int
    status: str
    run_count: int
    linked_content_count: int
    metric_snapshot_count: int
    total_impressions: int
    total_views: int
    total_conversions: int
    total_exposure_basis: int
    average_engagement_rate: float
    average_conversion_rate: float
    weighted_performance_score: float
    confidence_score: int
    confidence_level: str
    confidence_reasons: List[str]
    recent_runs: List[SkillVersionEvaluationRunResponse]


class SkillVersionEvolutionCandidateResponse(BaseModel):
    created: bool
    reason: str
    candidate_id: str | None = None


def _skill_to_response(skill: AgentSkill) -> SkillResponse:
    return SkillResponse(
        id=str(skill.id),
        key=skill.key,
        name=skill.name,
        description=skill.description or "",
        status=skill.status,
        is_enabled=skill.is_enabled,
        created_at=skill.created_at.isoformat(),
        updated_at=skill.updated_at.isoformat(),
    )


def _version_to_response(version: AgentSkillVersion) -> SkillVersionResponse:
    return SkillVersionResponse(
        id=str(version.id),
        skill_id=str(version.skill_id),
        version=version.version,
        prompt_rules=version.prompt_rules or "",
        tool_policy=version.tool_policy or {},
        eval_result=version.eval_result or {},
        status=version.status,
        created_at=version.created_at.isoformat(),
        published_at=version.published_at.isoformat() if version.published_at else None,
    )


async def _get_skill(db: AsyncSession, skill_id: UUID) -> AgentSkill:
    result = await db.execute(select(AgentSkill).where(AgentSkill.id == skill_id))
    skill = result.scalar_one_or_none()
    if skill is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Skill")
    return skill


async def _get_skill_version(db: AsyncSession, skill_id: UUID, version_id: UUID) -> AgentSkillVersion:
    result = await db.execute(
        select(AgentSkillVersion).where(
            AgentSkillVersion.id == version_id,
            AgentSkillVersion.skill_id == skill_id,
        )
    )
    version = result.scalar_one_or_none()
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Skill Version")
    return version


async def _ensure_default_content_ops_skill(db: AsyncSession) -> None:
    result = await db.execute(select(AgentSkill).where(AgentSkill.key == "content_ops"))
    existing = result.scalar_one_or_none()
    if existing:
        return

    skill = AgentSkill(
        key="content_ops",
        name="内容运营 Agent Skill",
        description="面向小红书/课程/业务内容的选题、写作、视觉与配图工作流。",
        status="active",
        is_enabled=True,
    )
    db.add(skill)
    await db.flush()
    db.add(
        AgentSkillVersion(
            skill_id=skill.id,
            version=1,
            prompt_rules=DEFAULT_CONTENT_OPS_PROMPT,
            tool_policy={
                "allowed_tools": [
                    "content.plan_topics",
                    "content.write_draft",
                    "content.extract_visual_payload",
                    "content.generate_image",
                    "content.search_history",
                    "content.asset_lookup",
                ],
                "risk_policy": "safe_content_tools_only",
            },
            eval_result={"status": "seeded", "notes": "Initial built-in content_ops skill"},
            status="published",
            published_at=datetime.utcnow(),
        )
    )


def _build_evaluation_confidence(
    run_count: int,
    metric_count: int,
    total_exposure_basis: int,
    total_conversions: int,
) -> tuple[int, str, List[str]]:
    score = 0
    reasons: List[str] = []

    if metric_count >= 5:
        score += 35
        reasons.append("指标快照数量充足")
    elif metric_count >= 2:
        score += 25
        reasons.append("指标快照数量达到最低评估门槛")
    else:
        reasons.append("指标快照少于 2 条")

    if total_exposure_basis >= 5000:
        score += 35
        reasons.append("曝光/浏览基数较高")
    elif total_exposure_basis >= 500:
        score += 25
        reasons.append("曝光/浏览基数达到最低评估门槛")
    else:
        reasons.append("曝光/浏览基数低于 500")

    if run_count >= 3:
        score += 20
        reasons.append("覆盖多个 Agent Run")
    elif run_count >= 1:
        score += 10
        reasons.append("已有 Agent Run 样本")
    else:
        reasons.append("暂无 Agent Run 样本")

    if total_conversions > 0:
        score += 10
        reasons.append("包含转化信号")
    else:
        reasons.append("暂无转化信号，主要依据互动表现")

    score = min(score, 100)
    if score >= 75:
        return score, "high", reasons
    if score >= 50:
        return score, "medium", reasons
    return score, "low", reasons


async def _evaluate_skill_version(
    db: AsyncSession,
    user: User,
    skill_id: UUID,
    version: AgentSkillVersion,
) -> SkillVersionEvaluationResponse:
    event_result = await db.execute(
        select(AgentEvent, AgentRun)
        .join(AgentRun, AgentRun.id == AgentEvent.run_id)
        .where(AgentRun.user_id == user.id, AgentEvent.event_type == "skills_loaded")
        .order_by(desc(AgentEvent.created_at))
    )
    matched_runs: Dict[UUID, tuple[AgentRun, AgentEvent]] = {}
    for event, run in event_result.all():
        used_versions = (event.payload or {}).get("skill_versions") or []
        if any(str(item.get("version_id")) == str(version.id) for item in used_versions if isinstance(item, dict)):
            matched_runs.setdefault(run.id, (run, event))

    run_ids = list(matched_runs.keys())
    content_ids = set()
    if run_ids:
        link_result = await db.execute(
            select(AgentRunOperationalLink).where(
                AgentRunOperationalLink.user_id == user.id,
                AgentRunOperationalLink.run_id.in_(run_ids),
            )
        )
        for link in link_result.scalars().all():
            if link.content_piece_id:
                content_ids.add(link.content_piece_id)

        content_result = await db.execute(
            select(ContentPiece).where(
                ContentPiece.user_id == user.id,
                ContentPiece.agent_run_id.in_(run_ids),
            )
        )
        for content in content_result.scalars().all():
            content_ids.add(content.id)

    latest_metrics: Dict[UUID, MetricSnapshot] = {}
    if content_ids:
        metric_result = await db.execute(
            select(MetricSnapshot)
            .where(
                MetricSnapshot.user_id == user.id,
                MetricSnapshot.content_piece_id.in_(list(content_ids)),
            )
            .order_by(desc(MetricSnapshot.captured_at))
        )
        for metric in metric_result.scalars().all():
            latest_metrics.setdefault(metric.content_piece_id, metric)

    metrics = list(latest_metrics.values())
    total_impressions = sum(metric.impressions or 0 for metric in metrics)
    total_views = sum(metric.views or 0 for metric in metrics)
    total_conversions = sum(metric.conversions or 0 for metric in metrics)
    total_denominator = sum((metric.impressions or metric.views or 0) for metric in metrics)
    if total_denominator:
        average_engagement_rate = sum(
            float(metric.engagement_rate or 0) * (metric.impressions or metric.views or 0)
            for metric in metrics
        ) / total_denominator
    elif metrics:
        average_engagement_rate = sum(float(metric.engagement_rate or 0) for metric in metrics) / len(metrics)
    else:
        average_engagement_rate = 0.0
    average_conversion_rate = total_conversions / total_denominator if total_denominator else 0.0
    weighted_performance_score = average_engagement_rate + (average_conversion_rate * CONVERSION_SCORE_WEIGHT)
    confidence_score, confidence_level, confidence_reasons = _build_evaluation_confidence(
        run_count=len(matched_runs),
        metric_count=len(metrics),
        total_exposure_basis=total_denominator,
        total_conversions=total_conversions,
    )

    recent_runs = [
        SkillVersionEvaluationRunResponse(
            run_id=str(run.id),
            title=run.title,
            status=run.status,
            created_at=run.created_at.isoformat(),
            used_at=event.created_at.isoformat(),
        )
        for run, event in list(matched_runs.values())[:10]
    ]

    return SkillVersionEvaluationResponse(
        skill_id=str(skill_id),
        version_id=str(version.id),
        version=version.version,
        status=version.status,
        run_count=len(matched_runs),
        linked_content_count=len(content_ids),
        metric_snapshot_count=len(metrics),
        total_impressions=total_impressions,
        total_views=total_views,
        total_conversions=total_conversions,
        total_exposure_basis=total_denominator,
        average_engagement_rate=average_engagement_rate,
        average_conversion_rate=average_conversion_rate,
        weighted_performance_score=weighted_performance_score,
        confidence_score=confidence_score,
        confidence_level=confidence_level,
        confidence_reasons=confidence_reasons,
        recent_runs=recent_runs,
    )


async def _find_baseline_version(
    db: AsyncSession,
    user: User,
    skill_id: UUID,
    version: AgentSkillVersion,
) -> tuple[AgentSkillVersion, SkillVersionEvaluationResponse] | None:
    result = await db.execute(
        select(AgentSkillVersion)
        .where(AgentSkillVersion.skill_id == skill_id, AgentSkillVersion.version < version.version)
        .order_by(AgentSkillVersion.version.desc())
    )
    for baseline_version in result.scalars().all():
        evaluation = await _evaluate_skill_version(db, user, skill_id, baseline_version)
        if evaluation.metric_snapshot_count > 0:
            return baseline_version, evaluation
    return None


def _skill_eval_fingerprint(
    skill_id: UUID,
    version: AgentSkillVersion,
    baseline_version: AgentSkillVersion,
    evaluation: SkillVersionEvaluationResponse,
    baseline_evaluation: SkillVersionEvaluationResponse,
) -> str:
    raw = "|".join(
        [
            "skill_eval",
            str(skill_id),
            str(version.id),
            str(baseline_version.id),
            str(evaluation.metric_snapshot_count),
            f"{evaluation.weighted_performance_score:.6f}",
            f"{baseline_evaluation.weighted_performance_score:.6f}",
            str(evaluation.confidence_score),
            str(baseline_evaluation.confidence_score),
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _skill_eval_delta(
    evaluation: SkillVersionEvaluationResponse,
    baseline_evaluation: SkillVersionEvaluationResponse,
) -> tuple[str, float, float]:
    current_score = float(evaluation.weighted_performance_score or 0)
    baseline_score = float(baseline_evaluation.weighted_performance_score or 0)
    absolute_delta = current_score - baseline_score
    if baseline_score > 0:
        relative_delta = absolute_delta / baseline_score
    elif current_score > 0:
        relative_delta = 1.0
    else:
        relative_delta = 0.0

    if absolute_delta >= 0.01 or relative_delta >= 0.2:
        return "improved", absolute_delta, relative_delta
    if absolute_delta <= -0.01 or relative_delta <= -0.2:
        return "regressed", absolute_delta, relative_delta
    return "neutral", absolute_delta, relative_delta


@router.get("", response_model=List[SkillResponse])
async def list_skills(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[SkillResponse]:
    await _ensure_default_content_ops_skill(db)
    result = await db.execute(select(AgentSkill).order_by(AgentSkill.created_at.desc()))
    return [_skill_to_response(skill) for skill in result.scalars().all()]


@router.post("", response_model=SkillResponse)
async def create_skill(
    request: SkillCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> SkillResponse:
    result = await db.execute(select(AgentSkill).where(AgentSkill.key == request.key))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Skill key 已存在")

    skill = AgentSkill(
        key=request.key,
        name=request.name,
        description=request.description,
        status="draft",
        is_enabled=True,
        created_by=current_user.id,
    )
    db.add(skill)
    await db.flush()

    db.add(
        AgentSkillVersion(
            skill_id=skill.id,
            version=1,
            prompt_rules=request.prompt_rules,
            tool_policy=request.tool_policy,
            status="draft",
            created_by=current_user.id,
        )
    )
    await db.flush()
    return _skill_to_response(skill)


@router.get("/{skill_id}/versions", response_model=List[SkillVersionResponse])
async def list_skill_versions(
    skill_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[SkillVersionResponse]:
    await _get_skill(db, skill_id)
    result = await db.execute(
        select(AgentSkillVersion)
        .where(AgentSkillVersion.skill_id == skill_id)
        .order_by(AgentSkillVersion.version.desc())
    )
    return [_version_to_response(version) for version in result.scalars().all()]


@router.get("/{skill_id}/versions/{version_id}/evaluation", response_model=SkillVersionEvaluationResponse)
async def get_skill_version_evaluation(
    skill_id: UUID,
    version_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> SkillVersionEvaluationResponse:
    await _get_skill(db, skill_id)
    version = await _get_skill_version(db, skill_id, version_id)
    return await _evaluate_skill_version(db, current_user, skill_id, version)


@router.post(
    "/{skill_id}/versions/{version_id}/generate-evolution-candidate",
    response_model=SkillVersionEvolutionCandidateResponse,
)
async def generate_skill_version_evolution_candidate(
    skill_id: UUID,
    version_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> SkillVersionEvolutionCandidateResponse:
    skill = await _get_skill(db, skill_id)
    version = await _get_skill_version(db, skill_id, version_id)
    evaluation = await _evaluate_skill_version(db, current_user, skill_id, version)
    if evaluation.confidence_level == "low":
        return SkillVersionEvolutionCandidateResponse(
            created=False,
            reason=f"当前版本评估置信度过低（{evaluation.confidence_score}）：{'；'.join(evaluation.confidence_reasons)}",
        )

    baseline = await _find_baseline_version(db, current_user, skill_id, version)
    if baseline is None:
        return SkillVersionEvolutionCandidateResponse(created=False, reason="没有可对比的旧版本指标")
    baseline_version, baseline_evaluation = baseline
    if baseline_evaluation.confidence_level == "low":
        return SkillVersionEvolutionCandidateResponse(
            created=False,
            reason=(
                f"基线版本 v{baseline_version.version} 评估置信度过低"
                f"（{baseline_evaluation.confidence_score}）：{'；'.join(baseline_evaluation.confidence_reasons)}"
            ),
        )

    direction, absolute_delta, relative_delta = _skill_eval_delta(evaluation, baseline_evaluation)
    if direction == "neutral":
        return SkillVersionEvolutionCandidateResponse(created=False, reason="当前版本综合表现分相对旧版本变化不明显")

    fingerprint = _skill_eval_fingerprint(skill_id, version, baseline_version, evaluation, baseline_evaluation)
    existing_result = await db.execute(select(EvolutionCandidate).where(EvolutionCandidate.user_id == current_user.id))
    for existing in existing_result.scalars().all():
        if str((existing.proposed_change or {}).get("source_fingerprint")) == fingerprint:
            return SkillVersionEvolutionCandidateResponse(
                created=False,
                reason="该评估结果已生成过进化候选",
                candidate_id=str(existing.id),
            )

    if direction == "improved":
        title = f"{skill.key} v{version.version} 表现优于 v{baseline_version.version}"
        description = "基于真实运营指标和样本置信度，该 Skill Version 的综合表现分相对旧版本明显提升，建议提炼其策略并扩展到后续版本。"
        action = (
            f"保留并提炼 {skill.key} v{version.version} 中有效的 Prompt/策略规则；"
            "在下一版中强化高表现表达方式，并继续观察转化和互动指标。"
        )
    else:
        title = f"{skill.key} v{version.version} 表现弱于 v{baseline_version.version}"
        description = "基于真实运营指标和样本置信度，该 Skill Version 的综合表现分相对旧版本明显下降，建议复盘或回滚。"
        action = (
            f"复盘 {skill.key} v{version.version} 的 Prompt/策略变化；"
            f"优先考虑回滚到 v{baseline_version.version} 或生成修正版本。"
        )

    candidate = EvolutionCandidate(
        user_id=current_user.id,
        candidate_type="skill_improvement",
        title=title,
        description=description,
        proposed_change={
            "target": f"{skill.key}.prompt_rules",
            "action": action,
            "source_fingerprint": fingerprint,
            "source": "skill_version_evaluation",
            "skill_id": str(skill.id),
            "skill_key": skill.key,
            "version_id": str(version.id),
            "version": version.version,
            "baseline_version_id": str(baseline_version.id),
            "baseline_version": baseline_version.version,
            "direction": direction,
            "guardrail": "candidate_only_no_auto_publish",
        },
        eval_result={
            "status": "evaluation_generated",
            "requires_human_review": True,
            "current": evaluation.model_dump(),
            "baseline": baseline_evaluation.model_dump(),
            "absolute_score_delta": absolute_delta,
            "relative_score_delta": relative_delta,
            "summary": {
                "current_average_engagement_rate": evaluation.average_engagement_rate,
                "current_average_conversion_rate": evaluation.average_conversion_rate,
                "current_weighted_performance_score": evaluation.weighted_performance_score,
                "current_confidence_score": evaluation.confidence_score,
                "current_confidence_level": evaluation.confidence_level,
                "baseline_average_engagement_rate": baseline_evaluation.average_engagement_rate,
                "baseline_average_conversion_rate": baseline_evaluation.average_conversion_rate,
                "baseline_weighted_performance_score": baseline_evaluation.weighted_performance_score,
                "baseline_confidence_score": baseline_evaluation.confidence_score,
                "baseline_confidence_level": baseline_evaluation.confidence_level,
                "current_metric_snapshot_count": evaluation.metric_snapshot_count,
                "baseline_metric_snapshot_count": baseline_evaluation.metric_snapshot_count,
            },
        },
        status="candidate",
    )
    db.add(candidate)
    await db.flush()
    return SkillVersionEvolutionCandidateResponse(
        created=True,
        reason="已基于 Skill 版本评估生成进化候选",
        candidate_id=str(candidate.id),
    )


@router.post("/{skill_id}/versions/{version_id}/publish", response_model=SkillVersionResponse)
async def publish_skill_version(
    skill_id: UUID,
    version_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> SkillVersionResponse:
    skill = await _get_skill(db, skill_id)
    version = await _get_skill_version(db, skill_id, version_id)

    await db.execute(
        update(AgentSkillVersion)
        .where(AgentSkillVersion.skill_id == skill_id, AgentSkillVersion.status == "published")
        .values(status="deprecated")
    )
    version.status = "published"
    version.published_at = datetime.utcnow()
    skill.status = "active"
    skill.updated_at = datetime.utcnow()
    await db.flush()
    return _version_to_response(version)
