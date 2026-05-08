"""Operations data API for content feedback and evaluation."""
import hashlib
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.dependencies.auth import get_current_user
from app.models.agent import AgentMemory
from app.models.operations import Campaign, ContentPiece, MetricSnapshot, PlatformAccount
from app.models.user import User

router = APIRouter(prefix="/operations", tags=["Operations"])


class CampaignCreateRequest(BaseModel):
    """Request body for creating a campaign."""

    name: str = Field(..., min_length=1, max_length=200)
    objective: str = Field(default="", max_length=120)
    description: str = Field(default="")
    metadata: Dict[str, Any] = Field(default_factory=dict)


class CampaignResponse(BaseModel):
    id: str
    name: str
    objective: str
    description: str
    status: str
    metadata: Dict[str, Any]
    created_at: str
    updated_at: str


class PlatformAccountCreateRequest(BaseModel):
    """Request body for creating a platform account."""

    platform: str = Field(..., min_length=1, max_length=60)
    account_name: str = Field(..., min_length=1, max_length=160)
    account_handle: str = Field(default="", max_length=160)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class PlatformAccountResponse(BaseModel):
    id: str
    platform: str
    account_name: str
    account_handle: str
    status: str
    metadata: Dict[str, Any]
    created_at: str
    updated_at: str


class ContentPieceCreateRequest(BaseModel):
    """Request body for recording a content item."""

    title: str = Field(..., min_length=1, max_length=240)
    topic: str = Field(default="", max_length=240)
    body: str = Field(default="")
    platform: str = Field(default="", max_length=60)
    content_type: str = Field(default="post", max_length=60)
    status: str = Field(default="draft", max_length=30)
    campaign_id: Optional[UUID] = None
    platform_account_id: Optional[UUID] = None
    agent_run_id: Optional[UUID] = None
    published_url: str = Field(default="")
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ContentPieceResponse(BaseModel):
    id: str
    campaign_id: Optional[str] = None
    platform_account_id: Optional[str] = None
    agent_run_id: Optional[str] = None
    title: str
    topic: str
    platform: str
    content_type: str
    status: str
    body: str
    published_url: str
    metadata: Dict[str, Any]
    created_at: str
    updated_at: str
    published_at: Optional[str] = None


class MetricSnapshotCreateRequest(BaseModel):
    """Request body for recording content performance metrics."""

    platform: str = Field(default="", max_length=60)
    impressions: int = Field(default=0, ge=0)
    views: int = Field(default=0, ge=0)
    likes: int = Field(default=0, ge=0)
    saves: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    shares: int = Field(default=0, ge=0)
    clicks: int = Field(default=0, ge=0)
    conversions: int = Field(default=0, ge=0)
    raw_metrics: Dict[str, Any] = Field(default_factory=dict)
    captured_at: Optional[datetime] = None


class MetricSnapshotResponse(BaseModel):
    id: str
    content_piece_id: str
    platform: str
    impressions: int
    views: int
    likes: int
    saves: int
    comments: int
    shares: int
    clicks: int
    conversions: int
    engagement_rate: float
    conversion_rate: float
    raw_metrics: Dict[str, Any]
    captured_at: str
    created_at: str


class ContentPerformanceResponse(BaseModel):
    content_piece: ContentPieceResponse
    latest_metrics: Optional[MetricSnapshotResponse] = None
    metric_count: int


def _campaign_to_response(campaign: Campaign) -> CampaignResponse:
    return CampaignResponse(
        id=str(campaign.id),
        name=campaign.name,
        objective=campaign.objective or "",
        description=campaign.description or "",
        status=campaign.status,
        metadata=campaign.metadata_json or {},
        created_at=campaign.created_at.isoformat(),
        updated_at=campaign.updated_at.isoformat(),
    )


def _platform_account_to_response(account: PlatformAccount) -> PlatformAccountResponse:
    return PlatformAccountResponse(
        id=str(account.id),
        platform=account.platform,
        account_name=account.account_name,
        account_handle=account.account_handle or "",
        status=account.status,
        metadata=account.metadata_json or {},
        created_at=account.created_at.isoformat(),
        updated_at=account.updated_at.isoformat(),
    )


