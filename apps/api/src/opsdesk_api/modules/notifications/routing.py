"""Who is told what, and how. Pure: no database, no clock.

``Notifier`` reads the company's people and their choices and asks here. Change a rule here together with
the sentence under it in Settings → Notifications (``GROUP_WORDS`` in ``apps/web/src/lib/notifications.ts``).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from opsdesk_api.modules.approvals.enums import Approver
from opsdesk_api.modules.approvals.rules import ROLE_OF
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.permissions import ROLE_RANK, Permission, can

from .enums import Channel, Group, NotificationKind

# What a kind of news is switched on and off with. A workflow's own notification step is not here: it goes
# the way the step says.
GROUP_OF: dict[NotificationKind, Group | None] = {
    NotificationKind.APPROVAL_REQUESTED: Group.APPROVALS,
    NotificationKind.APPROVAL_REMINDER: Group.APPROVALS,
    NotificationKind.APPROVAL_ESCALATED: Group.APPROVALS,
    NotificationKind.APPROVAL_SECOND: Group.APPROVALS,
    NotificationKind.TASK_FAILED: Group.FAILURES,
    NotificationKind.INTEGRATION_ATTENTION: Group.INTEGRATION_ALERTS,
    NotificationKind.USAGE: Group.USAGE,
    NotificationKind.STEP: None,
}

# Whether a kind of news goes out by email for people who have not chosen, where the company has not said.
# The same values as ``companies.schemas.NotificationSettings``.
EMAIL_BY_DEFAULT: dict[Group, bool] = {
    Group.APPROVALS: True,
    Group.FAILURES: True,
    Group.INTEGRATION_ALERTS: True,
    Group.USAGE: True,
    Group.DAILY_DIGEST: False,
}

# The builder's choices for whom a notification step tells. The web app has the same words
# (``NODE_SPECS.notification`` in ``apps/web/src/lib/workflow.ts``): change both.
TO_STARTER = "Whoever started the task"
TO_ROLES: dict[str, frozenset[Role]] = {
    "Managers, admins and owners": frozenset({Role.MANAGER, Role.ADMIN, Role.OWNER}),
    "Admins and owners": frozenset({Role.ADMIN, Role.OWNER}),
    "Owners": frozenset({Role.OWNER}),
    "Everyone in the company": frozenset(Role),
}


@dataclass(frozen=True)
class Person:
    """A member of the company, as far as telling them goes."""

    user_id: UUID
    role: Role
    name: str
    email: str
    # The job title on the membership, such as "Operations manager".
    title: str = ""

    def can(self, permission: Permission) -> bool:
        return can(self.role, permission)


Choices = Mapping[tuple[Group, Channel], bool]


def wants(group: Group, channel: Channel, chosen: Choices, defaults: Mapping[str, bool]) -> bool:
    """Whether a person gets this kind of news this way: what they chose, else the company's default.

    The company's switches are about email. In Opsdesk itself everything is on until the person switches it
    off. The day's summary is an email and nothing else.
    """
    if group is Group.DAILY_DIGEST and channel is Channel.APP:
        return False
    if (group, channel) in chosen:
        return chosen[group, channel]
    if channel is Channel.APP:
        return True
    return bool(defaults.get(group.value, EMAIL_BY_DEFAULT[group]))


def offered(role: Role) -> list[Group]:
    """The kinds of news a person with this role can get at all: the rows they are shown in Settings."""
    groups = []
    if can(role, Permission.APPROVALS_DECIDE):
        groups.append(Group.APPROVALS)
    if can(role, Permission.TASKS_CREATE):
        groups.append(Group.FAILURES)
    if can(role, Permission.INTEGRATIONS_MANAGE):
        groups.append(Group.INTEGRATION_ALERTS)
    if can(role, Permission.SETTINGS_EDIT):
        groups.append(Group.USAGE)
    groups.append(Group.DAILY_DIGEST)
    return groups


def deciders(people: Iterable[Person], approver: Approver, *, but: Iterable[UUID] = ()) -> list[Person]:
    """Who may decide a request that names this approver: that role and every role above it. ``but``:
    people who have answered already."""
    least, answered = ROLE_RANK[ROLE_OF[approver]], set(but)
    return [person for person in people if ROLE_RANK[person.role] >= least and person.user_id not in answered]


def for_failure(people: Iterable[Person], starter: UUID | None) -> list[Person]:
    """Who hears that a task failed: the person who started it, and everyone who looks after the work
    (managers, admins and owners)."""
    return [
        person for person in people if person.user_id == starter or ROLE_RANK[person.role] >= ROLE_RANK[Role.MANAGER]
    ]


def managing(people: Iterable[Person], permission: Permission) -> list[Person]:
    """Who can do something about it: a connection that needs attention, a month that is used up."""
    return [person for person in people if person.can(permission)]


def _same(one: str, other: str) -> bool:
    return " ".join(one.split()).casefold() == " ".join(other.split()).casefold()


def for_starter(to: str) -> bool:
    """Whether a notification step's "Who to tell" is the first choice, or nothing."""
    return not to.strip() or _same(to, TO_STARTER)


def named(to: str, people: Sequence[Person], starter: UUID | None) -> list[Person]:
    """Whom a notification step tells. ``to`` is one of the builder's choices; a workflow saved before
    there were choices names a job title, a person or an email address. A name nobody has means the first
    choice: whoever started the task. A task no person started (a schedule, an email) then tells nobody.
    """
    roles = next((roles for words, roles in TO_ROLES.items() if _same(words, to)), None)
    if roles is not None:
        return [person for person in people if person.role in roles]
    if not for_starter(to):
        called = [
            person for person in people if _same(person.title, to) or _same(person.name, to) or _same(person.email, to)
        ]
        if called:
            return called
    return [person for person in people if person.user_id == starter]
