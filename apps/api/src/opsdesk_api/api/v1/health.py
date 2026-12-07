"""Liveness and readiness probes.

``live``: the process is up. ``ready``: every registered dependency answers. Phase 03 registers the database check.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

import structlog
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

ReadinessCheck = Callable[[], Awaitable[None]]
CHECK_TIMEOUT_SECONDS = 2.0

router = APIRouter(prefix="/health", tags=["health"])
log = structlog.get_logger("opsdesk.health")


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"
    version: str


class Readiness(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, Literal["ok", "fail"]]


@router.get("/live")
async def live(request: Request) -> Liveness:
    return Liveness(version=request.app.version)


async def _run(name: str, check: ReadinessCheck) -> tuple[str, Literal["ok", "fail"]]:
    try:
        await asyncio.wait_for(check(), timeout=CHECK_TIMEOUT_SECONDS)
    except Exception:
        log.warning("readiness_check_failed", check=name, exc_info=True)
        return name, "fail"
    return name, "ok"


@router.get("/ready", responses={503: {"model": Readiness}})
async def ready(request: Request, response: Response) -> Readiness:
    checks: dict[str, ReadinessCheck] = request.app.state.readiness_checks
    results = dict(await asyncio.gather(*(_run(name, check) for name, check in checks.items())))
    healthy = all(result == "ok" for result in results.values())
    if not healthy:
        response.status_code = 503
    return Readiness(status="ok" if healthy else "unavailable", checks=results)
