"""
Enterprise Agent models.

These tables support the self-evolving media operations agent runtime, tool registry, MCP client
configuration, auditable memory, skills, and self-evolution candidates.
"""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.dialects.postgresql import UUID

from app.core.db import Base


class AgentRun(Base):
    """A single enterprise agent task run."""

    __tablename__ = "agent_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String(200), nullable=False, default="Agent Task")
    input_text = Column(Text, nullable=False)
    status = Column(String(30), nullable=False, default="pending", index=True)
    plan = Column(JSON, nullable=False, default=list)
    pending_tool_name = Column(String(120), nullable=False, default="")
    pending_tool_payload = Column(JSON, nullable=False, default=dict)
    approval_payload = Column(JSON, nullable=False, default=dict)
    resume_payload = Column(JSON, nullable=False, default=dict)
    final_output = Column(Text, nullable=False, default="")
    error_message = Column(Text, nullable=False, default="")
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class AgentEvent(Base):
    """Append-only event stream for an agent run."""

    __tablename__ = "agent_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(UUID(as_uuid=True), ForeignKey("agent_runs.id"), nullable=False, index=True)
    event_type = Column(String(50), nullable=False, index=True)
    message = Column(Text, nullable=False, default="")
    payload = Column(JSON, nullable=False, default=dict)
    sequence = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class AgentTool(Base):
    """Tool registry entry."""

    __tablename__ = "agent_tools"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(120), nullable=False, unique=True, index=True)
    display_name = Column(String(120), nullable=False)
    tool_type = Column(String(30), nullable=False, default="internal_tool")
    description = Column(Text, nullable=False, default="")
    input_schema = Column(JSON, nullable=False, default=dict)
    risk_level = Column(String(20), nullable=False, default="low")
    requires_approval = Column(Boolean, nullable=False, default=False)
    is_enabled = Column(Boolean, nullable=False, default=True)
    source_ref = Column(String(255), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AgentToolCall(Base):
    """Audit log for every tool call."""

    __tablename__ = "agent_tool_calls"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(UUID(as_uuid=True), ForeignKey("agent_runs.id"), nullable=True, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    tool_name = Column(String(120), nullable=False, index=True)
    tool_type = Column(String(30), nullable=False, default="internal_tool")
    status = Column(String(30), nullable=False, default="pending", index=True)
    input_payload = Column(JSON, nullable=False, default=dict)
    output_payload = Column(JSON, nullable=False, default=dict)
    error_message = Column(Text, nullable=False, default="")
    approval_status = Column(String(30), nullable=False, default="not_required")
    duration_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class MCPServer(Base):
    """MCP server configuration."""

    __tablename__ = "mcp_servers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    transport = Column(String(30), nullable=False, default="stdio")
    command = Column(Text, nullable=False, default="")
    url = Column(Text, nullable=False, default="")
    env = Column(JSON, nullable=False, default=dict)
    status = Column(String(30), nullable=False, default="inactive", index=True)
    is_enabled = Column(Boolean, nullable=False, default=True)
    last_error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class MCPTool(Base):
    """Tool discovered from an MCP server."""

    __tablename__ = "mcp_tools"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(UUID(as_uuid=True), ForeignKey("mcp_servers.id"), nullable=False, index=True)
    name = Column(String(160), nullable=False, index=True)
    description = Column(Text, nullable=False, default="")
    input_schema = Column(JSON, nullable=False, default=dict)
    risk_level = Column(String(20), nullable=False, default="medium")
    requires_approval = Column(Boolean, nullable=False, default=True)
    is_enabled = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AgentSkill(Base):
    """Reusable agent skill."""

    __tablename__ = "agent_skills"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    key = Column(String(120), nullable=False, unique=True, index=True)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=False, default="")
    status = Column(String(30), nullable=False, default="draft", index=True)
    is_enabled = Column(Boolean, nullable=False, default=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AgentSkillVersion(Base):
    """Versioned skill implementation/configuration."""

    __tablename__ = "agent_skill_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    skill_id = Column(UUID(as_uuid=True), ForeignKey("agent_skills.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    prompt_rules = Column(Text, nullable=False, default="")
    tool_policy = Column(JSON, nullable=False, default=dict)
    eval_result = Column(JSON, nullable=False, default=dict)
    status = Column(String(30), nullable=False, default="draft", index=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    published_at = Column(DateTime(timezone=True), nullable=True)


class AgentMemory(Base):
    """Auditable long-term memory."""

    __tablename__ = "agent_memories"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    memory_type = Column(String(40), nullable=False, index=True)
    scope = Column(String(120), nullable=False, default="user")
    content = Column(Text, nullable=False)
    source_ref = Column(String(255), nullable=False, default="")
    confidence = Column(Integer, nullable=False, default=80)
    review_status = Column(String(30), nullable=False, default="candidate", index=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)


class EvolutionCandidate(Base):
    """Self-evolution candidate that requires evaluation and human publishing."""

    __tablename__ = "evolution_candidates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    candidate_type = Column(String(40), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=False, default="")
    proposed_change = Column(JSON, nullable=False, default=dict)
    eval_result = Column(JSON, nullable=False, default=dict)
    status = Column(String(30), nullable=False, default="candidate", index=True)
    source_run_id = Column(UUID(as_uuid=True), ForeignKey("agent_runs.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
