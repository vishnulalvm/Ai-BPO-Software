from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, CurrentUser, SessionDep, require
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.approvals.models import ApprovalRule
from opsdesk_api.modules.approvals.repository import ApprovalRepository
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.identity.router import membership_out
from opsdesk_api.modules.identity.schemas import MembershipOut
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply
from opsdesk_api.modules.tasks.enums import DEFAULT_STATUS_LABELS, TaskStatus

from .closing import delete_company
from .models import Company, CompanySettings
from .repository import CompanyRepository
from .schemas import (
    ApprovalRuleCreate,
    ApprovalRuleOut,
    CompanyCreate,
    CompanyDelete,
    CompanyDetail,
    CompanyOut,
    CompanyUpdate,
    DepartmentIn,
    DepartmentOut,
    SettingsOut,
    SettingsUpdate,
)
from .service import CompanyService, WorkspaceService

router = APIRouter(tags=["companies"])

EditsSettings = Annotated[CompanyContext, Depends(require(Permission.SETTINGS_EDIT))]
DeletesCompany = Annotated[CompanyContext, Depends(require(Permission.COMPANY_DELETE))]


async def company_detail(session: SessionDep, company: Company) -> CompanyDetail:
    departments = await CompanyRepository(session).list_departments(company.id)
    return CompanyDetail(
        **CompanyOut.model_validate(company).model_dump(),
        departments=[DepartmentOut.model_validate(department) for department in departments],
        version=company.version,
    )


def settings_out(settings: CompanySettings, rules: Sequence[ApprovalRule]) -> SettingsOut:
    return SettingsOut(
        # Every status has a label, even one added after the company saved its wording.
        status_labels={
            status: settings.status_labels.get(status, DEFAULT_STATUS_LABELS[status]) for status in TaskStatus
        },
        approval_rules=[ApprovalRuleOut.model_validate(rule) for rule in rules],
        notifications=settings.notifications,
        default_provider=settings.default_provider,
        # The default provider is on unless the company switched it off.
        enabled_providers={
            provider: bool(settings.enabled_providers.get(provider, provider is settings.default_provider))
            for provider in ModelProvider
        },
        billing_mode=settings.billing_mode,
        monthly_action_limit=settings.monthly_action_limit,
        file_retention_days=settings.file_retention_days,
        hierarchy=settings.hierarchy,
        version=settings.version,
    )


@router.post("/companies", status_code=status.HTTP_201_CREATED)
async def create_company(body: CompanyCreate, user: CurrentUser, session: SessionDep) -> MembershipOut:
    """Create a company. The signed-in user becomes its owner."""
    membership, company = await CompanyService(session).create(user, body.name)
    return membership_out(membership, company)


@router.get("/company")
async def get_company(context: CompanyContextDep, session: SessionDep) -> CompanyDetail:
    """The company named by the X-Company-ID header, with its departments."""
    companies = CompanyRepository(session)
    company = await companies.get(context.company_id)
    if company is None:  # the membership check passed, so this cannot happen short of a race with deletion
        raise NotFoundError("This company does not exist.")
    return await company_detail(session, company)


@router.patch("/company")
async def update_company(body: CompanyUpdate, context: EditsSettings, session: SessionDep) -> CompanyDetail:
    """Change the company profile. 409 `stale-version` when someone saved an edit after `version` was read."""
    return await company_detail(session, await WorkspaceService(session, context).update_company(body))


@router.post("/company/delete", status_code=status.HTTP_204_NO_CONTENT)
async def remove_company(
    body: CompanyDelete, context: DeletesCompany, session: SessionDep, request: Request
) -> Response:
    """Delete the company and everything it owns: tasks, chats, agents, files, connections, the audit log.
    Owners only, and it cannot be undone. `name` is the company's name, typed by the person: 422 when it is
    another. 503 when the files could not be removed from storage: nothing was deleted then."""
    await delete_company(
        session,
        context,
        typed=body.name,
        storage=request.app.state.storage,
        connections=request.app.state.connections,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/departments", status_code=status.HTTP_201_CREATED)
async def add_department(body: DepartmentIn, context: EditsSettings, session: SessionDep) -> DepartmentOut:
    department = await WorkspaceService(session, context).add_department(body.name)
    return DepartmentOut.model_validate(department)


@router.patch("/departments/{department_id}")
async def rename_department(
    department_id: UUID, body: DepartmentIn, context: EditsSettings, session: SessionDep
) -> DepartmentOut:
    department = await WorkspaceService(session, context).rename_department(department_id, body.name)
    return DepartmentOut.model_validate(department)


@router.delete("/departments/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_department(department_id: UUID, context: EditsSettings, session: SessionDep) -> Response:
    """Remove a department. 409 `department-in-use` while agents are in it."""
    await WorkspaceService(session, context).remove_department(department_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/settings")
async def get_settings(context: CompanyContextDep, session: SessionDep) -> SettingsOut:
    """How the company has set up the workspace: status wording, approval rules, notifications, AI providers."""
    settings = await CompanyRepository(session).get_settings(context.company_id)
    if settings is None:  # created together with the company
        raise NotFoundError("This company has no settings.")
    return settings_out(settings, await ApprovalRepository(session).list_rules(context.company_id))


@router.patch("/settings")
async def update_settings(body: SettingsUpdate, context: EditsSettings, session: SessionDep) -> SettingsOut:
    """Change what is sent: a status label, a notification switch, a provider, an approval rule.

    409 `stale-version` when someone saved an edit after `version` was read. The billing mode needs
    `billing.manage`.
    """
    settings, rules = await WorkspaceService(session, context).update_settings(body)
    return settings_out(settings, rules)


@router.post("/settings/approval-rules", status_code=status.HTTP_201_CREATED, response_model=SettingsOut)
async def add_approval_rule(
    body: ApprovalRuleCreate, context: EditsSettings, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Add an approval rule of the company's own. Answers with the settings as they now are.

    409 `stale-version` when someone saved an edit of the settings after `version` was read.
    """

    async def work() -> SettingsOut:
        settings, rules = await WorkspaceService(session, context).add_rule(body)
        return settings_out(settings, rules)

    return await idempotency.run(work, status_code=status.HTTP_201_CREATED)


@router.delete("/settings/approval-rules/{rule_id}")
async def remove_approval_rule(
    rule_id: UUID,
    context: EditsSettings,
    session: SessionDep,
    version: Annotated[int, Query(description="The settings' version, as for every edit of them.")],
) -> SettingsOut:
    """Remove an approval rule. Requests it made stay as they are. Answers with the settings as they now are."""
    settings, rules = await WorkspaceService(session, context).remove_rule(rule_id, version)
    return settings_out(settings, rules)
