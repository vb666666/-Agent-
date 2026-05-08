"""Auditable Agent Memory API."""
from datetime import datetime
from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.dependencies.auth import get_current_user
from app.models.agent import AgentMemory
from app.models.user import User

router = APIRouter(prefix="/memories", tags=["Memory"])


class MemoryCreateRequest(BaseModel):
    memory_type: str = Field(..., min_length=1, max_length=40)
    scope: str = Field(default="user", max_length=120)
    content: str = Field(..., min_length=1)
    source_ref: str = Field(default="")
    confidence: int = Field(default=80, ge=0, le=100)


class MemoryResponse(BaseModel):
    id: str
    memory_type: str
    scope: str
    content: str
    source_ref: str
    confidence: int
    review_status: str
    created_at: str
    reviewed_at: str | None = None


def _memory_to_response(memory: AgentMemory) -> MemoryResponse:
    return MemoryResponse(
        id=str(memory.id),
        memory_type=memory.memory_type,
        scope=memory.scope,
        content=memory.content,
        source_ref=memory.source_ref or "",
        confidence=memory.confidence,
        review_status=memory.review_status,
        created_at=memory.created_at.isoformat(),
        reviewed_at=memory.reviewed_at.isoformat() if memory.reviewed_at else None,
    )


async def _get_owned_memory(db: AsyncSession, user: User, memory_id: UUID) -> AgentMemory:
    result = await db.execute(
        select(AgentMemory).where(AgentMemory.id == memory_id, AgentMemory.user_id == user.id)
    )
    memory = result.scalar_one_or_none()
    if memory is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Memory")
    return memory


@router.get("", response_model=List[MemoryResponse])
async def list_memories(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[MemoryResponse]:
    result = await db.execute(
        select(AgentMemory)
        .where(AgentMemory.user_id == current_user.id)
        .order_by(AgentMemory.created_at.desc())
    )
    return [_memory_to_response(memory) for memory in result.scalars().all()]


@router.post("", response_model=MemoryResponse)
async def create_memory_candidate(
    request: MemoryCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MemoryResponse:
    memory = AgentMemory(
        user_id=current_user.id,
        memory_type=request.memory_type,
        scope=request.scope,
        content=request.content,
        source_ref=request.source_ref,
        confidence=request.confidence,
        review_status="candidate",
    )
    db.add(memory)
    await db.flush()
    return _memory_to_response(memory)


@router.post("/{memory_id}/approve", response_model=MemoryResponse)
async def approve_memory(
    memory_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MemoryResponse:
    memory = await _get_owned_memory(db, current_user, memory_id)
    memory.review_status = "approved"
    memory.reviewed_at = datetime.utcnow()
    await db.flush()
    return _memory_to_response(memory)


@router.post("/{memory_id}/reject", response_model=MemoryResponse)
async def reject_memory(
    memory_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MemoryResponse:
    memory = await _get_owned_memory(db, current_user, memory_id)
    memory.review_status = "rejected"
    memory.reviewed_at = datetime.utcnow()
    await db.flush()
    return _memory_to_response(memory)


@router.post("/{memory_id}/expire", response_model=MemoryResponse)
async def expire_memory(
    memory_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MemoryResponse:
    memory = await _get_owned_memory(db, current_user, memory_id)
    memory.review_status = "expired"
    memory.reviewed_at = datetime.utcnow()
    await db.flush()
    return _memory_to_response(memory)
