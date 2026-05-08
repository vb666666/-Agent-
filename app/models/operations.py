"""Operational data models for self-evolving content operations."""
import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID

from app.core.db import Base


class PlatformAccount(Base):
    """A social platform account owned by a user or business space."""

    __tablename__ = "platform_accounts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    platform = Column(String(60), nullable=False, index=True)
    account_name = Column(String(160), nullable=False)
    account_handle = Column(String(160), nullable=False, default="")
    status = Column(String(30), nullable=False, default="active", index=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class Campaign(Base):
    """A content operations campaign that groups content and metrics."""

    __tablename__ = "campaigns"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    objective = Column(String(120), nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    status = Column(String(30), nullable=False, default="active", index=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class ContentPiece(Base):
    """A single content item generated, drafted, published, or evaluated."""

    __tablename__ = "content_pieces"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    campaign_id = Column(UUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=True, index=True)
    platform_account_id = Column(UUID(as_uuid=True), ForeignKey("platform_accounts.id"), nullable=True, index=True)
    agent_run_id = Column(UUID(as_uuid=True), ForeignKey("agent_runs.id"), nullable=True, index=True)
    title = Column(String(240), nullable=False)
    topic = Column(String(240), nullable=False, default="")
    platform = Column(String(60), nullable=False, default="")
    content_type = Column(String(60), nullable=False, default="post")
    status = Column(String(30), nullable=False, default="draft", index=True)
    body = Column(Text, nullable=False, default="")
    published_url = Column(Text, nullable=False, default="")
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    published_at = Column(DateTime(timezone=True), nullable=True)


class CreativeAsset(Base):
    """A media or asset record attached to content."""

    __tablename__ = "creative_assets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    content_piece_id = Column(UUID(as_uuid=True), ForeignKey("content_pieces.id"), nullable=True, index=True)
    asset_type = Column(String(40), nullable=False, default="image")
    uri = Column(Text, nullable=False)
    source = Column(String(80), nullable=False, default="")
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class PublishJob(Base):
    """A tracked publishing action for a content piece."""

    __tablename__ = "publish_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    content_piece_id = Column(UUID(as_uuid=True), ForeignKey("content_pieces.id"), nullable=False, index=True)
    platform_account_id = Column(UUID(as_uuid=True), ForeignKey("platform_accounts.id"), nullable=True, index=True)
    status = Column(String(30), nullable=False, default="pending", index=True)
    scheduled_at = Column(DateTime(timezone=True), nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=True)
    external_post_id = Column(String(200), nullable=False, default="")
    error_message = Column(Text, nullable=False, default="")
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class MetricSnapshot(Base):
    """A point-in-time performance snapshot for a published content piece."""

    __tablename__ = "metric_snapshots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    content_piece_id = Column(UUID(as_uuid=True), ForeignKey("content_pieces.id"), nullable=False, index=True)
    platform = Column(String(60), nullable=False, default="")
    impressions = Column(Integer, nullable=False, default=0)
    views = Column(Integer, nullable=False, default=0)
    likes = Column(Integer, nullable=False, default=0)
    saves = Column(Integer, nullable=False, default=0)
    comments = Column(Integer, nullable=False, default=0)
    shares = Column(Integer, nullable=False, default=0)
    clicks = Column(Integer, nullable=False, default=0)
    conversions = Column(Integer, nullable=False, default=0)
    engagement_rate = Column(Numeric(10, 6), nullable=False, default=0)
    conversion_rate = Column(Numeric(10, 6), nullable=False, default=0)
    raw_metrics = Column(JSON, nullable=False, default=dict)
    captured_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class AgentRunOperationalLink(Base):
    """A stable association between an Agent Run and operational entities."""

    __tablename__ = "agent_run_operational_links"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    run_id = Column(UUID(as_uuid=True), ForeignKey("agent_runs.id"), nullable=False, index=True)
    campaign_id = Column(UUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=True, index=True)
    content_piece_id = Column(UUID(as_uuid=True), ForeignKey("content_pieces.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class TrendSource(Base):
    """A user-owned compliant source for trend and reference discovery."""

    __tablename__ = "trend_sources"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    source_type = Column(String(40), nullable=False, default="rss", index=True)
    url = Column(Text, nullable=False, default="")
    platform = Column(String(60), nullable=False, default="auto", index=True)
    status = Column(String(30), nullable=False, default="active", index=True)
    headers_json = Column(JSON, nullable=False, default=dict)
    params_json = Column(JSON, nullable=False, default=dict)
    metadata_json = Column(JSON, nullable=False, default=dict)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
