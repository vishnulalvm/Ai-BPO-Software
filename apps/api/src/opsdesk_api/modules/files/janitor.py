"""Taking files out of storage that are no longer kept.

A file goes when somebody removed it, when it never became usable or was attached to nothing for a day, or
when its company's retention period is over (``claim_files_to_tidy``, migration 0009). The database marks
it "removed" first, so nothing can attach or open it; then its bytes are deleted; then its row goes too,
unless a task or a message still shows the file, in which case the row stays as its name.

Run by the worker, every few minutes. Every step can be done twice, and a round that fails half way is
finished by the next.
"""

from uuid import UUID

import sqlalchemy as sa
import structlog

from opsdesk_api.core.db import Database, utcnow

from .models import Attachment, File
from .storage import Storage, view_key

log = structlog.get_logger("opsdesk.files")

BATCH = 50


class FileJanitor:
    def __init__(self, db: Database, storage: Storage) -> None:
        self.db = db
        self.storage = storage

    async def tidy(self) -> int:
        """One round. Returns how many files were dealt with."""
        done = 0
        while True:
            async with self.db.session() as session:
                rows = (
                    await session.execute(sa.text("SELECT * FROM claim_files_to_tidy(:batch)"), {"batch": BATCH})
                ).all()
            for row in rows:
                if not row.purged:
                    await self.storage.delete(row.storage_key, view_key(row.storage_key))
                await self._close(UUID(str(row.company_id)), UUID(str(row.id)))
            done += len(rows)
            if len(rows) < BATCH:
                return done

    async def _close(self, company_id: UUID, file_id: UUID) -> None:
        """The bytes are gone: delete the row, or keep it as a name where the file is still shown."""
        async with self.db.acting_for(company_id) as session:
            attached = sa.exists().where(Attachment.file_id == File.id)
            gone = await session.execute(
                sa.delete(File).where(File.company_id == company_id, File.id == file_id, ~attached).returning(File.id)
            )
            if gone.first() is None:
                await session.execute(
                    sa.update(File)
                    .where(File.company_id == company_id, File.id == file_id, File.purged_at.is_(None))
                    .values(purged_at=utcnow())
                )
