"""Base for repositories: explicit queries over one session.

Rules every repository follows:

- The caller owns the transaction. A repository flushes (so ids and defaults are set) but never commits.
- Every query on a tenant-owned table takes ``company_id`` and filters on it, even once row-level security
  is on (Phase 04): two locks are better than one.
- Related rows are loaded with ``selectinload``. Lazy loading is switched off on the models.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from .db import Base


class Repository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add[M: Base](self, row: M) -> M:
        """Insert the row and return it with its id and defaults set."""
        self.session.add(row)
        await self.session.flush()
        return row

    async def delete(self, row: Base) -> None:
        await self.session.delete(row)
        await self.session.flush()