def _content_piece_to_response(content: ContentPiece) -> ContentPieceResponse:
    return ContentPieceResponse(
        id=str(content.id),
        campaign_id=str(content.campaign_id) if content.campaign_id else None,
        platform_account_id=str(content.platform_account_id) if content.platform_account_id else None,
        agent_run_id=str(content.agent_run_id) if content.agent_run_id else None,
        title=content.title,
        topic=content.topic or "",
        platform=content.platform or "",
        content_type=content.content_type,
        status=content.status,
        body=content.body or "",
        published_url=content.published_url or "",
        metadata=content.metadata_json or {},
        created_at=content.created_at.isoformat(),
        updated_at=content.updated_at.isoformat(),
        published_at=content.published_at.isoformat() if content.published_at else None,
    )


def _metric_snapshot_to_response(metric: MetricSnapshot) -> MetricSnapshotResponse:
    return MetricSnapshotResponse(
        id=str(metric.id),
        content_piece_id=str(metric.content_piece_id),
        platform=metric.platform or "",
        impressions=metric.impressions or 0,
        views=metric.views or 0,
        likes=metric.likes or 0,
        saves=metric.saves or 0,
        comments=metric.comments or 0,
        shares=metric.shares or 0,
        clicks=metric.clicks or 0,
        conversions=metric.conversions or 0,
        engagement_rate=float(metric.engagement_rate or 0),
        conversion_rate=float(metric.conversion_rate or 0),
        raw_metrics=metric.raw_metrics or {},
        captured_at=metric.captured_at.isoformat(),
        created_at=metric.created_at.isoformat(),
    )


