"""Every model, imported in one place.

Import this module (not a single ``modules.<domain>.models``) wherever the complete schema is needed:
Alembic, the app factory, the seed. It guarantees that all tables are registered on ``Base.metadata``
and that relationships between modules can resolve.
"""

from .core.db import Base
from .modules.activity.models import ActivityEvent
from .modules.agents.models import Agent, AgentServer, AgentSkill, AgentTool
from .modules.ai.models import ModelCall, ProviderKey
from .modules.approvals.models import Approval, ApprovalDecision, ApprovalRule, Counterparty
from .modules.assistant.models import ChatChange
from .modules.audit.models import AuditEntry
from .modules.chats.models import Chat, ChatMessage
from .modules.companies.models import Company, CompanySettings, Department
from .modules.devices.models import Device, DeviceCommand, PairingCode
from .modules.files.models import Attachment, File
from .modules.flows.models import Flow
from .modules.identity.models import Invitation, Membership, User
from .modules.improvements.models import Improvement
from .modules.integrations.models import Integration
from .modules.knowledge.models import KnowledgeNote
from .modules.mcp.models import McpServer, McpSignIn
from .modules.notifications.models import (
    Notification,
    NotificationDelivery,
    NotificationDigest,
    NotificationPreference,
)
from .modules.skills.models import Skill
from .modules.system.models import EngineStatus, IdempotencyKey, OutboxEvent
from .modules.tasks.models import (
    GoneTask,
    Schedule,
    Task,
    TaskEvent,
    TaskHandoff,
    TaskRefCounter,
    TaskSignal,
    TaskStage,
    TaskStep,
)
from .modules.teams.models import TeamPlan
from .modules.usage.models import UsageNotice, UsageRecord

__all__ = [
    "ActivityEvent",
    "Agent",
    "AgentServer",
    "AgentSkill",
    "AgentTool",
    "Approval",
    "ApprovalDecision",
    "ApprovalRule",
    "Attachment",
    "AuditEntry",
    "Base",
    "Chat",
    "ChatChange",
    "ChatMessage",
    "Company",
    "CompanySettings",
    "Counterparty",
    "Department",
    "Device",
    "DeviceCommand",
    "EngineStatus",
    "File",
    "Flow",
    "GoneTask",
    "IdempotencyKey",
    "Improvement",
    "Integration",
    "Invitation",
    "KnowledgeNote",
    "McpServer",
    "McpSignIn",
    "Membership",
    "ModelCall",
    "Notification",
    "NotificationDelivery",
    "NotificationDigest",
    "NotificationPreference",
    "OutboxEvent",
    "PairingCode",
    "ProviderKey",
    "Schedule",
    "Skill",
    "Task",
    "TaskEvent",
    "TaskHandoff",
    "TaskRefCounter",
    "TaskSignal",
    "TaskStage",
    "TaskStep",
    "TeamPlan",
    "UsageNotice",
    "UsageRecord",
    "User",
]
