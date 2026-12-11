import re
import secrets
from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID
from zoneinfo import available_timezones

import sqlalchemy as sa
import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import check_version, set_rls_context, utcnow
from opsdesk_api.core.errors import ConflictError, ForbiddenError, InvalidError, NotFoundError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.approvals.defaults import DEFAULT_RULES
from opsdesk_api.modules.approvals.enums import Approver, PartyMatch
from opsdesk_api.modules.approvals.models import ApprovalRule
from opsdesk_api.modules.approvals.repository import ApprovalRepository
from opsdesk_api.modules.approvals.rules import party_key
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.models import Membership, User
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.integrations.connectors import unconnected
from opsdesk_api.modules.tasks.models import Schedule
from opsdesk_api.modules.tasks.schedule import next_run, zone_of

from .enums import BillingMode
from .models import Company, CompanySettings, Department
from .repository import CompanyRepository
from .schemas import ApprovalRuleCreate, CompanyUpdate, NotificationSettings, SettingsUpdate

log = structlog.get_logger("opsdesk.companies")
_SLUG_ATTEMPTS = 4
# The department a new company starts with. Renamed, and others added, under Settings, Departments.
FIRST_DEPARTMENT = "General"


def slugify(name: str) -> str:
    """ "Om Sai Hardware Pvt. Ltd." → "om-sai-hardware-pvt-ltd". Names without Latin letters give "company"."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48].strip("-") or "company"


class CompanyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, user: User, name: str) -> tuple[Membership, Company]:
        """Create a company with default settings and make the user its owner."""
        base = slugify(name)
        for attempt in range(_SLUG_ATTEMPTS):
            # Other companies' slugs are invisible to this user, so uniqueness is found out by trying.
            slug = base if attempt == 0 else f"{base}-{secrets.token_hex(2)}"
            company = Company(id=uuid7(), slug=slug, name=name)
            # Rows may only be written for the company in the request context. A new company starts as its own.
            await set_rls_context(self.session, company_id=company.id)
            try:
                async with self.session.begin_nested():
                    self.session.add(company)
                    await self.session.flush()
            except IntegrityError as error:
                if "uq_companies_slug" not in str(error.orig):
                    raise
                continue
            membership = Membership(user_id=user.id, company_id=company.id, role=Role.OWNER)
            settings = CompanySettings(
                company_id=company.id, default_provider=ModelProvider.CLAUDE, billing_mode=BillingMode.MANAGED
            )
            # What the company can connect is listed from the start, not connected. It starts with the
            # approval rules most companies want, to change in Settings, and with one department, because
            # an agent belongs to one: the first agent can then be created at once.
            first = Department(company_id=company.id, name=FIRST_DEPARTMENT, sort_order=0)
            self.session.add_all([membership, settings, first, *unconnected(company.id), *starting_rules(company.id)])
            await self.session.flush()
            log.info("company_created", company_id=str(company.id), user_id=str(user.id))
            return membership, company
        raise ConflictError("Could not find a free address for this company name. Try a different name.")


MAX_RULES = 50


def starting_rules(company_id: UUID) -> list[ApprovalRule]:
    return [
        ApprovalRule(
            company_id=company_id,
            key=rule.key,
            label=rule.label,
            detail=rule.detail,
            enabled=rule.enabled,
            actions=[kind.value for kind in rule.actions],
            threshold_minor=rule.threshold_minor,
            parties=rule.parties,
            sort_order=position,
        )
        for position, rule in enumerate(DEFAULT_RULES)
    ]


def tidy_names(names: Sequence[str]) -> list[str]:
    """The names of a rule's list: single spaces, each once (whatever its capitals), in the order given."""
    seen: dict[str, str] = {}
    for name in names:
        seen.setdefault(party_key(name), " ".join(name.split()))
    return [name for key, name in seen.items() if key]


def check_rule(rule: ApprovalRule) -> None:
    if rule.parties in (PartyMatch.LISTED, PartyMatch.UNLISTED) and not rule.party_names:
        raise InvalidError(f"“{rule.label}” needs at least one name on its list.", field="approvalRules")


def switches(settings: CompanySettings) -> dict[str, bool]:
    """The notification switches as they are stored: every one, under its own name."""
    return NotificationSettings.model_validate(settings.notifications).model_dump()


def rule_facts(rule: ApprovalRule) -> dict[str, Any]:
    """A rule as the audit log keeps it."""
    return {
        "label": rule.label,
        "enabled": rule.enabled,
        "actions": list(rule.actions),
        "thresholdMinor": rule.threshold_minor,
        "parties": PartyMatch(rule.parties).value,
        "partyNames": list(rule.party_names),
        "approver": Approver(rule.approver).value,
        "approvalsNeeded": rule.approvals_needed,
    }


