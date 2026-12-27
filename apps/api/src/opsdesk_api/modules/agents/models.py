from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, VersionMixin, enum_column, utcnow
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.integrations.models import Integration
from opsdesk_api.modules.mcp.models import McpServer
from opsdesk_api.modules.skills.models import Skill

from .enums import AgentLevel, ApprovalPolicy, ModelProvider


class Agent(IdMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """An AI worker. Its status and statistics are derived from its flags and tasks, never stored."""

    __tablename__ = "agents"
    __table_args__ = (
        sa.Index("ix_agents_company_id_sort_order", "company_id", "sort_order"),
        sa.CheckConstraint("task_prefix ~ '^[A-Z]{2,8}$'", name="task_prefix_format"),
    )

    department_id: Mapped[UUID] = mapped_column(sa.ForeignKey("departments.id"), index=True)
    name: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    purpose: Mapped[str] = mapped_column(default="")
    icon: Mapped[str]  # UI token, e.g. "calculator". The frontend owns the list.
    hue: Mapped[str]  # UI token, e.g. "indigo"
    enabled: Mapped[bool] = mapped_column(default=True)
    paused: Mapped[bool] = mapped_column(default=False)
    provider: Mapped[ModelProvider] = mapped_column(enum_column(ModelProvider, "provider"))
    approval_policy: Mapped[ApprovalPolicy] = mapped_column(enum_column(ApprovalPolicy, "approval_policy"))
    # Start of this agent's task references: "ACC" gives ACC-7842.
    task_prefix: Mapped[str] = mapped_column(sa.String(8))
    sort_order: Mapped[int] = mapped_column(default=0)  # board order
    last_activity_at: Mapped[datetime | None]
    # Its place in the hierarchy. It counts only while ``company_settings.hierarchy`` is on.
    level: Mapped[AgentLevel] = mapped_column(
        enum_column(AgentLevel, "level"), default=AgentLevel.AGENT, server_default=AgentLevel.AGENT.value
    )
    manager_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"), index=True)

    # lazy="raise": async code cannot load on attribute access, so a query must ask for it with selectinload().
    tools: Mapped[list[Integration]] = relationship(secondary="agent_tools", lazy="raise", order_by=Integration.name)
    # Without their long parts (a skill's guide, what a server offers): the runtime reads those when it needs them.
    skills: Mapped[list[Skill]] = relationship(secondary="agent_skills", lazy="raise", order_by=Skill.name)
    servers: Mapped[list[McpServer]] = relationship(secondary="agent_servers", lazy="raise", order_by=McpServer.name)
    # Files that stay with it: it can open them in every task and chat. In the order they were added.
    files: Mapped[list[File]] = relationship(
        secondary=Attachment.__table__, viewonly=True, lazy="raise", order_by=(Attachment.at, Attachment.id)
    )


class AgentTool(TenantMixin, Base):
    """An integration the agent may use."""

    __tablename__ = "agent_tools"

    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    integration_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("integrations.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class AgentSkill(TenantMixin, Base):
    """A skill the agent has."""

    __tablename__ = "agent_skills"

    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    skill_id: Mapped[UUID] = mapped_column(sa.ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True, index=True)


class AgentServer(TenantMixin, Base):
    """An MCP server whose tools the agent may use."""

    __tablename__ = "agent_servers"

    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    server_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Workflow(IdMixin, TenantMixin, Base):
    """One immutable version of an agent's workflow graph.

    Saving in the builder adds a version; running tasks keep the version they started with.
    """

    __tablename__ = "workflows"
    __table_args__ = (
        sa.UniqueConstraint("agent_id", "version"),
        sa.Index("uq_workflows_agent_id_active", "agent_id", unique=True, postgresql_where=sa.text("is_active")),
        sa.CheckConstraint("version >= 1", name="version_positive"),
    )

    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"))
    version: Mapped[int]
    graph: Mapped[dict[str, Any]] = mapped_column(JSONB)  # {"nodes": [...], "edges": [...]}
    is_active: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
