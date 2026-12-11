"""Connecting a company's account at a provider, keeping the connection alive, and ending it.

``Connections`` is made once per process (the API and the worker). It holds no state of its own: a
connection is an ``integration_credentials`` row, and whoever needs to act in the account asks for a token
(``token``), which renews it when it is about to run out.

The way there:

1. ``start``: a member who may manage integrations asks to connect. They get the provider's consent
   address. What is needed on the way back travels with them as ``state``: who asked, for which company
   and integration, and the PKCE verifier, encrypted with the vault's key and good for ten minutes.
2. ``finish``: the provider sent the person back. No session is needed to trust that request: ``state``
   can only have been made here. The code becomes tokens, the tokens are encrypted and saved, and the
   integration reads "connected" with the account's name.
"""

import json
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID

import httpx
import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.errors import ConflictError, NotFoundError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.core.secrets import UnreadableSecretError, Vault
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.identity.context import CompanyContext, EngineContext
from opsdesk_api.modules.identity.permissions import Permission, can
from opsdesk_api.modules.identity.repository import UserRepository
from opsdesk_api.modules.notifications.service import Notifier
from opsdesk_api.modules.tasks.enums import EventTone

from .connectors import BY_COMPUTER, CONNECTORS, PROVIDER_NAMES, Connector, account_of, provider_of, setup_problem
from .enums import IntegrationKind, IntegrationStatus
from .models import Integration, IntegrationCredential, TriggerState
from .oauth import OAuthError, Provider, Tokens, consent_url, exchange, pkce, renew, revoke

log = structlog.get_logger("opsdesk.integrations")

CALLBACK_PATH = "/api/v1/oauth/callback"
# How long a person has to sign in at the provider and agree.
STATE_SECONDS = 600
# A token this close to its end is renewed before it is used.
RENEW_BEFORE = timedelta(seconds=90)
# How often the time a connection was last used is written down, in seconds.
USED_EVERY = 300.0

# How a try to connect ended, for the screen the person comes back to. Words for people are chosen there:
# this travels in an address, where anybody could put any text.
Result = Literal["connected", "denied", "expired", "partial", "failed", "forbidden"]


@dataclass(frozen=True)
class Finished:
    result: Result
    integration_id: UUID | None = None