async def _ensure_owned_campaign(db: AsyncSession, user: User, campaign_id: Optional[UUID]) -> None:
    if campaign_id is None:
        return
    result = await db.execute(select(Campaign.id).where(Campaign.id == campaign_id, Campaign.user_id == user.id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Campaign")


async def _ensure_owned_platform_account(db: AsyncSession, user: User, account_id: Optional[UUID]) -> None:
    if account_id is None:
        return
    result = await db.execute(
        select(PlatformAccount.id).where(PlatformAccount.id == account_id, PlatformAccount.user_id == user.id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Platform Account")


async def _get_owned_content_piece(db: AsyncSession, user: User, content_piece_id: UUID) -> ContentPiece:
    result = await db.execute(
        select(ContentPiece).where(ContentPiece.id == content_piece_id, ContentPiece.user_id == user.id)
    )
    content = result.scalar_one_or_none()
    if content is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Content Piece")
    return content


def _calculate_rates(data: MetricSnapshotCreateRequest) -> tuple[Decimal, Decimal]:
    denominator = data.impressions or data.views or 0
    engagements = data.likes + data.saves + data.comments + data.shares + data.clicks
    engagement_rate = Decimal(engagements) / Decimal(denominator) if denominator else Decimal("0")
    conversion_rate = Decimal(data.conversions) / Decimal(denominator) if denominator else Decimal("0")
    return engagement_rate, conversion_rate


def _build_metric_memory_content(content: ContentPiece, metric: MetricSnapshot) -> str:
    signal = _metric_performance_signal(metric)
    engagement_rate = signal["engagement_rate"]
    conversion_rate = signal["conversion_rate"]

    return (
        f"内容《{content.title}》在 {metric.platform or content.platform or 'unknown'} 的最新反馈为{signal['label']}："
        f"曝光 {metric.impressions}，浏览 {metric.views}，点赞 {metric.likes}，收藏 {metric.saves}，"
        f"评论 {metric.comments}，分享 {metric.shares}，点击 {metric.clicks}，转化 {metric.conversions}，"
        f"互动率 {engagement_rate:.2%}，转化率 {conversion_rate:.2%}。"
        "该候选记忆可用于后续内容选题、文案策略和 DSPy 优化评估，但需人工审核后才进入长期记忆。"
    )


def _metric_performance_signal(metric: MetricSnapshot) -> Dict[str, Any]:
    """Build a reusable performance signal for Agent feedback loops."""
    engagement_rate = float(metric.engagement_rate or 0)
    conversion_rate = float(metric.conversion_rate or 0)
    denominator = metric.impressions or metric.views or 0
    score = engagement_rate + conversion_rate * 3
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
        "score": score,
        "engagement_rate": engagement_rate,
        "conversion_rate": conversion_rate,
        "sample_size": denominator,
        "recommendation": _performance_recommendation(level),
    }


def _performance_recommendation(level: str) -> str:
    if level == "strong":
        return "后续选题和视觉表达可优先复用该内容的受众痛点、标题钩子和承诺表达。"
    if level == "medium":
        return "可作为参考，但需要继续强化首屏承诺、具体场景和转化动作。"
    return "后续生成时应避免复用该表达方式，优先复盘主题是否具体、场景是否贴近业务。"


def _attach_metric_feedback_to_content(content: ContentPiece, metric: MetricSnapshot) -> None:
    metadata = dict(content.metadata_json or {})
    feedback_history = list(metadata.get("metric_feedback_history") or [])
    signal = _metric_performance_signal(metric)
    latest_feedback = {
        "metric_snapshot_id": str(metric.id),
        "captured_at": metric.captured_at.isoformat(),
        "platform": metric.platform or content.platform,
        "signal": signal,
        "metrics": {
            "impressions": metric.impressions or 0,
            "views": metric.views or 0,
            "likes": metric.likes or 0,
            "saves": metric.saves or 0,
            "comments": metric.comments or 0,
            "shares": metric.shares or 0,
            "clicks": metric.clicks or 0,
            "conversions": metric.conversions or 0,
        },
    }
    feedback_history.insert(0, latest_feedback)
    metadata["latest_metric_feedback"] = latest_feedback
    metadata["metric_feedback_history"] = feedback_history[:5]
    content.metadata_json = metadata
    content.updated_at = datetime.utcnow()


def _metric_memory_confidence(metric: MetricSnapshot) -> int:
    denominator = metric.impressions or metric.views or 0
    if denominator >= 1000:
        return 90
    if denominator >= 200:
        return 80
    if denominator >= 50:
        return 70
    return 60


def _campaign_memory_confidence(pairs: List[tuple[ContentPiece, MetricSnapshot]]) -> int:
    total_denominator = sum((metric.impressions or metric.views or 0) for _, metric in pairs)
    if total_denominator >= 5000:
        return 90
    if total_denominator >= 1000:
        return 80
    return 70


def _build_campaign_memory_content(
    campaign: Campaign,
    pairs: List[tuple[ContentPiece, MetricSnapshot]],
) -> str:
    scored = []
    for content, metric in pairs:
        denominator = metric.impressions or metric.views or 0
        engagement_rate = float(metric.engagement_rate or 0)
        scored.append((engagement_rate, denominator, content, metric))

    scored.sort(key=lambda item: item[0], reverse=True)
    best_rate, _, best_content, best_metric = scored[0]
    weak_rate, _, weak_content, weak_metric = scored[-1]
    total_impressions = sum(metric.impressions or 0 for _, _, _, metric in scored)
    total_views = sum(metric.views or 0 for _, _, _, metric in scored)
    total_conversions = sum(metric.conversions or 0 for _, _, _, metric in scored)
    total_denominator = sum(denominator for _, denominator, _, _ in scored)
    if total_denominator:
        avg_engagement_rate = sum(rate * denominator for rate, denominator, _, _ in scored) / total_denominator
    else:
        avg_engagement_rate = sum(rate for rate, _, _, _ in scored) / len(scored)

    return (
        f"Campaign《{campaign.name}》已有 {len(scored)} 条内容产生反馈："
        f"累计曝光 {total_impressions}，浏览 {total_views}，转化 {total_conversions}，"
        f"加权平均互动率 {avg_engagement_rate:.2%}。"
        f"当前表现最好的是《{best_content.title}》，平台为 {best_metric.platform or best_content.platform or 'unknown'}，"
        f"互动率 {best_rate:.2%}；表现较弱的是《{weak_content.title}》，"
        f"互动率 {weak_rate:.2%}。"
        "后续同一 Campaign 的选题、标题钩子、视觉表达和投放节奏应优先参考高互动内容的受众痛点与表达方式，"
        "并针对低互动内容复盘承诺是否具体、场景是否贴近业务、首屏信息是否清晰。"
        "该 Campaign 级候选记忆需人工审核后才进入长期记忆。"
    )


async def _load_latest_campaign_metric_pairs(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
) -> List[tuple[ContentPiece, MetricSnapshot]]:
    content_result = await db.execute(
        select(ContentPiece).where(ContentPiece.user_id == user.id, ContentPiece.campaign_id == campaign_id)
    )
    contents = list(content_result.scalars().all())
    if not contents:
        return []

    content_by_id = {content.id: content for content in contents}
    metric_result = await db.execute(
        select(MetricSnapshot)
        .where(
            MetricSnapshot.user_id == user.id,
            MetricSnapshot.content_piece_id.in_(list(content_by_id.keys())),
        )
        .order_by(desc(MetricSnapshot.captured_at))
    )

    pairs: List[tuple[ContentPiece, MetricSnapshot]] = []
    seen_content_ids = set()
    for metric in metric_result.scalars().all():
        if metric.content_piece_id in seen_content_ids:
            continue
        seen_content_ids.add(metric.content_piece_id)
        pairs.append((content_by_id[metric.content_piece_id], metric))
    return pairs


async def _create_campaign_memory_candidate(
    db: AsyncSession,
    user: User,
    content: ContentPiece,
) -> None:
    if content.campaign_id is None:
        return

    campaign_result = await db.execute(
        select(Campaign).where(Campaign.id == content.campaign_id, Campaign.user_id == user.id)
    )
    campaign = campaign_result.scalar_one_or_none()
    if campaign is None:
        return

    pairs = await _load_latest_campaign_metric_pairs(db, user, campaign.id)
    if len(pairs) < 2:
        return

    fingerprint_source = "|".join(sorted(str(metric.id) for _, metric in pairs))
    fingerprint = hashlib.sha1(fingerprint_source.encode("utf-8")).hexdigest()[:16]
    source_ref = f"campaign_rollup:{campaign.id}:{fingerprint}"
    existing = await db.execute(
        select(AgentMemory.id).where(
            AgentMemory.user_id == user.id,
            AgentMemory.source_ref == source_ref,
        )
    )
    if existing.scalar_one_or_none() is not None:
        return

    memory = AgentMemory(
        user_id=user.id,
        memory_type="workflow_lesson",
        scope=f"campaign:{campaign.id}",
        content=_build_campaign_memory_content(campaign, pairs),
        source_ref=source_ref,
        confidence=_campaign_memory_confidence(pairs),
        review_status="candidate",
    )
    db.add(memory)
    await db.flush()


async def _create_metric_memory_candidate(
    db: AsyncSession,
    user: User,
    content: ContentPiece,
    metric: MetricSnapshot,
) -> None:
    source_ref = f"metric_snapshot:{metric.id}"
    existing = await db.execute(
        select(AgentMemory.id).where(
            AgentMemory.user_id == user.id,
            AgentMemory.source_ref == source_ref,
        )
    )
    if existing.scalar_one_or_none() is not None:
        return

    memory = AgentMemory(
        user_id=user.id,
        memory_type="workflow_lesson",
        scope=f"content_piece:{content.id}",
        content=_build_metric_memory_content(content, metric),
        source_ref=source_ref,
        confidence=_metric_memory_confidence(metric),
        review_status="candidate",
    )
    db.add(memory)
    await db.flush()


@router.post("/campaigns", response_model=CampaignResponse)
async def create_campaign(
    request: CampaignCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> CampaignResponse:
    campaign = Campaign(
        user_id=current_user.id,
        name=request.name,
        objective=request.objective,
        description=request.description,
        metadata_json=request.metadata,
    )
    db.add(campaign)
    await db.flush()
    return _campaign_to_response(campaign)


@router.get("/campaigns", response_model=List[CampaignResponse])
async def list_campaigns(
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[CampaignResponse]:
    result = await db.execute(
        select(Campaign).where(Campaign.user_id == current_user.id).order_by(desc(Campaign.created_at)).limit(limit)
    )
    return [_campaign_to_response(campaign) for campaign in result.scalars().all()]


@router.post("/platform-accounts", response_model=PlatformAccountResponse)
async def create_platform_account(
    request: PlatformAccountCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> PlatformAccountResponse:
    account = PlatformAccount(
        user_id=current_user.id,
        platform=request.platform,
        account_name=request.account_name,
        account_handle=request.account_handle,
        metadata_json=request.metadata,
    )
    db.add(account)
    await db.flush()
    return _platform_account_to_response(account)


@router.get("/platform-accounts", response_model=List[PlatformAccountResponse])
async def list_platform_accounts(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[PlatformAccountResponse]:
    result = await db.execute(
        select(PlatformAccount)
        .where(PlatformAccount.user_id == current_user.id)
        .order_by(desc(PlatformAccount.created_at))
    )
    return [_platform_account_to_response(account) for account in result.scalars().all()]


@router.post("/content-pieces", response_model=ContentPieceResponse)
async def create_content_piece(
    request: ContentPieceCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> ContentPieceResponse:
    await _ensure_owned_campaign(db, current_user, request.campaign_id)
    await _ensure_owned_platform_account(db, current_user, request.platform_account_id)
    content = ContentPiece(
        user_id=current_user.id,
        campaign_id=request.campaign_id,
        platform_account_id=request.platform_account_id,
        agent_run_id=request.agent_run_id,
        title=request.title,
        topic=request.topic,
        body=request.body,
        platform=request.platform,
        content_type=request.content_type,
        status=request.status,
        published_url=request.published_url,
        metadata_json=request.metadata,
    )
    db.add(content)
    await db.flush()
    return _content_piece_to_response(content)


@router.get("/content-pieces", response_model=List[ContentPieceResponse])
async def list_content_pieces(
    campaign_id: Optional[UUID] = None,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[ContentPieceResponse]:
    query = select(ContentPiece).where(ContentPiece.user_id == current_user.id)
    if campaign_id is not None:
        query = query.where(ContentPiece.campaign_id == campaign_id)
    result = await db.execute(query.order_by(desc(ContentPiece.created_at)).limit(limit))
    return [_content_piece_to_response(content) for content in result.scalars().all()]


@router.post("/content-pieces/{content_piece_id}/metrics", response_model=MetricSnapshotResponse)
async def create_metric_snapshot(
    content_piece_id: UUID,
    request: MetricSnapshotCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MetricSnapshotResponse:
    content = await _get_owned_content_piece(db, current_user, content_piece_id)
    engagement_rate, conversion_rate = _calculate_rates(request)
    metric = MetricSnapshot(
        user_id=current_user.id,
        content_piece_id=content.id,
        platform=request.platform or content.platform,
        impressions=request.impressions,
        views=request.views,
        likes=request.likes,
        saves=request.saves,
        comments=request.comments,
        shares=request.shares,
        clicks=request.clicks,
        conversions=request.conversions,
        engagement_rate=engagement_rate,
        conversion_rate=conversion_rate,
        raw_metrics=request.raw_metrics,
        captured_at=request.captured_at or datetime.utcnow(),
    )
    db.add(metric)
    await db.flush()
    _attach_metric_feedback_to_content(content, metric)
    await _create_metric_memory_candidate(db, current_user, content, metric)
    await _create_campaign_memory_candidate(db, current_user, content)
    return _metric_snapshot_to_response(metric)


@router.get("/content-pieces/{content_piece_id}/metrics", response_model=List[MetricSnapshotResponse])
async def list_metric_snapshots(
    content_piece_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[MetricSnapshotResponse]:
    await _get_owned_content_piece(db, current_user, content_piece_id)
    result = await db.execute(
        select(MetricSnapshot)
        .where(MetricSnapshot.content_piece_id == content_piece_id, MetricSnapshot.user_id == current_user.id)
        .order_by(desc(MetricSnapshot.captured_at))
    )
    return [_metric_snapshot_to_response(metric) for metric in result.scalars().all()]


@router.get("/content-pieces/{content_piece_id}/performance", response_model=ContentPerformanceResponse)
async def get_content_performance(
    content_piece_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> ContentPerformanceResponse:
    content = await _get_owned_content_piece(db, current_user, content_piece_id)
    result = await db.execute(
        select(MetricSnapshot)
        .where(MetricSnapshot.content_piece_id == content_piece_id, MetricSnapshot.user_id == current_user.id)
        .order_by(desc(MetricSnapshot.captured_at))
    )
    metrics = list(result.scalars().all())
    latest = _metric_snapshot_to_response(metrics[0]) if metrics else None
    return ContentPerformanceResponse(
        content_piece=_content_piece_to_response(content),
        latest_metrics=latest,
        metric_count=len(metrics),
    )
