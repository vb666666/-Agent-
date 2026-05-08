"""MCP Client management API."""
from datetime import datetime
import shlex
from typing import Any, Dict, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.dependencies.auth import get_current_user
from app.models.agent import AgentTool, MCPServer, MCPTool
from app.models.user import User

router = APIRouter(prefix="/mcp-servers", tags=["MCP"])


class MCPServerCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    transport: str = Field(default="stdio")
    command: str = Field(default="")
    url: str = Field(default="")
    env: Dict[str, str] = Field(default_factory=dict)


class MCPToolUpdateRequest(BaseModel):
    is_enabled: bool = Field(default=False)
    requires_approval: bool = Field(default=True)
    risk_level: str = Field(default="medium")


class MCPServerResponse(BaseModel):
    id: str
    name: str
    transport: str
    command: str
    url: str
    env_keys: List[str]
    status: str
    is_enabled: bool
    last_error: str
    created_at: str
    updated_at: str


class MCPToolResponse(BaseModel):
    id: str
    server_id: str
    name: str
    description: str
    input_schema: Dict[str, Any]
    risk_level: str
    requires_approval: bool
    is_enabled: bool


class MCPPresetResponse(BaseModel):
    id: str
    name: str
    provider: str
    category: str
    description: str
    recommended_for: List[str]
    transport: str
    command: str = ""
    url: str = ""
    env_keys: List[str] = Field(default_factory=list)
    risk_level: str = "medium"
    docs_url: str = ""
    auth_hint: str = ""


MCP_PRESETS: List[MCPPresetResponse] = [
    MCPPresetResponse(
        id="tavily-search",
        name="Tavily 搜索与网页抽取",
        provider="Tavily",
        category="趋势研究",
        description="实时搜索、网页抽取、站点地图和公开网页爬取，适合热点参考和竞品资料检索。",
        recommended_for=["今天热点", "竞品参考", "公开网页摘要"],
        transport="stdio",
        command="npx -y tavily-mcp@latest",
        env_keys=["TAVILY_API_KEY"],
        risk_level="medium",
        docs_url="https://github.com/tavily-ai/tavily-mcp",
        auth_hint="需要 Tavily API Key。默认按中风险处理，抓取/批量任务建议人工确认。",
    ),
    MCPPresetResponse(
        id="exa-search",
        name="Exa 语义搜索",
        provider="Exa",
        category="趋势研究",
        description="语义搜索、网页检索和研究工具，适合找行业资料、案例和外部参考。",
        recommended_for=["行业资料", "案例检索", "语义搜索"],
        transport="stdio",
        command="npx -y exa-mcp-server",
        env_keys=["EXA_API_KEY"],
        risk_level="medium",
        docs_url="https://docs.exa.ai/reference/exa-mcp",
        auth_hint="需要 Exa API Key。第一版建议只启用搜索/网页读取能力。",
    ),
    MCPPresetResponse(
        id="firecrawl-extract",
        name="Firecrawl 网页抽取",
        provider="Firecrawl",
        category="网页抽取",
        description="公开网页抓取、搜索、结构化抽取和批量抓取，适合把外部网页转成可用素材。",
        recommended_for=["公开网页抽取", "资料整理", "页面结构化"],
        transport="stdio",
        command="npx -y firecrawl-mcp",
        env_keys=["FIRECRAWL_API_KEY"],
        risk_level="high",
        docs_url="https://docs.firecrawl.dev/mcp",
        auth_hint="需要 Firecrawl API Key。批量抓取成本和合规风险较高，默认建议人工确认。",
    ),
    MCPPresetResponse(
        id="notion-workspace",
        name="Notion 知识库",
        provider="Notion",
        category="团队知识库",
        description="连接 Notion 工作区，用于选题库、内容日历、素材库和 SOP 查询。",
        recommended_for=["选题库", "内容日历", "团队 SOP"],
        transport="streamable_http",
        url="https://mcp.notion.com/mcp",
        risk_level="medium",
        docs_url="https://developers.notion.com/guides/mcp/get-started-with-mcp",
        auth_hint="Notion 官方 MCP 需要用户完成 OAuth。当前系统只提供配置入口，刷新能力前可能还需要补 OAuth 流程。",
    ),
]


def _server_to_response(server: MCPServer) -> MCPServerResponse:
    return MCPServerResponse(
        id=str(server.id),
        name=server.name,
        transport=server.transport,
        command=server.command or "",
        url=server.url or "",
        env_keys=sorted(list((server.env or {}).keys())),
        status=server.status,
        is_enabled=server.is_enabled,
        last_error=server.last_error or "",
        created_at=server.created_at.isoformat(),
        updated_at=server.updated_at.isoformat(),
    )


def _tool_to_response(tool: MCPTool) -> MCPToolResponse:
    return MCPToolResponse(
        id=str(tool.id),
        server_id=str(tool.server_id),
        name=tool.name,
        description=tool.description or "",
        input_schema=tool.input_schema or {},
        risk_level=tool.risk_level,
        requires_approval=tool.requires_approval,
        is_enabled=tool.is_enabled,
    )


