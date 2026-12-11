"""Deleting a company, with everything it owns.

An owner asks for it and names the company, so that it is not done by a slip. It cannot be undone: there is
no waiting period and nothing is kept. What goes, in this order:

1. the bytes of its files, out of storage (while nothing is deleted yet: storage that does not answer stops
   the whole thing, and the owner tries again);
2. the company's row, and with it every row of every table the company owns: the database cascades. The
   tokens of its connections, its own provider keys and its office computer's token are among them. The ids
   of its unfinished tasks are left in ``gone_tasks``, for the worker to end their workflows;
3. after that is committed, the providers are told to forget the tokens. One that does not answer changes
   nothing here: the tokens are gone from Opsdesk either way.

The people stay: a sign-in is not the company's, and a person may be in other companies. Work that runs at
that moment ends by itself: a step or a chat answer finds its rows gone and stops (``GONE`` in
``engine/workflow.py``), and the dispatcher wakes the workflows that only wait (``Dispatcher.release``).

Nothing is journalled, because the company's activity feed and audit log go with it. The server's own log
keeps one line with the two ids.
"""

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.errors import InvalidError, NotFoundError, UnavailableError
from opsdesk_api.modules.files.enums import FileStatus
from opsdesk_api.modules.files.models import File
from opsdesk_api.modules.files.storage import Storage
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.integrations.service import Connections
from opsdesk_api.modules.tasks.enums import TaskStatus
from opsdesk_api.modules.tasks.models import GoneTask, Task

from .repository import CompanyRepository

log = structlog.get_logger("opsdesk.companies")
# A task that ended this way has no workflow left. A failed one has: it waits for a retry.
ENDED = (TaskStatus.COMPLETED, TaskStatus.REJECTED, TaskStatus.CANCELLED)
# How many objects storage is asked to remove at once: a bucket takes 1,000 at most.
BATCH = 500


def same_name(typed: str, name: str) -> bool:
    """Whether the person typed the company's name: as it is written, give or take capitals and spaces."""
    return " ".join(typed.split()).casefold() == " ".join(name.split()).casefold()


async def delete_company(
    session: AsyncSession, context: CompanyContext, *, typed: str, storage: Storage, connections: Connections
) -> None:
    """Delete the company of ``context``. The caller has checked ``company.delete``. Commits."""
    company = await CompanyRepository(session).lock(context.company_id)
    if company is None:
        raise NotFoundError("This company does not exist.")
    if not same_name(typed, company.name):
        raise InvalidError(f"Type the company's name as it is written: {company.name}", field="name")

    keys = list(
        await session.scalars(
            sa.select(File.storage_key).where(File.company_id == company.id, File.status != FileStatus.REMOVED)
        )
    )
    granted = await connections.granted(session, company.id)
    try:
        for start in range(0, len(keys), BATCH):
            await storage.delete(*keys[start : start + BATCH])
    except Exception as error:
        log.warning("company_files_not_deleted", company_id=str(company.id), kind=type(error).__name__)
        raise UnavailableError(
            "The company's files could not be deleted just now, so the company was not deleted. Try again in a minute."
        ) from error

    unfinished = sa.select(Task.id).where(Task.company_id == company.id, Task.status.not_in(ENDED))
    await session.execute(sa.insert(GoneTask).from_select(["task_id"], unfinished))
    await session.delete(company)  # the database cascades to every table the company owns
    await session.commit()
    log.info("company_deleted", company_id=str(company.id), user_id=str(context.user.id), files=len(keys))
    await connections.forget(granted)
