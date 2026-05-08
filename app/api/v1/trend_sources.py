"""Trend source management API."""
from datetime import datetime
from typing import Any, Dict, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.dependencies.auth import get_current_user
from app.models.operations import TrendSource
from app.models.user import User
from app.services.trend_service import ALLOWED_SOURCE_TYPES, normalize_platform


router = APIRouter(prefix="/trend-sources", tags=["Trend Sources"])


class TrendSourceCreateRequest(BaseModel):
    """Request body for creating a compliant trend source."""

    name: str = Field(..., min_length=1, max_length=160)
    source_type: str = Field(default="rss")
    url: str = Field(default="")
    platform: str = Field(default="auto")
    headers: Dict[str, Any] = Field(default_factory=dict)
    params: Dict[str, Any] = Field(default_factory=dict)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_type")
    @classmethod
    def _validate_source_type(cls, value: str) -> str:
        source_type = str(value or "rss").strip().lower()
        if source_type not in ALLOWED_SOURCE_TYPES:
            raise ValueError(f"source_type 只能是 {', '.join(sorted(ALLOWED_SOURCE_TYPES))}")
        return source_type

    @field_validator("platform")
    @classmethod
    def _normalize_platform(cls, value: str) -> str:
        return normalize_platform(value)


class TrendSourceUpdateRequest(BaseModel):
    """Request body for updating a trend source."""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    source_type: str | None = None
    url: str | None = None
    platform: str | None = None
    status: str | None = None
    headers: Dict[str, Any] | None = None
    params: Dict[str, Any] | None = None
    metadata: Dict[str, Any] | None = None

    @field_validator("source_type")
    @classmethod
    def _validate_source_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        source_type = str(value or "").strip().lower()
        if source_type not in ALLOWED_SOURCE_TYPES:
            raise ValueError(f"source_type 只能是 {', '.join(sorted(ALLOWED_SOURCE_TYPES))}")
        return source_type

    @field_validator("platform")
    @classmethod
    def _normalize_platform(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_platform(value)

    @field_validator("status")
    @classmethod
    def _validate_status(cls, value: str | None) -> str | None:
        if value is None:
            return None
        status_value = str(value or "").strip().lower()
        if status_value not in {"active", "disabled"}:
            raise ValueError("status 只能是 active 或 disabled")
        return status_value


class TrendSourceResponse(BaseModel):
    id: str
    name: str
    source_type: str
    url: str
    platform: str
    status: str
    headers: Dict[str, Any]
    params: Dict[str, Any]
    metadata: Dict[str, Any]
    last_checked_at: str | None = None
    last_error: str
    created_at: str
    updated_at: str


def _trend_source_to_response(source: TrendSource) -> TrendSourceResponse:
    return TrendSourceResponse(
        id=str(source.id),
        name=source.name,
        source_type=source.source_type,
        url=source.url,
        platform=source.platform,
        status=source.status,
        headers=source.headers_json or {},
        params=source.params_json or {},
        metadata=source.metadata_json or {},
        last_checked_at=source.last_checked_at.isoformat() if source.last_checked_at else None,
        last_error=source.last_error or "",
        created_at=source.created_at.isoformat(),
        updated_at=source.updated_at.isoformat(),
    )


async def _get_owned_source(db: AsyncSession, user: User, source_id: UUID) -> TrendSource:
    result = await db.execute(
        select(TrendSource).where(TrendSource.id == source_id, TrendSource.user_id == user.id)
    )
    source = result.scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到趋势数据来源")
    return source


@router.get("", response_model=List[TrendSourceResponse])
async def list_trend_sources(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[TrendSourceResponse]:
    result = await db.execute(
        select(TrendSource)
        .where(TrendSource.user_id == current_user.id)
        .order_by(desc(TrendSource.updated_at), desc(TrendSource.created_at))
    )
    return [_trend_source_to_response(source) for source in result.scalars().all()]


@router.post("", response_model=TrendSourceResponse)
async def create_trend_source(
    request: TrendSourceCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> TrendSourceResponse:
    source = TrendSource(
        user_id=current_user.id,
        name=request.name,
        source_type=request.source_type,
        url=request.url.strip(),
        platform=request.platform,
        headers_json=request.headers,
        params_json=request.params,
        metadata_json=request.metadata,
        status="active",
    )
    db.add(source)
    await db.flush()
    return _trend_source_to_response(source)


@router.patch("/{source_id}", response_model=TrendSourceResponse)
async def update_trend_source(
    source_id: UUID,
    request: TrendSourceUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> TrendSourceResponse:
    source = await _get_owned_source(db, current_user, source_id)
    if request.name is not None:
        source.name = request.name
    if request.source_type is not None:
        source.source_type = request.source_type
    if request.url is not None:
        source.url = request.url.strip()
    if request.platform is not None:
        source.platform = request.platform
    if request.status is not None:
        source.status = request.status
    if request.headers is not None:
        source.headers_json = request.headers
    if request.params is not None:
        source.params_json = request.params
    if request.metadata is not None:
        source.metadata_json = request.metadata
    source.updated_at = datetime.utcnow()
    await db.flush()
    return _trend_source_to_response(source)


@router.delete("/{source_id}", response_model=TrendSourceResponse)
async def delete_trend_source(
    source_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> TrendSourceResponse:
    source = await _get_owned_source(db, current_user, source_id)
    source.status = "disabled"
    source.updated_at = datetime.utcnow()
    await db.flush()
    return _trend_source_to_response(source)