def settings_facts(settings: CompanySettings, rules: Iterable[ApprovalRule]) -> dict[str, Any]:
    """The settings as the audit log compares them before and after an edit."""
    return {
        "statusLabels": dict(settings.status_labels),
        "notifications": NotificationSettings.model_validate(settings.notifications).model_dump(by_alias=True),
        "defaultProvider": settings.default_provider.value,
        "enabledProviders": dict(settings.enabled_providers),
        "billingMode": settings.billing_mode.value,
        "fileRetentionDays": settings.file_retention_days,
        "approvalRules": {rule.key: rule_facts(rule) for rule in rules},
    }


def changed(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Only what differs, each with what it was and what it is. Goes one level into groups of values."""
    out: dict[str, Any] = {}
    for key, new in after.items():
        old = before.get(key)
        if old == new:
            continue
        if isinstance(old, dict) and isinstance(new, dict):
            for name in new.keys() | old.keys():
                if old.get(name) != new.get(name):
                    out[f"{key}.{name}"] = {"before": old.get(name), "after": new.get(name)}
        else:
            out[key] = {"before": old, "after": new}
    return out


PROVIDER_NAME = {ModelProvider.CLAUDE: "Claude", ModelProvider.OPENAI: "OpenAI", ModelProvider.GEMINI: "Gemini"}


class DepartmentInUseError(ConflictError):
    code = "department-in-use"

    def __init__(self, name: str, agents: int) -> None:
        who = "1 agent is" if agents == 1 else f"{agents} agents are"
        super().__init__(f"{who} in {name}. Move them to another department first.", agents=agents)


class WorkspaceService:
    """Editing a company's profile, departments and settings. Callers have checked ``settings.edit``."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.companies = CompanyRepository(session)
        self.journal = Journal(session, context)

    async def _note(
        self, message: str, topic: str, entity_id: UUID | None = None, data: dict[str, Any] | None = None
    ) -> None:
        await self.journal.record(
            ActivityType.SYSTEM, f"{self.journal.who} {message}", topic=topic, entity_id=entity_id, data=data
        )

    # Profile

    async def update_company(self, data: CompanyUpdate) -> Company:
        company = await self.companies.lock(self.company_id)
        if company is None:  # pragma: no cover (the membership check passed)
            raise NotFoundError("This company does not exist.")
        check_version(company, data.version, "The company profile")
        if data.timezone is not None and data.timezone not in available_timezones():
            raise InvalidError('Choose a time zone from the list, such as "Asia/Kolkata".', field="timezone")
        moved = data.timezone is not None and data.timezone != company.timezone
        for name in ("name", "industry", "location", "timezone"):
            value = getattr(data, name)
            if value is not None:
                setattr(company, name, value)
        if moved:
            await self._move_schedules(company.timezone)
        await self._note("changed the company profile", "company.updated", company.id)
        return company

    async def _move_schedules(self, timezone: str) -> None:
        """A repeating task runs at a clock time where the company is: 09:00 stays 09:00 in the new zone."""
        zone, now = zone_of(timezone), utcnow()
        query = sa.select(Schedule).where(Schedule.company_id == self.company_id).with_for_update()
        for schedule in (await self.session.scalars(query)).all():
            schedule.next_run_at = next_run(
                schedule.repeat_every,
                schedule.time_of_day,
                weekday=schedule.weekday,
                month_day=schedule.month_day,
                zone=zone,
                after=now,
            )

    # Departments

    async def _check_department_name(self, name: str, except_id: UUID | None = None) -> None:
        if await self.companies.department_name_taken(self.company_id, name, except_id=except_id):
            raise InvalidError(f"There is already a department called {name}.", field="name")

    async def _department(self, department_id: UUID) -> Department:
        department = await self.companies.get_department(self.company_id, department_id)
        if department is None:
            raise NotFoundError("This department does not exist.")
        return department

    async def add_department(self, name: str) -> Department:
        await self._check_department_name(name)
        department = await self.companies.add(
            Department(
                company_id=self.company_id,
                name=name,
                sort_order=await self.companies.next_department_order(self.company_id),
            )
        )
        await self._note(f"added the {name} department", "department.created", department.id)
        return department

    async def rename_department(self, department_id: UUID, name: str) -> Department:
        department = await self._department(department_id)
        if name != department.name:
            await self._check_department_name(name, except_id=department.id)
            await self._note(f"renamed the {department.name} department to {name}", "department.updated", department.id)
            department.name = name
            await self.session.flush()
        return department

    async def remove_department(self, department_id: UUID) -> None:
        department = await self._department(department_id)
        count = sa.select(sa.func.count()).select_from(Agent)
        agents = await self.session.scalar(
            count.where(Agent.company_id == self.company_id, Agent.department_id == department.id)
        )
        if agents:
            raise DepartmentInUseError(department.name, agents)
        await self._note(f"removed the {department.name} department", "department.deleted", department.id)
        await self.companies.delete(department)

    # Settings

    async def update_settings(self, data: SettingsUpdate) -> tuple[CompanySettings, list[ApprovalRule]]:
        settings = await self.companies.lock_settings(self.company_id)
        if settings is None:  # pragma: no cover (created together with the company)
            raise NotFoundError("This company has no settings.")
        check_version(settings, data.version, "The settings")
        approvals = ApprovalRepository(self.session)
        rules = {rule.id: rule for rule in await approvals.list_rules(self.company_id)}
        before = settings_facts(settings, rules.values())

        if data.billing_mode is not None and data.billing_mode is not settings.billing_mode:
            if not self.context.can(Permission.BILLING_MANAGE):
                raise ForbiddenError(
                    "Only an owner can change how AI usage is billed.", permission=Permission.BILLING_MANAGE.value
                )
            settings.billing_mode = data.billing_mode

        # JSONB values are replaced whole: an edit in place would not be saved.
        if data.status_labels is not None:
            settings.status_labels = settings.status_labels | {
                status.value: label for status, label in data.status_labels.items()
            }
        if data.notifications is not None:
            # Read through the schema first: a company loaded from a seed file has these under the names
            # the API gives them, and a switch saved beside such a name would never be read.
            settings.notifications = switches(settings) | data.notifications.model_dump(exclude_none=True)

        if "file_retention_days" in data.model_fields_set:
            settings.file_retention_days = data.file_retention_days

        default = data.default_provider or settings.default_provider
        enabled = {
            provider: bool(settings.enabled_providers.get(provider, provider is settings.default_provider))
            for provider in ModelProvider
        } | (data.enabled_providers or {})
        if not enabled[default]:
            name = PROVIDER_NAME[default]
            if data.default_provider is not None:
                raise InvalidError(f"Switch {name} on before making it the default.", field="defaultProvider")
            raise InvalidError(
                f"{name} is the default provider. Choose another default before switching it off.",
                field="enabledProviders",
            )
        settings.default_provider = default
        settings.enabled_providers = {provider.value: on for provider, on in enabled.items()}

        for change in data.approval_rules or []:
            rule = rules.get(change.id)
            if rule is None:
                raise InvalidError(
                    "One of the approval rules no longer exists. Reload and try again.", field="approvalRules"
                )
            sent = change.model_fields_set
            for name in ("label", "detail", "enabled", "parties", "approver", "approvals_needed"):
                if getattr(change, name) is not None:
                    setattr(rule, name, getattr(change, name))
            if change.actions is not None:
                rule.actions = sorted({kind.value for kind in change.actions})
            if "threshold_minor" in sent:
                rule.threshold_minor = change.threshold_minor
            if change.party_names is not None:
                rule.party_names = tidy_names(change.party_names)
            check_rule(rule)

        after = settings_facts(settings, rules.values())
        await self._note("changed the workspace settings", "settings.updated", self.company_id, changed(before, after))
        return settings, list(rules.values())

    async def _settings_for_rules(self, version: int) -> tuple[CompanySettings, list[ApprovalRule]]:
        settings = await self.companies.lock_settings(self.company_id)
        if settings is None:  # pragma: no cover (created together with the company)
            raise NotFoundError("This company has no settings.")
        check_version(settings, version, "The settings")
        return settings, list(await ApprovalRepository(self.session).list_rules(self.company_id))

    async def add_rule(self, data: ApprovalRuleCreate) -> tuple[CompanySettings, list[ApprovalRule]]:
        """A rule of the company's own. It counts for the settings' version like every edit of them."""
        settings, rules = await self._settings_for_rules(data.version)
        if len(rules) >= MAX_RULES:
            raise InvalidError(f"A company has {MAX_RULES} approval rules at most. Remove one first.", field="label")
        rule = ApprovalRule(
            id=uuid7(),
            company_id=self.company_id,
            key=f"custom-{secrets.token_hex(6)}",
            label=data.label,
            detail=data.detail,
            enabled=data.enabled,
            actions=sorted({kind.value for kind in data.actions}),
            threshold_minor=data.threshold_minor,
            parties=data.parties,
            party_names=tidy_names(data.party_names),
            approver=data.approver,
            approvals_needed=data.approvals_needed,
            sort_order=max((one.sort_order for one in rules), default=-1) + 1,
        )
        check_rule(rule)
        self.session.add(rule)
        await self.session.flush()
        await self._note(
            f"added the approval rule “{rule.label}”", "settings.updated", self.company_id, {"added": rule_facts(rule)}
        )
        return settings, [*rules, rule]

    async def remove_rule(self, rule_id: UUID, version: int) -> tuple[CompanySettings, list[ApprovalRule]]:
        settings, rules = await self._settings_for_rules(version)
        rule = next((one for one in rules if one.id == rule_id), None)
        if rule is None:
            raise NotFoundError("This approval rule does not exist.")
        await self._note(
            f"removed the approval rule “{rule.label}”",
            "settings.updated",
            self.company_id,
            {"removed": rule_facts(rule)},
        )
        await self.session.delete(rule)
        await self.session.flush()
        return settings, [one for one in rules if one.id != rule_id]
