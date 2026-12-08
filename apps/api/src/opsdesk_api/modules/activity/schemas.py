from datetime import datetime
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel
from opsdesk_api.modules.tasks.enums import EventTone

from .enums import ActivityType


class ActivityEventOut(ApiModel):
    id: UUID
    at: datetime
    type: ActivityType
    agent_id: UUID | None
    task_id: UUID | None
    message: str
    outcome: EventTone
