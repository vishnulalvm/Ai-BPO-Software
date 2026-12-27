"""Signing in at MCP servers that ask for it (OAuth), once per company and server.

The protocol is the library's (``mcp.client.oauth``): it finds where a server's sign-in is, registers
Opsdesk there, renews tokens, and keeps what it needs in a store. The store here is a table
(``mcp_sign_ins``): every value is encrypted, and each company's rows are its own.

The way there: a person asks for the sign-in page (``ServerService.sign_in``) and opens it. The service
sends them back to ``CALLBACK_PATH``, which only passes the answer on to the web app. The web app, where
the person is signed in, hands it to the API (``ServerService.finish``). So a sign-in counts only when the
same person who began it, in the same company, brings the answer back.
"""

from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

import httpx2
import sqlalchemy as sa
from mcp.client.oauth import OAuthApp, StoreKey, UserAuth
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.core.secrets import UnreadableSecretError, Vault

from .models import McpSignIn

CALLBACK_PATH = "/api/v1/oauth/mcp/{issuer_hash}/callback"


class SealedStore:
    """The library's store for one company (``mcp.client.oauth.OAuthStore``)."""

    def __init__(self, db: Database, vault: Vault, company_id: UUID) -> None:
        self.db, self.vault, self.company_id = db, vault, company_id

    def _row(self, key: StoreKey) -> sa.Select[McpSignIn]:
        return sa.select(McpSignIn).where(McpSignIn.company_id == self.company_id, McpSignIn.key == str(key))

    def _open(self, row: McpSignIn | None) -> str | None:
        if row is None or (row.expires_at is not None and row.expires_at <= utcnow()):
            return None
        try:
            return self.vault.open(row.value)
        except UnreadableSecretError:
            return None  # written with a key this server no longer has: the person signs in again

    async def get(self, key: StoreKey) -> str | None:
        async with self.db.acting_for(self.company_id) as session:
            return self._open(await session.scalar(self._row(key)))

    async def compare_and_set(self, key: StoreKey, expected: str | None, value: str | None, ttl: int | None) -> bool:
        now = utcnow()
        expires_at = None if ttl is None else now + timedelta(seconds=ttl)
        async with self.db.acting_for(self.company_id) as session:
            row = await session.scalar(self._row(key).with_for_update())
            if self._open(row) != expected:
                return False
            if value is None:
                if row is not None:
                    await session.delete(row)
                return True
            sealed = self.vault.seal(value)
            if row is not None:
                row.value, row.expires_at = sealed, expires_at
                return True
            # Sign-ins that nobody finished.
            await session.execute(
                sa.delete(McpSignIn).where(McpSignIn.company_id == self.company_id, McpSignIn.expires_at <= now)
            )
            added = await session.scalar(
                insert(McpSignIn)
                .values(
                    id=uuid7(),
                    company_id=self.company_id,
                    server_id=UUID(key.context.account) if key.context and key.context.account else None,
                    key=str(key),
                    value=sealed,
                    expires_at=expires_at,
                )
                .on_conflict_do_nothing(index_elements=["company_id", "key"])
                .returning(McpSignIn.id)
            )
            return added is not None


class SignIns:
    """Makes the library's objects for a company. One per process, and it holds nothing of anyone's."""

    def __init__(self, db: Database, vault: Vault, web_url: str, http: Callable[[], httpx2.AsyncClient]) -> None:
        self.db, self.vault, self.web_url, self.http = db, vault, web_url, http

    def app(self, company_id: UUID) -> OAuthApp:
        return OAuthApp(
            "Opsdesk",
            store=SealedStore(self.db, self.vault, company_id),
            redirect_uri=f"{self.web_url}{CALLBACK_PATH}",
            http_client_factory=self.http,
        )

    def auth(self, company_id: UUID, server_id: UUID, address: str) -> UserAuth:
        """What puts the company's token on a request to one server, and renews it. The tokens belong to the
        company, not to the person who signed in."""
        return self.app(company_id).auth(address, user_id=str(company_id), account=str(server_id))
