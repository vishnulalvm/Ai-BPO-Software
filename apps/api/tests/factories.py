"""Small builders for rows that tests need. Each inserts with sensible defaults and returns the row."""

from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.models import Agent, Approval, Company, Department, Integration, Task, User
from opsdesk_api.modules.agents.enums import ApprovalPolicy, ModelProvider
from opsdesk_api.modules.integrations.enums import IntegrationKind


async def _insert[M](session: AsyncSession, row: M) -> M:
    session.add(row)
    await session.flush()
    return row


async def make_company(session: AsyncSession, slug: str = "acme") -> Company:
    return await _insert(session, Company(slug=slug, name=slug.title()))


async def make_user(session: AsyncSession, email: str = "asha@example.com") -> User:
    return await _insert(session, User(email=email, name="Asha Rao"))


async def make_integration(
    session: AsyncSession, company: Company, kind: IntegrationKind = IntegrationKind.GMAIL, name: str = "Gmail"
) -> Integration:
    return await _insert(session, Integration(company_id=company.id, kind=kind, name=name))


async def make_agent(session: AsyncSession, company: Company, name: str = "Accounts Agent", **values: Any) -> Agent:
    department = await _insert(session, Department(company_id=company.id, name=f"Dept {uuid7().hex[-6:]}"))
    defaults: dict[str, Any] = {
        "icon": "calculator",
        "hue": "indigo",
        "provider": ModelProvider.CLAUDE,
        "approval_policy": ApprovalPolicy.SELECTED,
        "task_prefix": "ACC",
    }
    agent = Agent(company_id=company.id, department_id=department.id, name=name, **(defaults | values))
    return await _insert(session, agent)


async def make_task(session: AsyncSession, agent: Agent, ref: str = "ACC-1", **values: Any) -> Task:
    task = Task(company_id=agent.company_id, agent_id=agent.id, ref=ref, title="Process invoices", **values)
    return await _insert(session, task)


async def make_approval(
    session: AsyncSession, task: Task, ref: str = "APR-1", requested_at: datetime | None = None, **values: Any
) -> Approval:
    approval = Approval(
        company_id=task.company_id,
        task_id=task.id,
        agent_id=task.agent_id,
        ref=ref,
        action="Post the invoice",
        reason="Above the limit",
        requested_at=requested_at or utcnow(),
        **values,
    )
    return await _insert(session, approval)
