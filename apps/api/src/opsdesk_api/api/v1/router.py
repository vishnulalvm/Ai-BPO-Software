from fastapi import APIRouter

from opsdesk_api.modules.companies.router import router as companies_router
from opsdesk_api.modules.identity.router import router as identity_router

from . import health

router = APIRouter()
router.include_router(health.router)
router.include_router(identity_router)
router.include_router(companies_router)