class NotConnectedError(Exception):
    """The company has no working connection of this kind. ``reason`` is a sentence for the person and
    for the agent's model: what is wrong and what to do."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ConnectionBusyError(Exception):
    """The provider could not be reached to renew the connection. It may work in a minute."""


class Connections:
    def __init__(self, db: Database, settings: Settings, vault: Vault, http: httpx.AsyncClient | None = None) -> None:
        self.db = db
        self.settings = settings
        self.vault = vault
        self.http = http or httpx.AsyncClient(timeout=settings.integration_timeout_seconds, follow_redirects=False)
        self._used: dict[tuple[UUID, IntegrationKind], float] = {}

    async def close(self) -> None:
        await self.http.aclose()

    @property
    def redirect_uri(self) -> str:
        return f"{self.settings.web_url}{CALLBACK_PATH}"

    def setup_problem(self, integration: Integration) -> str | None:
        return setup_problem(self.settings, integration.kind, integration.name)

    def _ready(self, integration: Integration) -> tuple[Connector, Provider]:
        if integration.kind in BY_COMPUTER:
            raise ConflictError(
                f"{integration.name} is connected through the office computer, not by signing in. Set the "
                "computer up under Integrations."
            )
        problem = self.setup_problem(integration)
        if problem is not None:
            raise ConflictError(problem)
        connector = CONNECTORS[integration.kind]
        provider = provider_of(self.settings, connector.provider)
        assert provider is not None
        return connector, provider

    # Connecting

    async def start(self, session: AsyncSession, context: CompanyContext, integration_id: UUID) -> str:
        """The address to send the person to: the provider's sign-in and consent."""
        integration = await _get(session, context.company_id, integration_id)
        connector, provider = self._ready(integration)
        verifier, challenge = pkce()
        state = self.vault.seal(
            json.dumps(
                {"c": str(context.company_id), "u": str(context.user.id), "i": str(integration.id), "v": verifier},
                separators=(",", ":"),
            )
        )
        return consent_url(
            provider, redirect_uri=self.redirect_uri, scopes=connector.asked, state=state, challenge=challenge
        )

    async def finish(self, *, state: str, code: str, error: str) -> Finished:
        """The person is back from the provider. Never raises for what they or the provider did: the
        answer is how it ended."""
        try:
            claims = json.loads(self.vault.open(state, seconds=STATE_SECONDS))
            company_id, user_id, integration_id = UUID(claims["c"]), UUID(claims["u"]), UUID(claims["i"])
            verifier = str(claims["v"])
        except (UnreadableSecretError, ValueError, KeyError, TypeError):
            return Finished("expired")
        if error or not code:
            return Finished("denied" if error == "access_denied" else "failed", integration_id)

        async with self.db.acting_for(company_id) as session:
            integration = await session.get(Integration, integration_id)
            found = await UserRepository(session).get_membership(user_id, company_id)
            if integration is None or integration.company_id != company_id:
                return Finished("failed")
            # Ten minutes is long enough to lose the role that allowed this.
            if found is None or not can(found.role, Permission.INTEGRATIONS_MANAGE):
                return Finished("forbidden", integration_id)
            if self.setup_problem(integration) is not None:
                return Finished("failed", integration_id)
            connector, provider = self._ready(integration)
            kind, role = integration.kind.value, found.role

        try:
            tokens = await exchange(
                self.http,
                provider,
                code=code,
                verifier=verifier,
                redirect_uri=self.redirect_uri,
                asked=connector.asked,
            )
        except OAuthError as problem:
            log.warning("integration_connect_failed", kind=kind, reason=problem.code)
            return Finished("failed", integration_id)
        if not connector.given(tokens.scopes):
            # The person unticked something the tools need. Half a connection would fail later, in a task.
            await revoke(self.http, provider, tokens.refresh or tokens.access)
            return Finished("partial", integration_id)
        try:
            account = await account_of(self.http, self.settings, connector, tokens.access)
        except OAuthError as problem:
            log.warning("integration_connect_failed", kind=kind, reason=problem.code)
            await revoke(self.http, provider, tokens.refresh or tokens.access)
            return Finished("failed", integration_id)

        async with self.db.acting_for(company_id) as session:
            integration = await _get(session, company_id, integration_id, lock=True)
            member = await UserRepository(session).get(user_id)
            assert member is not None
            old = await _credential(session, integration.id, lock=True)
            again = old is not None
            if old is not None:
                await session.delete(old)
                await session.flush()
            session.add(self._row(integration, provider, tokens, user_id))
            integration.status = IntegrationStatus.CONNECTED
            integration.account = account
            integration.note = None
            integration.last_sync_at = utcnow()
            integration.permissions = list(connector.permissions)
            journal = Journal(session, CompanyContext(user=member, company_id=company_id, role=role))
            await journal.record(
                ActivityType.INTEGRATION,
                f"{journal.who} {'reconnected' if again else 'connected'} {integration.name} ({account})",
                topic="integration.connected",
                entity_id=integration.id,
                outcome=EventTone.SUCCESS,
            )
        return Finished("connected", integration_id)

    def _row(
        self, integration: Integration, provider: Provider, tokens: Tokens, user_id: UUID | None
    ) -> IntegrationCredential:
        return IntegrationCredential(
            id=uuid7(),
            company_id=integration.company_id,
            integration_id=integration.id,
            provider=provider.key,
            scopes=list(tokens.scopes),
            access=self.vault.seal(tokens.access),
            refresh=self.vault.seal(tokens.refresh) if tokens.refresh else None,
            expires_at=tokens.expires_at,
            connected_by=user_id,
        )

    async def disconnect(self, session: AsyncSession, context: CompanyContext, integration_id: UUID) -> Integration:
        """End the connection: the tokens are deleted here, and the provider is told to forget them. The
        integration is saved before the provider is asked, so it is ended here whatever the provider says."""
        integration = await _get(session, context.company_id, integration_id, lock=True)
        if integration.kind in BY_COMPUTER:
            raise ConflictError(
                f"{integration.name} comes with the office computer. Remove the computer to disconnect it."
            )
        credential = await _credential(session, integration.id, lock=True)
        if credential is None and integration.status is IntegrationStatus.NOT_CONNECTED:
            return integration
        token: str | None = None
        if credential is not None:
            try:
                token = self.vault.open(credential.refresh or credential.access)
            except UnreadableSecretError:
                token = None  # sealed with a key this server no longer has: there is nothing to revoke with
            provider = provider_of(self.settings, credential.provider)
            await session.delete(credential)
        else:
            provider = None
        account, kind = integration.account, integration.kind.value
        integration.status = IntegrationStatus.NOT_CONNECTED
        integration.account = None
        integration.note = None
        integration.last_sync_at = None
        # Whoever waited for something to arrive here stops: connected again, waiting begins at that moment.
        # (A connection that only needs attention keeps its place, so what came meanwhile is not lost.)
        await session.execute(sa.delete(TriggerState).where(TriggerState.integration_id == integration.id))
        journal = Journal(session, context)
        await journal.record(
            ActivityType.INTEGRATION,
            f"{journal.who} disconnected {integration.name}" + (f" ({account})" if account else ""),
            topic="integration.disconnected",
            entity_id=integration.id,
        )
        await session.commit()
        # A provider with no address for it (Microsoft) is not told: the tokens are gone here, and the
        # person can remove Opsdesk from the account at the provider.
        asks = provider is not None and provider.revoke_url is not None
        if token is not None and provider is not None and asks and not await revoke(self.http, provider, token):
            # Deleted here either way. The person can also remove Opsdesk in their account at the provider.
            log.warning("integration_revoke_failed", kind=kind)
        await session.refresh(integration)
        return integration

    # When the company is deleted

    async def granted(self, session: AsyncSession, company_id: UUID) -> list[tuple[Provider, str]]:
        """What the providers gave for the company's connections, for ``forget``: read it before the company's
        rows are deleted. A provider that has no address for forgetting, and a token this server can no
        longer open, are left out."""
        rows = await session.scalars(
            sa.select(IntegrationCredential).where(IntegrationCredential.company_id == company_id)
        )
        found: list[tuple[Provider, str]] = []
        for credential in rows:
            provider = provider_of(self.settings, credential.provider)
            if provider is None or provider.revoke_url is None:
                continue
            try:
                found.append((provider, self.vault.open(credential.refresh or credential.access)))
            except UnreadableSecretError:
                continue
        return found

    async def forget(self, granted: list[tuple[Provider, str]]) -> None:
        """Tell the providers to forget these tokens. They are deleted here already: one that does not
        answer is only noted."""
        for provider, token in granted:
            if not await revoke(self.http, provider, token):
                log.warning("integration_revoke_failed", kind="company deleted")

    # Using a connection

    async def token(self, company_id: UUID, kind: IntegrationKind, *, refused: str | None = None) -> str:
        """An access token for the company's connection of this kind, renewed when it is about to run out.

        ``refused``: a token the provider just turned down. When it is still the one that is kept, it is
        renewed now, whatever its time says.

        Raises ``NotConnectedError`` (connect it, or connect it again) or ``ConnectionBusyError`` (the
        provider could not be reached just now).
        """
        lost: str | None = None
        async with self.db.acting_for(company_id) as session:
            row = (
                await session.execute(
                    sa.select(IntegrationCredential, Integration)
                    .join(Integration, Integration.id == IntegrationCredential.integration_id)
                    .where(Integration.company_id == company_id, Integration.kind == kind)
                    .order_by(IntegrationCredential.created_at.desc())
                    .limit(1)
                    # One at a time renews: a refresh token used twice at once can be taken for stolen.
                    .with_for_update(of=IntegrationCredential)
                )
            ).first()
            if row is None:
                name = await session.scalar(
                    sa.select(Integration.name).where(Integration.company_id == company_id, Integration.kind == kind)
                )
                raise NotConnectedError(
                    f"{name or kind.value} is not connected. Someone who manages integrations connects it in "
                    "Settings, under Integrations."
                )
            credential, integration = row
            try:
                access = self.vault.open(credential.access)
                in_time = credential.expires_at is None or credential.expires_at - utcnow() > RENEW_BEFORE
                if in_time and access != refused:
                    return access
                provider = provider_of(self.settings, credential.provider)
                if credential.refresh is None or provider is None:
                    lost = "its sign-in has run out"
                else:
                    tokens = await renew(
                        self.http, provider, refresh=self.vault.open(credential.refresh), scopes=credential.scopes
                    )
                    credential.access = self.vault.seal(tokens.access)
                    credential.refresh = self.vault.seal(tokens.refresh) if tokens.refresh else None
                    credential.expires_at = tokens.expires_at
                    return tokens.access
            except UnreadableSecretError:
                lost = "its saved sign-in can no longer be read"
            except OAuthError as problem:
                if not problem.gone:
                    raise ConnectionBusyError(problem.code) from problem
                who = PROVIDER_NAMES.get(credential.provider, credential.provider)
                lost = f"{who} ended its sign-in"
            name, integration_id = integration.name, integration.id
        await self.needs_attention(company_id, integration_id, f"{name} needs to be connected again: {lost}.")
        raise NotConnectedError(
            f"{name} needs to be connected again: {lost}. Someone who manages integrations does that in "
            "Settings, under Integrations."
        )

    async def turned_down(self, company_id: UUID, kind: IntegrationKind) -> NotConnectedError:
        """The provider refuses a token it has only just given: the connection no longer works. Says so on
        the integration and gives the error to raise."""
        async with self.db.acting_for(company_id) as session:
            integration = await session.scalar(
                sa.select(Integration).where(Integration.company_id == company_id, Integration.kind == kind)
            )
        if integration is None:  # pragma: no cover  (a token was just read for it)
            return NotConnectedError(f"{kind.value} is not connected.")
        who = PROVIDER_NAMES.get(CONNECTORS[kind].provider, "The provider")
        lost = f"{integration.name} needs to be connected again: {who} no longer accepts its sign-in."
        await self.needs_attention(company_id, integration.id, lost)
        return NotConnectedError(f"{lost} Someone who manages integrations does that in Settings, under Integrations.")

    async def used(self, company_id: UUID, kind: IntegrationKind) -> None:
        """The connection was just used and answered: keep the time, for the screen that lists it. Written at
        most once in a few minutes for each connection."""
        now = time.monotonic()
        if now - self._used.get((company_id, kind), -USED_EVERY) < USED_EVERY:
            return
        self._used[company_id, kind] = now
        async with self.db.acting_for(company_id) as session:
            await session.execute(
                sa.update(Integration)
                .where(
                    Integration.company_id == company_id,
                    Integration.kind == kind,
                    Integration.status == IntegrationStatus.CONNECTED,
                )
                .values(last_sync_at=utcnow())
            )

    async def needs_attention(self, company_id: UUID, integration_id: UUID, note: str) -> None:
        """Say on the integration that it stopped working, once, where every member sees it."""
        async with self.db.acting_for(company_id) as session:
            integration = await _get(session, company_id, integration_id, lock=True)
            if integration.status is IntegrationStatus.ATTENTION and integration.note == note:
                return
            integration.status = IntegrationStatus.ATTENTION
            integration.note = note
            await Journal(session, EngineContext(company_id=company_id, name="Opsdesk")).record(
                ActivityType.INTEGRATION,
                note,
                topic="integration.attention",
                entity_id=integration.id,
                outcome=EventTone.WARNING,
            )
            await Notifier(session, company_id).integration_attention(
                integration.id, f"{integration.name} needs attention", note, day=utcnow().date()
            )


async def _get(session: AsyncSession, company_id: UUID, integration_id: UUID, *, lock: bool = False) -> Integration:
    query = sa.select(Integration).where(Integration.company_id == company_id, Integration.id == integration_id)
    integration = await session.scalar(query.with_for_update() if lock else query)
    if integration is None:
        raise NotFoundError("This integration does not exist.")
    return integration


async def _credential(
    session: AsyncSession, integration_id: UUID, *, lock: bool = False
) -> IntegrationCredential | None:
    query = sa.select(IntegrationCredential).where(IntegrationCredential.integration_id == integration_id)
    return await session.scalar(query.with_for_update() if lock else query)
