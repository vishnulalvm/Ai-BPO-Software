from fastapi import APIRouter

from opsdesk_api.modules.activity.router import router as activity_router
from opsdesk_api.modules.agents.router import router as agents_router
from opsdesk_api.modules.ai.router import router as ai_router
from opsdesk_api.modules.approvals.router import router as approvals_router
from opsdesk_api.modules.assistant.router import router as assistant_router
from opsdesk_api.modules.audit.router import router as audit_router
from opsdesk_api.modules.chats.router import router as chats_router
from opsdesk_api.modules.companies.router import router as companies_router
from opsdesk_api.modules.devices.connector_router import router as connector_router
from opsdesk_api.modules.devices.router import router as devices_router
from opsdesk_api.modules.files.local_router import router as storage_router
from opsdesk_api.modules.files.router import router as files_router
from opsdesk_api.modules.flows.router import router as flows_router
from opsdesk_api.modules.hierarchy.router import router as hierarchy_router
from opsdesk_api.modules.identity.router import router as identity_router
from opsdesk_api.modules.improvements.router import router as improvements_router
from opsdesk_api.modules.integrations.router import router as integrations_router
from opsdesk_api.modules.knowledge.router import router as knowledge_router
from opsdesk_api.modules.mcp.router import router as mcp_router
from opsdesk_api.modules.notifications.router import router as notifications_router
from opsdesk_api.modules.skills.router import router as skills_router
from opsdesk_api.modules.system.router import router as live_router
from opsdesk_api.modules.tasks.router import router as tasks_router
from opsdesk_api.modules.teams.router import router as teams_router
from opsdesk_api.modules.usage.router import router as usage_router

from . import health

router = APIRouter()
router.include_router(health.router)
router.include_router(identity_router)
router.include_router(companies_router)
router.include_router(agents_router)
router.include_router(tasks_router)
router.include_router(approvals_router)
router.include_router(activity_router)
router.include_router(audit_router)
router.include_router(integrations_router)
router.include_router(mcp_router)
router.include_router(devices_router)
router.include_router(connector_router)
router.include_router(knowledge_router)
router.include_router(skills_router)
router.include_router(improvements_router)
router.include_router(hierarchy_router)
router.include_router(flows_router)
router.include_router(teams_router)
router.include_router(notifications_router)
router.include_router(usage_router)
router.include_router(ai_router)
router.include_router(chats_router)
router.include_router(assistant_router)
router.include_router(files_router)
router.include_router(storage_router)
router.include_router(live_router)
