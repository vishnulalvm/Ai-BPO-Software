"""The chart Opsdesk proposes when a company sets up its hierarchy. Pure: no database, no model.

The rules are ones a person can be told:

- An agent whose name ends in "Manager", "Head" or "Director" is a manager; in "Lead", "Leader" or
  "Supervisor", a lead.
- A department with two agents or more gets a lead of its own, unless it has a lead or a manager.
- The leads, and the agents of small departments, report to one manager. There is a new one when nobody is
  a manager yet and there is more than one of them to look after.

It is only a proposal: nothing is stored, and a person changes it before they save.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from opsdesk_api.modules.agents.enums import AgentLevel

MANAGERS = re.compile(r"\b(manager|head|director)( agent)?$", re.IGNORECASE)
LEADS = re.compile(r"\b(lead|leader|supervisor)( agent)?$", re.IGNORECASE)
# Where a new manager belongs, when the company has such a department.
MANAGING = ("management", "operations", "admin", "general")

LEAD_JOB = (
    "You lead the {department} agents. You split a task into parts for the agents who report to you, check "
    "what they report, and write one result from it. You do small tasks yourself."
)
MANAGER_JOB = (
    "You look after the work of all agents. You split a task into parts for the leads and agents who report "
    "to you, check what they report, and write one result from it. You do small tasks yourself."
)


@dataclass(frozen=True)
class Known:
    """An agent the company has."""

    id: UUID
    name: str
    department_id: UUID


@dataclass
class Place:
    """One agent of the chart. ``key``: the agent's id, or "new-1" for one that does not exist yet."""

    key: str
    level: AgentLevel
    manager_key: str | None = None
    # Only for a new agent.
    name: str | None = None
    department_id: UUID | None = None
    description: str = ""


@dataclass
class _Draft:
    taken: set[str]
    places: list[Place] = field(default_factory=list)
    made: int = 0

    def add(self, name: str, level: AgentLevel, department_id: UUID, job: str) -> Place:
        self.made += 1
        free, number = name, 2
        while free.casefold() in self.taken:
            free, number = f"{name} {number}", number + 1
        self.taken.add(free.casefold())
        place = Place(f"new-{self.made}", level, None, free, department_id, job)
        self.places.append(place)
        return place


def level_of(name: str) -> AgentLevel:
    if MANAGERS.search(name.strip()):
        return AgentLevel.MANAGER
    return AgentLevel.LEAD if LEADS.search(name.strip()) else AgentLevel.AGENT


def suggest(agents: Sequence[Known], departments: Sequence[tuple[UUID, str]]) -> list[Place]:
    draft = _Draft({agent.name.casefold() for agent in agents})
    place_of = {agent.id: Place(str(agent.id), level_of(agent.name)) for agent in agents}
    top = next((place for place in place_of.values() if place.level is AgentLevel.MANAGER), None)

    # Who reports straight to the top: the leads, and the agents of departments too small for one.
    branches: list[Place] = []
    for department_id, name in departments:
        here = [(agent, place_of[agent.id]) for agent in agents if agent.department_id == department_id]
        workers = [place for _, place in here if place.level is AgentLevel.AGENT]
        leads = [place for _, place in here if place.level is AgentLevel.LEAD]
        branches += leads
        heads = leads or [place for _, place in here if place.level is AgentLevel.MANAGER]
        boss = heads[0] if heads else None
        if boss is None and len(workers) >= 2:
            # A department's name has up to 60 characters, and so has an agent's.
            boss = draft.add(
                f"{name[:52].strip()} Lead", AgentLevel.LEAD, department_id, LEAD_JOB.format(department=name)
            )
            branches.append(boss)
        if boss is None:
            branches += workers
        for worker in workers:
            worker.manager_key = boss.key if boss else None

    if top is None and len(branches) >= 2:
        by_name = {name.casefold(): department_id for department_id, name in departments}
        home = next((by_name[name] for name in MANAGING if name in by_name), departments[0][0])
        top = draft.add("Operations Manager", AgentLevel.MANAGER, home, MANAGER_JOB)
    for branch in branches:
        branch.manager_key = top.key if top else None
    return [*place_of.values(), *draft.places]
