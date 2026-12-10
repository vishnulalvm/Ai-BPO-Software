"""What the tools for Google Sheets and for Excel share: how much one call reads and writes, how rows are
shown to the model, and the record that keeps a step from adding the same rows twice."""

import hashlib
import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.integrations.models import OutsideWrite
from opsdesk_api.modules.integrations.sheets import Cell, as_cell
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.models import TaskEvent

from .mail import short
from .tools import Reach

# Rows of one read given to the model. A longer range is cut, and says how to read on.
READ_ROWS = 200
READ_CHARS = 20_000
CELL_CHARS = 500
# What one call may write.
WRITE_ROWS = 100
WRITE_COLUMNS = 50
WRITE_CELL_CHARS = 5000

ROWS = (
    "Plain digits are written as a number (12400.50), everything else as text. Leave a cell empty with an empty text."
)


def problem_with(rows: Sequence[Sequence[str]]) -> str | None:
    if not rows or not any(any(cell for cell in row) for row in rows):
        return "Give at least one row with a value in it."
    if len(rows) > WRITE_ROWS:
        return f"One call writes at most {WRITE_ROWS} rows. Write the rest with another call."
    if any(len(row) > WRITE_COLUMNS for row in rows):
        return f"A row has at most {WRITE_COLUMNS} cells here."
    if any(len(cell) > WRITE_CELL_CHARS for row in rows for cell in row):
        return f"A cell holds at most {WRITE_CELL_CHARS} characters here."
    return None


def cells(rows: Sequence[Sequence[str]]) -> list[list[Cell]]:
    return [[as_cell(cell) for cell in row] for row in rows]


def numbered(rows: Sequence[Sequence[str]], first: int) -> list[str]:
    """Rows as lines for the model, "row number: cell | cell", as many as one answer holds."""
    lines: list[str] = []
    size = 0
    for number, row in enumerate(rows[:READ_ROWS], start=first):
        line = f"{number}: " + " | ".join(short(cell, CELL_CHARS) for cell in row)
        size += len(line) + 1
        if size > READ_CHARS:
            break
        lines.append(line)
    return lines


def did_it(said: str) -> bool:
    """Whether a tool that changes something says that it did. Its refusals begin with "Not done"."""
    return not said.lstrip().startswith(("Not done", "Not known"))


def count(rows: int) -> str:
    return f"{rows} row{'' if rows == 1 else 's'}"


def digest_of(*what: Any) -> str:
    return hashlib.sha256(json.dumps(what, ensure_ascii=False).encode()).hexdigest()


async def added_before(reach: Reach, digest: str) -> str | None:
    """Where this step of this task already put exactly this, when it ran before. None: it did not."""
    async with reach.db.acting_for(reach.company_id) as session:
        found: str | None = await session.scalar(
            sa.select(OutsideWrite.summary).where(
                OutsideWrite.company_id == reach.company_id,
                OutsideWrite.task_id == reach.task_id,
                OutsideWrite.node_id == (reach.step or ""),
                OutsideWrite.key == digest,
            )
        )
        return found


async def note(reach: Reach, message: str, *, added: tuple[str, str] | None = None) -> None:
    """The task's log says what was changed outside, and by whom. ``added``: the digest of rows that were
    added and where they went, remembered so that the step does not add them again."""
    assert reach.task_id is not None
    async with reach.db.acting_for(reach.company_id) as session:
        if added is not None:
            await session.execute(
                insert(OutsideWrite)
                .values(
                    id=uuid7(),
                    company_id=reach.company_id,
                    task_id=reach.task_id,
                    node_id=reach.step or "",
                    key=added[0],
                    summary=added[1],
                )
                .on_conflict_do_nothing(index_elements=["task_id", "node_id", "key"])
            )
        session.add(
            TaskEvent(
                company_id=reach.company_id, task_id=reach.task_id, at=utcnow(), message=message, tone=EventTone.INFO
            )
        )