async def _get_owned_server(db: AsyncSession, user: User, server_id: UUID) -> MCPServer:
    result = await db.execute(
        select(MCPServer).where(MCPServer.id == server_id, MCPServer.user_id == user.id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 MCP Server")
    return server


@router.get("/presets", response_model=List[MCPPresetResponse])
async def list_mcp_presets() -> List[MCPPresetResponse]:
    return MCP_PRESETS


@router.get("", response_model=List[MCPServerResponse])
async def list_mcp_servers(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[MCPServerResponse]:
    result = await db.execute(
        select(MCPServer).where(MCPServer.user_id == current_user.id).order_by(MCPServer.created_at.desc())
    )
    return [_server_to_response(server) for server in result.scalars().all()]


@router.post("", response_model=MCPServerResponse)
async def create_mcp_server(
    request: MCPServerCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MCPServerResponse:
    server = MCPServer(
        user_id=current_user.id,
        name=request.name,
        transport=request.transport,
        command=request.command,
        url=request.url,
        env=request.env,
        status="inactive",
        is_enabled=True,
    )
    db.add(server)
    await db.flush()
    return _server_to_response(server)


@router.post("/{server_id}/refresh", response_model=MCPServerResponse)
async def refresh_mcp_server(
    server_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MCPServerResponse:
    server = await _get_owned_server(db, current_user, server_id)
    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient
    except ImportError as exc:
        server.status = "error"
        server.last_error = "缺少 langchain-mcp-adapters 依赖，请先安装 requirements.txt"
        server.updated_at = datetime.utcnow()
        await db.flush()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=server.last_error,
        ) from exc

    try:
        config = _build_mcp_client_config(server)
        client = MultiServerMCPClient(config)
        tools = await client.get_tools()

        await db.execute(delete(MCPTool).where(MCPTool.server_id == server.id))
        for tool in tools:
            input_schema = _extract_tool_schema(tool)
            mcp_tool = MCPTool(
                server_id=server.id,
                name=tool.name,
                description=getattr(tool, "description", "") or "",
                input_schema=input_schema,
                risk_level="medium",
                requires_approval=True,
                is_enabled=False,
            )
            db.add(mcp_tool)

            registry_name = f"mcp.{server.name}.{tool.name}"
            existing_result = await db.execute(select(AgentTool).where(AgentTool.name == registry_name))
            existing_tool = existing_result.scalar_one_or_none()
            if existing_tool:
                existing_tool.description = mcp_tool.description
                existing_tool.input_schema = input_schema
                existing_tool.risk_level = "medium"
                existing_tool.requires_approval = True
                existing_tool.is_enabled = False
                existing_tool.source_ref = str(server.id)
                existing_tool.updated_at = datetime.utcnow()
            else:
                db.add(
                    AgentTool(
                        name=registry_name,
                        display_name=f"{server.name}/{tool.name}",
                        tool_type="mcp_tool",
                        description=mcp_tool.description,
                        input_schema=input_schema,
                        risk_level="medium",
                        requires_approval=True,
                        is_enabled=False,
                        source_ref=str(server.id),
                    )
                )

        server.status = "active"
        server.last_error = ""
    except Exception as exc:
        server.status = "error"
        server.last_error = str(exc)[:1000]

    server.updated_at = datetime.utcnow()
    await db.flush()
    return _server_to_response(server)


@router.get("/{server_id}/tools", response_model=List[MCPToolResponse])
async def list_mcp_tools(
    server_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[MCPToolResponse]:
    await _get_owned_server(db, current_user, server_id)
    result = await db.execute(
        select(MCPTool).where(MCPTool.server_id == server_id).order_by(MCPTool.name.asc())
    )
    return [_tool_to_response(tool) for tool in result.scalars().all()]


@router.patch("/{server_id}/tools/{tool_id}", response_model=MCPToolResponse)
async def update_mcp_tool(
    server_id: UUID,
    tool_id: UUID,
    request: MCPToolUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> MCPToolResponse:
    server = await _get_owned_server(db, current_user, server_id)
    result = await db.execute(
        select(MCPTool).where(MCPTool.id == tool_id, MCPTool.server_id == server_id)
    )
    tool = result.scalar_one_or_none()
    if tool is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 MCP Tool")

    tool.is_enabled = request.is_enabled
    tool.requires_approval = request.requires_approval
    tool.risk_level = request.risk_level
    tool.updated_at = datetime.utcnow()

    registry_name = f"mcp.{server.name}.{tool.name}"
    registry_result = await db.execute(select(AgentTool).where(AgentTool.name == registry_name))
    registry_tool = registry_result.scalar_one_or_none()
    if registry_tool:
        registry_tool.is_enabled = request.is_enabled
        registry_tool.requires_approval = request.requires_approval
        registry_tool.risk_level = request.risk_level
        registry_tool.updated_at = datetime.utcnow()

    await db.flush()
    return _tool_to_response(tool)


def _build_mcp_client_config(server: MCPServer) -> Dict[str, Any]:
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


def _extract_tool_schema(tool) -> Dict[str, Any]:
    args_schema = getattr(tool, "args_schema", None)
    if args_schema is not None and hasattr(args_schema, "model_json_schema"):
        return args_schema.model_json_schema()
    args = getattr(tool, "args", None)
    if isinstance(args, dict):
        return {"type": "object", "properties": args}
    return {}
