from fastapi import APIRouter, status

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, CurrentUser, SessionDep
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.approvals.repository import ApprovalRepository
from opsdesk_api.modules.identity.router import membership_out
from opsdesk_api.modules.identity.schemas import MembershipOut
from opsdesk_api.modules.tasks.enums import DEFAULT_STATUS_LABELS, TaskStatus

from .repository import CompanyRepository
from .schemas import ApprovalRuleOut, CompanyCreate, CompanyDetail, CompanyOut, DepartmentOut, SettingsOut
from .service import CompanyService

router = APIRouter(tags=["companies"])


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
    departments = await companies.list_departments(context.company_id)
    return CompanyDetail(
        **CompanyOut.model_validate(company).model_dump(),
        departments=[DepartmentOut.model_validate(department) for department in departments],
    )


@router.get("/settings")
async def get_settings(context: CompanyContextDep, session: SessionDep) -> SettingsOut:
    """How the company has set up the workspace: status wording, approval rules, notifications, AI providers."""
    settings = await CompanyRepository(session).get_settings(context.company_id)
    if settings is None:  # created together with the company
        raise NotFoundError("This company has no settings.")
    rules = await ApprovalRepository(session).list_rules(context.company_id)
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
    )
