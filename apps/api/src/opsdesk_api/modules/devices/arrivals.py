"""A file that was put in one of the office computer's shared folders starts the workflow that waits for it.

An agent waits for files when its saved workflow starts with "New file in folder" and the company's Local
folders are among its tools. The trigger's details name the folder as it was shared at the computer; with
no details, every shared folder counts. The computer is told which folders are waited on and sends each
new file here, where it goes the way of every upload: checked before anything opens it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import Database
from opsdesk_api.engine.plan import TRIGGER, WHEN_FILE_ARRIVES, compile_plan
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.files.keeper import Keeper, NotKeptError
from opsdesk_api.modules.files.kinds import clean_name, size_words
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.integrations import arrivals
from opsdesk_api.modules.integrations.enums import IntegrationKind, IntegrationStatus
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.service import NewTask

from .models import Device
from .schemas import Health
from .service import Known, one_line

log = structlog.get_logger("opsdesk.devices")

FOLDERS = "Local folders"
TITLE_CHARS = 160


@dataclass(frozen=True)
class Waiting:
    """An agent whose workflow starts when a file arrives."""

    agent_id: UUID
    agent: str
    # The shared folder it waits on. Empty: every one.
    folder: str

    def takes(self, folder: str) -> bool:
        return not self.folder or self.folder.casefold() == folder.casefold()


@dataclass(frozen=True)
class Arrived:
    # How many tasks the file started.
    tasks: int
    # Why it was not taken, when it was not: a sentence that begins with the file's name.
    refusal: str | None = None


async def waiting_agents(session: AsyncSession, company_id: UUID) -> list[Waiting]:
    agents = AgentRepository(session)
    graphs = {workflow.agent_id: workflow.graph for workflow in await agents.list_active_workflows(company_id)}
    waiting: list[Waiting] = []
    for agent in await agents.list(company_id):
        plan = compile_plan(graphs.get(agent.id))
        start = plan.nodes.get(plan.start or "")
        if not agent.enabled or start is None or start.kind != TRIGGER:
            continue
        if start.config.get("source", "") != WHEN_FILE_ARRIVES:
            continue
        shared = any(
            tool.kind is IntegrationKind.FOLDERS and tool.status is not IntegrationStatus.NOT_CONNECTED
            for tool in agent.tools
        )
        if shared:
            waiting.append(Waiting(agent.id, agent.name, " ".join(start.config.get("detail", "").split())))
    return waiting


async def watched_folders(session: AsyncSession, company_id: UUID) -> list[str]:
    """The computer's shared folders that an agent waits on, by the names the computer gave them."""
    waiting = await waiting_agents(session, company_id)
    if not waiting:
        return []
    device = await session.scalar(sa.select(Device).where(Device.company_id == company_id))
    if device is None:
        return []
    shared = [folder.name for folder in Health.model_validate(device.health or {}).folders]
    return [name for name in shared if any(agent.takes(name) for agent in waiting)]


class Arrivals:
    def __init__(self, db: Database, keeper: Keeper) -> None:
        self.db = db
        self.keeper = keeper

    async def file(self, known: Known, *, folder: str, name: str, mark: str, data: bytes) -> Arrived:
        """A file the computer found in a folder. ``mark`` tells one version of the file from another (a
        digest of what is in it): the same file sent again starts nothing."""
        company_id = known.company_id
        folder, name = one_line(folder, 80), clean_name(name) or "file"
        async with self.db.acting_for(company_id) as session:
            device = await session.get(Device, known.device_id)
            computer = device.name if device else "the office computer"
            waiting = [agent for agent in await waiting_agents(session, company_id) if agent.takes(folder)]
        external_id = f"{folder}/{name}:{mark[:80]}"
        made = 0
        refusal: str | None = None
        for agent in waiting:
            if await arrivals.seen(self.db, company_id, agent.agent_id, external_id):
                continue
            try:
                file = await self.keeper.bring(company_id, name, data)
            except NotKeptError as error:
                refusal = str(error)
                await arrivals.note(self.db, company_id, agent.agent_id, external_id)
                continue
            new = NewTask(
                title=one_line(name, TITLE_CHARS),
                agent_id=agent.agent_id,
                description=f"File: {name} ({size_words(len(data))})\nFolder: “{folder}” on {computer}",
                channel=FOLDERS,
                category="File",
                created_by=f"a file in the folder “{folder}” on {computer}",
                found=[file],
                document=one_line(name, 200),
                origin={"outside": True, "folder": {"name": folder, "file": name, "computer": computer}},
            )
            started = await arrivals.start(
                self.db,
                self.keeper,
                company_id,
                agent_id=agent.agent_id,
                agent=agent.agent,
                external_id=external_id,
                new=new,
                files=[file],
            )
            made += 1 if started else 0
        if refusal is not None and not made:
            await self._say(company_id, folder, computer, refusal)
        return Arrived(made, refusal if not made else None)

    async def _say(self, company_id: UUID, folder: str, computer: str, refusal: str) -> None:
        """A file that could not be taken is not lost in silence: the activity feed says which and why."""
        async with self.db.acting_for(company_id) as session:
            await Journal(session, EngineContext(company_id, FOLDERS)).record(
                ActivityType.INTEGRATION,
                f"A file in the folder “{folder}” on {computer} was not taken. {refusal}",
                topic="device.file_refused",
                outcome=EventTone.WARNING,
            )


def folders_of(names: Sequence[str]) -> str:
    return ", ".join(f"“{name}”" for name in names)
