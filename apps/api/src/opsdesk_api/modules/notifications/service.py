"""Telling people: written in the transaction of what they are told about.

::

    an action's transaction: the change + Journal.record + Notifier.<what happened>
        → one ``notifications`` row per person who wants it in Opsdesk or by email
        → one ``notification_deliveries`` row per email that is owed
        → the event ``notification.created`` for that person's open windows
    the worker's Postman: sends the emails that are due (``postman.py``)

Nothing is sent here. A change that is rolled back tells nobody, and a change that is saved cannot forget
to: the rows commit together. ``routing.py`` decides who and how; this module reads what it needs to ask.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.approvals.models import Approval
from opsdesk_api.modules.approvals.rules import WHO
from opsdesk_api.modules.companies.models import CompanySettings
from opsdesk_api.modules.companies.schemas import NotificationSettings
from opsdesk_api.modules.identity.models import Membership, User
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.outbox import emit
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.models import Task

from .enums import Channel, DeliveryStatus, Group, NotificationKind
from .models import Notification, NotificationDelivery, NotificationPreference
from .routing import GROUP_OF, Choices, Person, deciders, for_failure, managing, wants

# The longest title and text a notification keeps. What it is about has the rest.
TITLE_CHARS = 300
BODY_CHARS = 1000
DECIDED_FIRST = "It was settled before the email went out."


def clip(text: str, length: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else f"{text[: length - 1].rstrip()}…"


def sentence(text: str) -> str:
    """The text as a sentence: with a full stop when it has no ending of its own."""
    text = text.strip()
    return text if not text or text[-1] in ".!?…" else f"{text}."


@dataclass(frozen=True)
class Note:
    """What to tell."""

    kind: NotificationKind
    title: str
    body: str | None = None
    tone: EventTone = EventTone.INFO
    task_id: UUID | None = None
    approval_id: UUID | None = None
    integration_id: UUID | None = None
    # Names the happening. A second note with the same key tells a person nothing new.
    key: str | None = None


class Notifier:
    def __init__(self, session: AsyncSession, company_id: UUID) -> None:
        self.session = session
        self.company_id = company_id
        self._people: list[Person] | None = None

    # Reading

    async def people(self) -> list[Person]:
        """The company's members."""
        if self._people is None:
            rows = await self.session.execute(
                sa.select(Membership, User)
                .join(User, User.id == Membership.user_id)
                .where(Membership.company_id == self.company_id)
                .order_by(User.name, User.id)
            )
            self._people = [
                Person(user.id, membership.role, user.name or user.email, user.email, membership.title)
                for membership, user in rows
            ]
        return self._people

    async def defaults(self) -> dict[str, bool]:
        """The company's switches: what goes out by email to people who have not chosen."""
        stored = await self.session.scalar(
            sa.select(CompanySettings.notifications).where(CompanySettings.company_id == self.company_id)
        )
        return NotificationSettings.model_validate(stored or {}).model_dump()

    async def choices(self, users: Sequence[UUID]) -> dict[UUID, Choices]:
        """What each of these people chose for themselves."""
        chosen: dict[UUID, dict[tuple[Group, Channel], bool]] = {user: {} for user in users}
        if not users:
            return dict(chosen)
        rows = await self.session.scalars(
            sa.select(NotificationPreference).where(
                NotificationPreference.company_id == self.company_id, NotificationPreference.user_id.in_(users)
            )
        )
        for row in rows:
            chosen[row.user_id][Group(row.topic), Channel(row.channel)] = row.enabled
        return dict(chosen)

    # Writing

    async def tell(self, note: Note, to: Iterable[Person], *, email: bool | None = None) -> list[Person]:
        """Tell these people, each the way they want it. Answers with who was newly told.

        ``email``: for a workflow's own notification step, whether the step says "by email". Every other
        kind of news follows what the person chose and the company's defaults.
        """
        people = list({person.user_id: person for person in to}.values())
        group = GROUP_OF[note.kind]
        ways: dict[UUID, tuple[bool, bool]] = {}
        if group is None:
            ways = {person.user_id: (True, bool(email)) for person in people}
        elif people:
            defaults = await self.defaults()
            chosen = await self.choices([person.user_id for person in people])
            for person in people:
                mine = chosen[person.user_id]
                in_app = wants(group, Channel.APP, mine, defaults)
                by_email = wants(group, Channel.EMAIL, mine, defaults)
                if in_app or by_email:
                    ways[person.user_id] = (in_app, by_email)
        if not ways:
            return []
        now = utcnow()
        rows = [
            {
                "id": uuid7(),
                "company_id": self.company_id,
                "user_id": user_id,
                "kind": note.kind,
                "tone": note.tone,
                "title": clip(note.title, TITLE_CHARS),
                "body": clip(note.body, BODY_CHARS) if note.body else None,
                "task_id": note.task_id,
                "approval_id": note.approval_id,
                "integration_id": note.integration_id,
                "key": note.key,
                "in_app": in_app,
                "created_at": now,
            }
            for user_id, (in_app, _) in ways.items()
        ]
        new = (
            await self.session.execute(
                insert(Notification)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["company_id", "user_id", "key"])
                .returning(Notification.id, Notification.user_id)
            )
        ).all()
        for notification_id, user_id in new:
            in_app, by_email = ways[user_id]
            if by_email:
                self.session.add(
                    NotificationDelivery(
                        company_id=self.company_id, user_id=user_id, notification_id=notification_id, due_at=now
                    )
                )
            if in_app:
                emit(self.session, self.company_id, "notification.created", only_user=user_id, id=str(notification_id))
        await self.session.flush()
        told = {user_id for _, user_id in new}
        return [person for person in people if person.user_id in told]

    async def settle(
        self,
        *,
        approval_id: UUID | None = None,
        task_id: UUID | None = None,
        kinds: Sequence[NotificationKind] = (),
    ) -> None:
        """What these notifications asked for is done (the request was decided, the failed task was started
        again): nobody needs to read them any more, and an email that still waits is not sent."""
        about = [Notification.company_id == self.company_id, Notification.read_at.is_(None)]
        if approval_id is not None:
            about.append(Notification.approval_id == approval_id)
        if task_id is not None:
            about.append(Notification.task_id == task_id)
        if kinds:
            about.append(Notification.kind.in_(kinds))
        settled = (
            await self.session.execute(
                sa.update(Notification)
                .where(*about)
                .values(read_at=utcnow())
                .returning(Notification.id, Notification.user_id, Notification.in_app)
            )
        ).all()
        if not settled:
            return
        await self.session.execute(
            sa.update(NotificationDelivery)
            .where(
                NotificationDelivery.company_id == self.company_id,
                NotificationDelivery.notification_id.in_([row.id for row in settled]),
                NotificationDelivery.status == DeliveryStatus.WAITING,
            )
            .values(status=DeliveryStatus.DROPPED, problem=DECIDED_FIRST)
        )
        for user_id in {row.user_id for row in settled if row.in_app}:
            emit(self.session, self.company_id, "notification.read", only_user=user_id, id=None)

    # What happened

    async def approval_requested(self, approval: Approval, task: Task, agent: str) -> None:
        """A request waits: everyone who may decide it hears."""
        await self.tell(
            Note(
                NotificationKind.APPROVAL_REQUESTED,
                f"{agent} asks for approval: “{task.title}”",
                f"{sentence(approval.action)} {sentence(approval.reason)}",
                EventTone.WARNING,
                task_id=task.id,
                approval_id=approval.id,
                key=f"approval:{approval.id}:requested",
            ),
            deciders(await self.people(), approval.approver),
        )

    async def approval_reminder(self, approval: Approval, task: Task, hours: int, *, doing: str | None = None) -> None:
        """It still waits, for ``hours`` now. ``doing`` names the reminder: said twice, it is told once."""
        answered = [decision.user_id for decision in approval.decisions if decision.user_id]
        waited = f"{hours} hour{'' if hours == 1 else 's'}"
        await self.tell(
            Note(
                NotificationKind.APPROVAL_REMINDER,
                f"Still waiting for approval: “{task.title}”",
                f"{sentence(approval.action)} Nobody has decided for {waited}.",
                EventTone.WARNING,
                task_id=task.id,
                approval_id=approval.id,
                key=f"approval:{approval.id}:reminder:{doing or hours}",
            ),
            deciders(await self.people(), approval.approver, but=answered),
        )

    async def approval_escalated(self, approval: Approval, task: Task) -> None:
        """Nobody answered and the request went one level up: the people of that level hear."""
        await self.tell(
            Note(
                NotificationKind.APPROVAL_ESCALATED,
                f"“{task.title}” waited 1 day for approval and now needs {WHO[approval.approver]}",
                sentence(approval.action),
                EventTone.WARNING,
                task_id=task.id,
                approval_id=approval.id,
                key=f"approval:{approval.id}:escalated",
            ),
            deciders(await self.people(), approval.approver),
        )

    async def approval_second(self, approval: Approval, task: Task, who: str) -> None:
        """One person approved a request that needs two: the others who may decide hear."""
        answered = [decision.user_id for decision in approval.decisions if decision.user_id]
        await self.tell(
            Note(
                NotificationKind.APPROVAL_SECOND,
                f"{who} approved “{task.title}”. It needs a second person",
                sentence(approval.action),
                EventTone.WARNING,
                task_id=task.id,
                approval_id=approval.id,
                key=f"approval:{approval.id}:second",
            ),
            deciders(await self.people(), approval.approver, but=answered),
        )

    async def task_failed(self, task: Task, agent: str, reason: str) -> None:
        """The task stopped: at an error, or because something is missing that a person can add."""
        missing = task.stopped is not None
        await self.tell(
            Note(
                NotificationKind.TASK_FAILED,
                f"{agent} needs you for “{task.title}”" if missing else f"{agent} could not finish “{task.title}”",
                sentence(reason) if reason else None,
                EventTone.WARNING if missing else EventTone.FAILURE,
                task_id=task.id,
            ),
            for_failure(await self.people(), task.created_by_id),
        )

    async def integration_attention(
        self, integration_id: UUID, title: str, problem: str, *, day: date, about: str = ""
    ) -> None:
        """A connection stopped working, or an agent cannot watch it: the people who can put it right hear,
        once a day at most. ``about`` tells two troubles with one connection apart."""
        await self.tell(
            Note(
                NotificationKind.INTEGRATION_ATTENTION,
                title,
                sentence(problem),
                EventTone.WARNING,
                integration_id=integration_id,
                key=f"integration:{integration_id}:{about}:{day.isoformat()}",
            ),
            managing(await self.people(), Permission.INTEGRATIONS_MANAGE),
        )

    async def server_attention(self, server_id: UUID, title: str, problem: str, *, day: date) -> None:
        """An MCP server stopped accepting Opsdesk: the people who can put it right hear, once a day at most."""
        await self.tell(
            Note(
                NotificationKind.INTEGRATION_ATTENTION,
                title,
                sentence(problem),
                EventTone.WARNING,
                key=f"mcp:{server_id}:{day.isoformat()}",
            ),
            managing(await self.people(), Permission.INTEGRATIONS_MANAGE),
        )

    async def usage(self, line: str, *, month: date, percent: int, stopped: bool) -> None:
        """A share of the month's actions is used: the people who look after the company's settings hear."""
        await self.tell(
            Note(
                NotificationKind.USAGE,
                line,
                None,
                EventTone.FAILURE if stopped else EventTone.WARNING,
                key=f"usage:{month.isoformat()}:{percent}",
            ),
            managing(await self.people(), Permission.SETTINGS_EDIT),
        )
