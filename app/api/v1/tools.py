"""Tool Registry API."""
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.tool_registry import tool_registry
from app.core.db import get_async_session
from app.dependencies.auth import get_current_user
from app.models.agent import AgentRun, AgentTool
from app.models.user import User

router = APIRouter(prefix="/tools", tags=["Tools"])


class ToolCreateRequest(BaseModel):
    name: str = Field(..., min_length=3, max_length=120)
    display_name: str = Field(..., min_length=1, max_length=120)
    tool_type: str = Field(default="http_tool")
    description: str = Field(default="")
    input_schema: Dict[str, Any] = Field(default_factory=dict)
    risk_level: str = Field(default="medium")
    requires_approval: bool = Field(default=True)
    source_ref: str = Field(default="")


class ToolInvokeRequest(BaseModel):
    input_payload: Dict[str, Any] = Field(default_factory=dict)
    run_id: Optional[UUID] = Field(default=None)
    permission_mode: str = Field(default="full_access")


class ToolResponse(BaseModel):
    id: str
    name: str
    display_name: str
    tool_type: str
    description: str
    input_schema: Dict[str, Any]
    risk_level: str
    requires_approval: bool
    is_enabled: bool
    source_ref: str


def _tool_to_response(tool: AgentTool) -> ToolResponse:
    return ToolResponse(
        id=str(tool.id),
        name=tool.name,
        display_name=tool.display_name,
        tool_type=tool.tool_type,
        description=tool.description or "",
        input_schema=tool.input_schema or {},
        risk_level=tool.risk_level,
        requires_approval=tool.requires_approval,
        is_enabled=tool.is_enabled,
        source_ref=tool.source_ref or "",
    )


@router.get("", response_model=List[ToolResponse])
async def list_tools(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[ToolResponse]:
    tools = await tool_registry.list_tools(db)
    return [_tool_to_response(tool) for tool in tools]


@router.post("", response_model=ToolResponse)
async def create_tool(
    request: ToolCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> ToolResponse:
    result = await db.execute(select(AgentTool).where(AgentTool.name == request.name))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="工具名称已存在")

    tool = AgentTool(
        name=request.name,
        display_name=request.display_name,
        tool_type=request.tool_type,
        description=request.description,
        input_schema=request.input_schema,
        risk_level=request.risk_level,
        requires_approval=request.requires_approval,
        is_enabled=True,
        source_ref=request.source_ref,
    )
    db.add(tool)
    await db.flush()
    return _tool_to_response(tool)


@router.get("/{tool_id}", response_model=ToolResponse)
async def get_tool(
    tool_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> ToolResponse:
    result = await db.execute(select(AgentTool).where(AgentTool.id == tool_id))
    tool = result.scalar_one_or_none()
    if tool is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到工具")
    return _tool_to_response(tool)


@router.post("/{tool_id}/invoke")
async def invoke_tool(
    tool_id: UUID,
    request: ToolInvokeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Dict[str, Any]:
    result = await db.execute(select(AgentTool).where(AgentTool.id == tool_id))
    tool = result.scalar_one_or_none()
    if tool is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到工具")

    if request.run_id:
        run_result = await db.execute(
            select(AgentRun).where(AgentRun.id == request.run_id, AgentRun.user_id == current_user.id)
        )
        if run_result.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Agent Run")

    return await tool_registry.invoke_tool(
        db=db,
        user=current_user,
        tool_name=tool.name,
        payload=request.input_payload,
        run_id=request.run_id,
        permission_mode=request.permission_mode,
    )
