"""Loads the demo company into the database.

The data comes from ``northstar.json`` (see ``schema.py``). Three things change on the way in:

- **Ids.** The file uses the prototype's readable ids ("accounts", "ACC-7842"). Rows get UUIDv7 primary keys;
  the readable id is kept where people see it (``tasks.ref``, ``approvals.ref``, ``companies.slug``).
- **Time.** Timestamps are moved so the file's anchor becomes "now": the demo always reads as today.
- **Money.** Rupees become paise.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from importlib import resources
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.models import (
    ActivityEvent,
    Agent,
    AgentTool,
    Approval,
    ApprovalDecision,
    ApprovalRule,
    Company,
    CompanySettings,
    Department,
    Integration,
    Membership,
    Task,
    TaskEvent,
    TaskSignal,
    TaskStep,
    UsageRecord,
    User,
)
from opsdesk_api.modules.approvals.enums import ApprovalStatus
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.companies.schemas import NotificationSettings
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.repository import UserRepository
from opsdesk_api.modules.tasks.enums import TERMINAL_STATUSES, TaskStatus
from opsdesk_api.modules.usage.enums import UsageKind

from .schema import SeedFile, SeedTask

PAISE_PER_RUPEE = 100


def shares(total: int, weights: list[int]) -> list[int]:
    """``total`` split in proportion to the weights. The parts are whole numbers and add up to it exactly."""
    whole = sum(weights)
    parts = [total * weight // whole for weight in weights]
    parts[-1] += total - sum(parts)
    return parts


_DATE_TOKEN = re.compile(r"\{\{date:([^}]+)\}\}")


class SeedError(Exception):
    """The seed file is inconsistent. Nothing was written."""


@dataclass(frozen=True)
class SeedResult:
    company_id: UUID
    counts: dict[str, int]  # rows inserted per table


def load_seed_file() -> SeedFile:
    text = resources.files(__package__).joinpath("northstar.json").read_text(encoding="utf-8")
    return SeedFile.model_validate_json(text)


async def seed_demo_company(
    session: AsyncSession, seed: SeedFile | None = None, *, now: datetime | None = None, reset: bool = False
) -> SeedResult | None:
    """Insert the demo company. Returns None when it is already there and ``reset`` is false.

    With ``reset`` the existing demo company and everything it owns are deleted first.
    The caller commits.
    """
    seed = seed or load_seed_file()
    _check(seed)

    existing = await CompanyRepository(session).get_by_slug(seed.company.id)
    if existing is not None:
        if not reset:
            return None
        await session.delete(existing)  # the database cascades to every table the company owns
        await session.flush()

    return await _Loader(session, seed, now or utcnow()).run()


async def remove_demo_company(session: AsyncSession, seed: SeedFile | None = None) -> bool:
    """Delete the demo company and everything it owns. False when it is not loaded. The caller commits.

    Its owner goes too, unless a person signed in as them or they are in another company: a user row is not
    the demo company's own.
    """
    seed = seed or load_seed_file()
    company = await CompanyRepository(session).get_by_slug(seed.company.id)
    if company is None:
        return False
    await session.delete(company)  # the database cascades to every table the company owns
    await session.flush()
    users = UserRepository(session)
    user = await users.get_by_email(seed.company.user.email.lower())
    if user is not None and user.external_auth_id is None and not await users.list_memberships(user.id):
        await session.delete(user)
        await session.flush()
    return True


async def grant_demo_access(session: AsyncSession, email: str, seed: SeedFile | None = None) -> bool:
    """Make the person with this email an owner of the demo company. False when the company is not loaded.

    The user row is created when missing, without a sign-in identity: it is linked the first time someone
    signs in with this address (verified by the identity provider).
    """
    seed = seed or load_seed_file()
    company = await CompanyRepository(session).get_by_slug(seed.company.id)
    if company is None:
        return False
    email = email.strip().lower()
    users = UserRepository(session)
    user = await users.get_by_email(email)
    if user is None:
        user = await users.add(User(email=email, name=email.partition("@")[0]))
    membership = await users.get_membership(user.id, company.id)
    if membership is None:
        await users.add(Membership(user_id=user.id, company_id=company.id, role=Role.OWNER, title="Owner"))
    else:
        membership.role = Role.OWNER
        await session.flush()
    return True


def _check(seed: SeedFile) -> None:
    """Rules the demo data must keep. Foreign keys cannot express them, so they are checked before any insert."""
    tasks = {task.id: task for task in seed.tasks}
    agents = {agent.id for agent in seed.agents}
    departments = {department.id for department in seed.company.departments}
    integrations = {integration.id for integration in seed.integrations}

    def known(kind: str, value: str | None, valid: Mapping[str, Any] | set[str], where: str) -> None:
        if value is not None and value not in valid:
            raise SeedError(f"{where} refers to {kind} {value!r}, which is not in the seed")

    for agent in seed.agents:
        known("department", agent.department_id, departments, f"Agent {agent.id}")
        for tool in agent.tools:
            known("integration", tool, integrations, f"Agent {agent.id}")
    for task in seed.tasks:
        known("agent", task.agent_id, agents, f"Task {task.id}")
    for event in seed.activity:
        known("agent", event.agent_id, agents, f"Activity {event.id}")
        known("task", event.task_id, tasks, f"Activity {event.id}")
    for row in seed.usage.by_agent:
        known("agent", row.agent_id, agents, "Usage")
    for approval in seed.approvals:
        known("task", approval.task_id, tasks, f"Approval {approval.id}")
        known("agent", approval.agent_id, agents, f"Approval {approval.id}")
        if (
            approval.status is ApprovalStatus.PENDING
            and tasks[approval.task_id].status is not TaskStatus.WAITING_APPROVAL
        ):
            raise SeedError(
                f"Approval {approval.id} is pending, but task {approval.task_id} is not waiting for approval"
            )

    metered = sum(row.actions for row in seed.usage.by_agent)
    if metered != seed.usage.actions_used:
        raise SeedError(f"Usage by agent adds up to {metered}, but actionsUsed is {seed.usage.actions_used}")


class _Loader:
    def __init__(self, session: AsyncSession, seed: SeedFile, now: datetime) -> None:
        self.session = session
        self.seed = seed
        self.now = now
        self.shift = now - seed.anchor
        self.timezone = ZoneInfo(seed.company.timezone.split()[0])  # "Asia/Kolkata (IST)" → "Asia/Kolkata"
        self.counts: dict[str, int] = {}

    def at(self, moment: datetime) -> datetime:
        return moment + self.shift

    def maybe_at(self, moment: datetime | None) -> datetime | None:
        return None if moment is None else self.at(moment)

    async def insert(self, rows: list[Any]) -> None:
        """Flush one group of rows. Groups go in foreign-key order: parents before children."""
        self.session.add_all(rows)
        await self.session.flush()
        for row in rows:
            name = row.__tablename__
            self.counts[name] = self.counts.get(name, 0) + 1

    async def run(self) -> SeedResult:
        seed = self.seed
        company = Company(
            id=uuid7(),
            slug=seed.company.id,
            name=seed.company.name,
            industry=seed.company.industry,
            location=seed.company.location,
            timezone=self.timezone.key,
            currency=seed.company.currency,
        )
        cid = company.id
        await self.insert([company])

        user = await self.demo_user()
        departments = {
            d.id: Department(id=uuid7(), company_id=cid, name=d.name, sort_order=i)
            for i, d in enumerate(seed.company.departments)
        }
        integrations = {
            i.id: Integration(
                id=uuid7(),
                company_id=cid,
                kind=i.kind,
                name=i.name,
                description=i.description,
                status=i.status,
                account=i.account,
                last_sync_at=self.maybe_at(i.last_sync_at),
                note=i.note,
                permissions=i.permissions,
            )
            for i in seed.integrations
        }
        settings = CompanySettings(
            company_id=cid,
            status_labels={status.value: label for status, label in seed.settings.status_labels.items()},
            notifications=NotificationSettings.model_validate(seed.settings.notifications).model_dump(),
            default_provider=seed.settings.default_provider,
            enabled_providers={provider.value: on for provider, on in seed.settings.enabled_providers.items()},
            billing_mode=seed.settings.billing_mode,
            # The demo company's plan: agents go on above what it includes.
            plan_name="Growth",
            monthly_action_limit=seed.usage.actions_limit,
        )
        rules = [
            ApprovalRule(
                company_id=cid,
                key=rule.id.removeprefix("rule-"),
                label=rule.label,
                detail=rule.detail,
                enabled=rule.enabled,
                threshold_minor=None if rule.threshold is None else rule.threshold * PAISE_PER_RUPEE,
                actions=[kind.value for kind in rule.actions],
                parties=rule.parties,
                party_names=rule.party_names,
                approver=rule.approver,
                approvals_needed=rule.approvals_needed,
                sort_order=i,
            )
            for i, rule in enumerate(seed.settings.approval_rules)
        ]
        membership = Membership(user_id=user.id, company_id=cid, role=Role.OWNER, title=seed.company.user.role)
        await self.insert([*departments.values(), *integrations.values(), settings, *rules, membership])

        prefixes = self.task_prefixes()
        agents = {
            a.id: Agent(
                id=uuid7(),
                company_id=cid,
                department_id=departments[a.department_id].id,
                name=a.name,
                description=a.description,
                purpose=a.purpose,
                icon=a.icon,
                hue=a.hue,
                enabled=a.enabled,
                paused=a.paused,
                provider=a.provider,
                approval_policy=a.approval_policy,
                task_prefix=prefixes.get(a.id, a.id[:3].upper()),
                sort_order=i,
                last_activity_at=self.at(a.last_activity_at),
            )
            for i, a in enumerate(seed.agents)
        }
        await self.insert(list(agents.values()))
        await self.insert(
            [
                AgentTool(company_id=cid, agent_id=agents[a.id].id, integration_id=integrations[tool].id)
                for a in seed.agents
                for tool in dict.fromkeys(a.tools)
            ]
        )

        tasks = {t.id: self.task(cid, agents[t.agent_id].id, t) for t in seed.tasks}
        await self.insert(list(tasks.values()))
        # Queued means "starts when the agent is free": the workflow engine picks these up. Tasks that are
        # shown as under way stay as they are drawn until someone acts on them.
        await self.insert(
            [TaskSignal(company_id=cid, task_id=task.id) for task in tasks.values() if task.status is TaskStatus.QUEUED]
        )
        children: list[Any] = []
        for t in seed.tasks:
            task_id = tasks[t.id].id
            children += [
                TaskStep(
                    company_id=cid,
                    task_id=task_id,
                    position=i,
                    label=s.label,
                    detail=s.detail,
                    state=s.state,
                    at=self.maybe_at(s.at),
                )
                for i, s in enumerate(t.steps)
            ]
            children += [
                TaskEvent(company_id=cid, task_id=task_id, at=self.at(e.at), message=e.message, tone=e.tone)
                for e in t.log
            ]
        children += [
            Approval(
                company_id=cid,
                ref=a.id,
                task_id=tasks[a.task_id].id,
                agent_id=agents[a.agent_id].id,
                action=a.action,
                reason=a.reason,
                reasons=[a.reason],
                amount_minor=None if a.amount is None else a.amount * PAISE_PER_RUPEE,
                status=a.status,
                requested_at=self.at(a.requested_at),
                decided_at=self.maybe_at(a.decided_at),
                decided_by=None if a.decided_at is None else user.id,
                comment=a.comment,
                decisions=[]
                if a.decided_at is None
                else [
                    ApprovalDecision(
                        company_id=cid,
                        user_id=user.id,
                        name=user.name or user.email,
                        approved=a.status is ApprovalStatus.APPROVED,
                        comment=a.comment,
                        decided_at=self.at(a.decided_at),
                    )
                ],
            )
            for a in seed.approvals
        ]
        children += [
            ActivityEvent(
                company_id=cid,
                at=self.at(e.at),
                type=e.type,
                agent_id=agents[e.agent_id].id if e.agent_id else None,
                task_id=tasks[e.task_id].id if e.task_id else None,
                message=e.message,
                outcome=e.outcome,
            )
            for e in seed.activity
        ]
        children += self.usage(cid, agents)
        await self.insert(children)
        return SeedResult(company_id=cid, counts=dict(sorted(self.counts.items())))

    async def demo_user(self) -> User:
        """Users are not owned by a company, so a reset keeps the user. Reuse it when it exists, under the
        name the demo data gives it: a development sign-in may have called it something else."""
        users = UserRepository(self.session)
        user = await users.get_by_email(self.seed.company.user.email)
        if user is None:
            user = User(id=uuid7(), email=self.seed.company.user.email.lower(), name=self.seed.company.user.name)
            await self.insert([user])
        elif user.name != self.seed.company.user.name:
            user.name = self.seed.company.user.name
            await self.session.flush()
        return user

    def task_prefixes(self) -> dict[str, str]:
        """ "ACC" for the agent whose tasks are ACC-7842, ACC-7839, …"""
        prefixes: dict[str, str] = {}
        for task in self.seed.tasks:
            prefix = task.id.partition("-")[0]
            if prefixes.setdefault(task.agent_id, prefix) != prefix:
                raise SeedError(f"Tasks of agent {task.agent_id} use more than one prefix")
        return prefixes

    def task(self, company_id: UUID, agent_id: UUID, t: SeedTask) -> Task:
        updated_at = self.at(t.updated_at)
        return Task(
            id=uuid7(),
            company_id=company_id,
            ref=t.id,
            agent_id=agent_id,
            title=t.title,
            description=t.description,
            category=t.category,
            status=t.status,
            priority=t.priority,
            progress=t.progress,
            eta_minutes=t.eta_minutes,
            source=t.source,
            fields=[self.field(field) for field in t.fields],
            validation=t.validation,
            output=t.output,
            failure=t.failure,
            created_at=self.at(t.created_at),
            updated_at=updated_at,
            finished_at=updated_at if t.status in TERMINAL_STATUSES else None,
        )

    def field(self, field: dict[str, Any]) -> dict[str, Any]:
        """Replace ``{{date:<ISO time>}}`` in the value with the shifted date, written like "5 Dec"."""

        def render(match: re.Match[str]) -> str:
            local = self.at(datetime.fromisoformat(match.group(1))).astimezone(self.timezone)
            return f"{local.day} {local:%b}"

        value = field.get("value")
        return {**field, "value": _DATE_TOKEN.sub(render, value)} if isinstance(value, str) else field

    def usage(self, company_id: UUID, agents: Mapping[str, Agent]) -> list[UsageRecord]:
        """One summary row per agent for the current month. The total cost is split in proportion to actions."""
        usage = self.seed.usage
        total_cost = usage.cost * PAISE_PER_RUPEE
        costs = [total_cost * row.actions // usage.actions_used if usage.actions_used else 0 for row in usage.by_agent]
        if costs:
            costs[0] += total_cost - sum(costs)  # rounding remainder, so the rows add up to the total exactly
        # Spread over the days of the month so far, never into the previous month: the usage screen shows
        # the current month, a day at a time. Earlier days get a little less, as in a month that grows.
        month_start = self.now.astimezone(self.timezone).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        latest = max(self.now - timedelta(minutes=1), month_start)
        days = (latest - month_start).days + 1
        weights = [10 + day + (3 if day % 7 in (1, 2) else 0) for day in range(days)]
        records: list[UsageRecord] = []
        for row, cost in zip(usage.by_agent, costs, strict=True):
            for share_of_actions, share_of_cost, day in zip(
                shares(row.actions, weights), shares(cost, weights), range(days), strict=True
            ):
                if share_of_actions or share_of_cost:
                    records.append(
                        UsageRecord(
                            company_id=company_id,
                            kind=UsageKind.SUMMARY,
                            agent_id=agents[row.agent_id].id,
                            actions=share_of_actions,
                            cost_minor=share_of_cost,
                            at=latest - timedelta(days=days - 1 - day),
                        )
                    )
        return records
