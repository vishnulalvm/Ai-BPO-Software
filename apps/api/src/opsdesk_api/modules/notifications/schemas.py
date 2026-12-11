from datetime import datetime
from uuid import UUID

from pydantic import Field

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.tasks.enums import EventTone

from .enums import Channel, Group, NotificationKind


class NotificationOut(ApiModel):
    id: UUID
    kind: NotificationKind
    tone: EventTone
    title: str
    body: str | None
    # What it is about. A task is opened in its drawer; with none, the kind says where to look.
    task_id: UUID | None
    approval_id: UUID | None
    integration_id: UUID | None
    created_at: datetime
    # Null: not read yet.
    read_at: datetime | None


class NotificationPage(ApiModel):
    items: list[NotificationOut]
    # Send this as `cursor` to get the next page. Null on the last page.
    next_cursor: str | None
    # How many the person has not read, on every page together.
    unread: int


class ReadIn(ApiInput):
    # The notifications that were read. Left out or null: all of them.
    ids: list[UUID] | None = Field(default=None, max_length=200)


class UnreadOut(ApiModel):
    unread: int


class ChoiceOut(ApiModel):
    """One kind of news, and whether this person gets it in Opsdesk and by email."""

    group: Group
    # Null: this kind does not come that way at all (the day's summary is an email only).
    app: bool | None
    email: bool


class PreferencesOut(ApiModel):
    # Only the kinds of news a person with this role can get.
    choices: list[ChoiceOut]
    # False: this server has no mail server, so nothing is sent by email whatever is chosen here.
    email_ready: bool
    # Where email goes: the address the person signs in with.
    address: str
    # The hour of the day, where the company is, from which the day's summary is sent.
    digest_hour: int


class ChoiceIn(ApiInput):
    group: Group
    channel: Channel
    on: bool
