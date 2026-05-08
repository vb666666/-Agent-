"""
数据库连接模块
配置 SQLAlchemy AsyncSession
"""
import uuid
from typing import AsyncGenerator

import psycopg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    AsyncEngine,
    AsyncConnection,
    create_async_engine,
    async_sessionmaker
)
from sqlalchemy.orm import declarative_base
from app.core.config import settings

# 创建异步引擎
engine = create_async_engine(
    settings.async_database_url,
    echo=settings.debug,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
)

# 创建异步会话工厂
async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# 声明基类
Base = declarative_base()


async def _ensure_agent_run_approval_columns(conn: AsyncConnection) -> None:
    """Add AgentRun approval columns that may be missing in older dev databases."""
    statements = (
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS pending_tool_name VARCHAR(120) NOT NULL DEFAULT ''",
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS pending_tool_payload JSON NOT NULL DEFAULT '{}'",
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS approval_payload JSON NOT NULL DEFAULT '{}'",
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS resume_payload JSON NOT NULL DEFAULT '{}'",
    )
    for statement in statements:
        await conn.execute(text(statement))


async def _ensure_trend_source_columns(conn: AsyncConnection) -> None:
    """Add TrendSource audit/config columns that may be missing in older dev databases."""
    statements = (
        "ALTER TABLE trend_sources ADD COLUMN IF NOT EXISTS headers_json JSON NOT NULL DEFAULT '{}'",
        "ALTER TABLE trend_sources ADD COLUMN IF NOT EXISTS params_json JSON NOT NULL DEFAULT '{}'",
        "ALTER TABLE trend_sources ADD COLUMN IF NOT EXISTS metadata_json JSON NOT NULL DEFAULT '{}'",
        "ALTER TABLE trend_sources ADD COLUMN IF NOT EXISTS last_checked_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE trend_sources ADD COLUMN IF NOT EXISTS last_error TEXT NOT NULL DEFAULT ''",
    )
    for statement in statements:
        await conn.execute(text(statement))


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """
    获取异步数据库会话
    用于 FastAPI 依赖注入
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db() -> None:
    """
    初始化数据库（创建表）
    """
    import app.models  # noqa: F401 - ensure all SQLAlchemy models are registered

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _ensure_agent_run_approval_columns(conn)
        await _ensure_trend_source_columns(conn)
    print("[DB] Database initialized")


async def close_db() -> None:
    """
    关闭数据库连接
    """
    await engine.dispose()
    print("[DB] Database connection closed")


def agent_run_channel(run_id: uuid.UUID) -> str:
    """生成 PostgreSQL NOTIFY 频道名（只允许字母数字下划线）"""
    return f"agent_run_{str(run_id).replace('-', '_')}"


async def notify_agent_run(run_id: uuid.UUID) -> None:
    """向 agent_run_{run_id} 频道发送 NOTIFY，唤醒 SSE 监听器"""
    channel = agent_run_channel(run_id)
    async with await psycopg.AsyncConnection.connect(
        settings.postgres_uri, autocommit=True
    ) as conn:
        await conn.execute(f"NOTIFY {channel}")
