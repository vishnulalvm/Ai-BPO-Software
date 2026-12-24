"""Changing the chart of who reports to whom by naming agents, as a chat does. Pure: nothing is read or saved.

A person who drags cards sees the levels; someone who writes "put the bills agent under accounts" does not
think about them. So a move here sets the levels that it makes necessary, by the same rules as the screen
(``apps/web/src/lib/hierarchy.ts``: change both), and what cannot be is refused in a sentence.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from opsdesk_api.modules.agents.enums import AgentLevel
from opsdesk_api.modules.agents.models import Agent

LEVELS = len(AgentLevel)
BY_RANK = sorted(AgentLevel, key=lambda level: level.rank)


@dataclass(frozen=True)
class Spot:
    # The agent's id, or any other key for one that does not exist yet.
    key: str
    name: str
    level: AgentLevel = AgentLevel.AGENT
    boss: str | None = None
    new: bool = False


class UnworkableChartError(ValueError):
    """The chart cannot be so. ``str()`` is a sentence for whoever asked."""


def spots_of(agents: Sequence[Agent]) -> list[Spot]:
    """The chart as it is stored, by the agents' ids."""
    return [
        Spot(str(agent.id), agent.name, agent.level, str(agent.manager_id) if agent.manager_id else None)
        for agent in agents
    ]


def reports_of(spots: Sequence[Spot], key: str) -> list[Spot]:
    return [spot for spot in spots if spot.boss == key]


def _check(spots: Sequence[Spot]) -> None:
    by_key = {spot.key: spot for spot in spots}
    for spot in spots:
        line = [spot]
        while (boss := line[-1].boss) is not None:
            if any(boss == one.key for one in line):
                raise UnworkableChartError(f"{by_key[boss].name} would report to itself. Break the circle.")
            line.append(by_key[boss])
        if len(line) > LEVELS:
            raise UnworkableChartError(
                f"{' reports to '.join(one.name for one in line)}: that is {len(line)} levels, and a hierarchy has "
                f"{LEVELS} at most (manager, lead, agent)."
            )


def _settled(spots: Sequence[Spot]) -> list[Spot]:
    """Give everyone a level that fits their place, and change no more than that needs."""
    top = LEVELS - 1
    rank: dict[str, int] = {}

    def height(key: str) -> int:
        return max((1 + height(spot.key) for spot in reports_of(spots, key)), default=0)

    def wish(spot: Spot) -> int:
        return min(top, max([spot.level.rank, *(wish(below) + 1 for below in reports_of(spots, spot.key))]))

    def walk(spot: Spot, most: int) -> None:
        rank[spot.key] = min(most, max(wish(spot), height(spot.key)))
        for below in reports_of(spots, spot.key):
            walk(below, rank[spot.key] - 1)

    for spot in spots:
        if spot.boss is None:
            walk(spot, top)
    return [replace(spot, level=BY_RANK[rank[spot.key]]) for spot in spots]


def arrange(
    spots: Sequence[Spot], bosses: Mapping[str, str | None], levels: Mapping[str, AgentLevel] | None = None
) -> list[Spot]:
    """The chart with these agents under these others (``bosses``: by key; None: under nobody). ``levels``:
    the levels that were asked for; one that does not fit an agent's place is raised or lowered until it does.
    Raises ``UnworkableChartError``."""
    wanted = levels or {}
    moved = [
        replace(spot, boss=bosses.get(spot.key, spot.boss), level=wanted.get(spot.key, spot.level)) for spot in spots
    ]
    _check(moved)
    return _settled(moved)


def in_words(spots: Sequence[Spot]) -> str:
    """The chart as lines, everyone under whom they report to. The agents without a place are named last."""
    lines: list[str] = []

    def tell(spot: Spot, depth: int) -> None:
        kind = "" if spot.level is AgentLevel.AGENT else spot.level.value
        about = ", ".join(part for part in (kind, "new" if spot.new else "") if part)
        lines.append(f"{'    ' * depth}{'- ' if depth else ''}{spot.name}{f' ({about})' if about else ''}")
        for below in reports_of(spots, spot.key):
            tell(below, depth + 1)

    alone = []
    for spot in spots:
        if spot.boss is not None:
            continue
        if spot.level is AgentLevel.AGENT and not reports_of(spots, spot.key):
            alone.append(spot.name)
        else:
            tell(spot, 0)
    if alone:
        lines.append(f"{'Works' if len(alone) == 1 else 'Work'} alone: {', '.join(alone)}")
    return "\n".join(lines)
