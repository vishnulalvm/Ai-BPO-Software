"""Which of a company's notes an agent is given for one piece of work. Pure: no database, no clock.

Every approved note that is for the agent is given while they fit the budget. When they do not, the notes
that share the most words with the work are kept, the agent's own before the company's. What is given is
always in the same order (oldest first), so the same notes make the same text.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

# Characters of notes in one prompt: about 1,500 tokens.
BUDGET = 6000
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)


@dataclass(frozen=True)
class Note:
    id: UUID
    title: str
    text: str
    # None: for every agent of the company.
    agent_id: UUID | None
    created_at: datetime

    @property
    def size(self) -> int:
        return len(self.title) + len(self.text)


@dataclass(frozen=True)
class Given:
    """The notes an agent is given, and how many more there were that did not fit."""

    notes: tuple[Note, ...] = ()
    left_out: int = 0

    @property
    def ids(self) -> list[str]:
        return [str(note.id) for note in self.notes]


def words(text: str) -> set[str]:
    return {word.casefold() for word in _WORD.findall(text)}


def choose(notes: Sequence[Note], about: str, budget: int = BUDGET) -> Given:
    """``notes``: the approved notes that are for the agent. ``about``: the work, in its own words."""
    kept = list(notes)
    if sum(note.size for note in notes) > budget:
        wanted = words(about)
        ranked = sorted(
            notes,
            key=lambda note: (
                -len(wanted & words(f"{note.title} {note.text}")),
                note.agent_id is None,
                -note.created_at.timestamp(),
            ),
        )
        kept, room = [], budget
        for note in ranked:
            if note.size <= room:
                kept.append(note)
                room -= note.size
    kept.sort(key=lambda note: (note.created_at, str(note.id)))
    return Given(tuple(kept), len(notes) - len(kept))
