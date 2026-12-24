from typing import Annotated

from fastapi import APIRouter, Depends

from opsdesk_api.deps import SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply

from .schemas import HierarchyIn, HierarchyOut, HierarchySuggestion, NewAgentOut, PlaceOut
from .service import HierarchyService
from .suggest import Place

router = APIRouter(prefix="/hierarchy", tags=["hierarchy"])

EditsAgents = Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]


def place_out(place: Place) -> PlaceOut:
    new = None
    if place.name is not None and place.department_id is not None:
        new = NewAgentOut(name=place.name, department_id=place.department_id, description=place.description)
    return PlaceOut(key=place.key, level=place.level, manager_key=place.manager_key, new_agent=new)


@router.get("/suggestion")
async def suggest_hierarchy(context: EditsAgents, session: SessionDep) -> HierarchySuggestion:
    """A chart to begin with, worked out from the company's agents and departments. Nothing is stored:
    change it and send it with `POST /hierarchy`."""
    places = await HierarchyService(session, context).suggestion()
    return HierarchySuggestion(places=[place_out(place) for place in places])


@router.post("", response_model=HierarchyOut)
async def save_hierarchy(
    body: HierarchyIn, context: EditsAgents, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Save the whole chart, create its new agents and switch the hierarchy on, or switch it off.

    409 `agents-changed` when the chart does not name every agent once, 409 `stale-version` when an agent
    that moves was edited after its `version` was read.
    """

    async def work() -> HierarchyOut:
        created = await HierarchyService(session, context).save(body.on, body.places)
        return HierarchyOut(on=body.on, created=[agent.id for agent in created])

    return await idempotency.run(work)
