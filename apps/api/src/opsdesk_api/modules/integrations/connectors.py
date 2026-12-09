"""Which outside systems Opsdesk can connect, and what it asks each for.

A ``Connector`` says, for one kind of integration: which provider signs the company in, which scopes are
asked for (the least that the agents' tools need), and the same in words for the person who connects it.
The tools an agent gets from a connection are in ``runtime/connections`` and listed in
``runtime.tools.CONNECTORS``.

A kind with no connector here (Tally, a local folder, an ERP) cannot be connected yet: it is shown, and
says so.
"""

from dataclasses import dataclass
from uuid import UUID

import httpx

from opsdesk_api.core.config import Settings
from opsdesk_api.core.ids import uuid7

from .enums import IntegrationKind, IntegrationStatus
from .models import Integration
from .oauth import OAuthError, Provider

GOOGLE = "google"
# Asked for with every Google connection, to say which account was connected. Google names them
# differently when it answers, so they are not among the scopes a connector insists on.
GOOGLE_IDENTITY = ("openid", "email")


@dataclass(frozen=True)
class Connector:
    kind: IntegrationKind
    provider: str
    # How it is listed for a company that has not connected it yet.
    name: str
    description: str
    # What the tools need. A connection that was given less is refused.
    scopes: tuple[str, ...]
    # The same, as the person reads it before and after connecting.
    permissions: tuple[str, ...]

    @property
    def asked(self) -> tuple[str, ...]:
        return (*GOOGLE_IDENTITY, *self.scopes) if self.provider == GOOGLE else self.scopes


CONNECTORS: dict[IntegrationKind, Connector] = {
    connector.kind: connector
    for connector in (
        Connector(
            IntegrationKind.GMAIL,
            GOOGLE,
            name="Gmail",
            description="Read invoices, orders and enquiries from a mailbox, and save reply drafts.",
            scopes=(
                "https://www.googleapis.com/auth/gmail.readonly",
                "https://www.googleapis.com/auth/gmail.compose",
            ),
            permissions=(
                "Read the messages and attachments of this mailbox",
                "Save drafts in this mailbox",
                "Send a message only after a person approved it",
            ),
        ),
        Connector(
            IntegrationKind.SHEETS,
            GOOGLE,
            name="Google Sheets",
            description="Read order books, rosters and request forms. Add rows and write reports.",
            scopes=("https://www.googleapis.com/auth/spreadsheets",),
            permissions=(
                "Read the spreadsheets of this account",
                "Add and change rows in them",
                "No access to other Drive files",
            ),
        ),
    )
}

PROVIDER_NAMES = {GOOGLE: "Google"}


@dataclass(frozen=True)
class GoogleAddresses:
    authorize: str = "https://accounts.google.com/o/oauth2/v2/auth"
    token: str = "https://oauth2.googleapis.com/token"  # noqa: S105  an address, not a secret
    revoke: str = "https://oauth2.googleapis.com/revoke"
    userinfo: str = "https://openidconnect.googleapis.com/v1/userinfo"
    gmail: str = "https://gmail.googleapis.com/gmail/v1"
    sheets: str = "https://sheets.googleapis.com/v4/spreadsheets"

    @classmethod
    def of(cls, settings: Settings) -> "GoogleAddresses":
        base = settings.integration_base_urls.get(GOOGLE)
        if not base:
            return cls()
        # A stand-in serves everything from one address (tests).
        base = base.rstrip("/")
        return cls(
            authorize=f"{base}/o/oauth2/v2/auth",
            token=f"{base}/token",
            revoke=f"{base}/revoke",
            userinfo=f"{base}/v1/userinfo",
            gmail=f"{base}/gmail/v1",
            sheets=f"{base}/v4/spreadsheets",
        )


def provider_of(settings: Settings, key: str) -> Provider | None:
    """Opsdesk's registration with a provider on this server. None: there is none, so nothing of that
    provider can be connected here."""
    if key == GOOGLE and settings.google_client_id and settings.google_client_secret:
        addresses = GoogleAddresses.of(settings)
        return Provider(
            key=GOOGLE,
            name=PROVIDER_NAMES[GOOGLE],
            authorize_url=addresses.authorize,
            token_url=addresses.token,
            revoke_url=addresses.revoke,
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret.get_secret_value(),
            # offline: a refresh token, so the connection outlasts the hour an access token lives.
            # consent: Google gives a refresh token only when the person is asked, also the second time.
            consent={"access_type": "offline", "prompt": "consent", "include_granted_scopes": "false"},
        )
    return None


def setup_problem(settings: Settings, kind: IntegrationKind, name: str) -> str | None:
    """Why this kind cannot be connected on this server, as a sentence. None: it can."""
    connector = CONNECTORS.get(kind)
    if connector is None:
        return f"{name} cannot be connected from Opsdesk yet."
    if provider_of(settings, connector.provider) is None:
        provider = PROVIDER_NAMES[connector.provider]
        return f"Opsdesk is not registered with {provider} on this server yet, so {name} cannot be connected."
    return None


def unconnected(company_id: UUID) -> list[Integration]:
    """What a new company can connect: one integration per connector, not connected."""
    return [
        Integration(
            id=uuid7(),
            company_id=company_id,
            kind=connector.kind,
            name=connector.name,
            description=connector.description,
            status=IntegrationStatus.NOT_CONNECTED,
            permissions=list(connector.permissions),
        )
        for connector in CONNECTORS.values()
    ]


async def account_of(http: httpx.AsyncClient, settings: Settings, connector: Connector, access: str) -> str:
    """Which account the tokens belong to, as the person knows it: the mailbox's address."""
    if connector.provider != GOOGLE:  # pragma: no cover  (no other provider yet)
        raise OAuthError("unknown_provider")
    try:
        response = await http.get(GoogleAddresses.of(settings).userinfo, headers={"Authorization": f"Bearer {access}"})
        email = response.json().get("email") if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError) as error:
        raise OAuthError("unreachable") from error
    if not isinstance(email, str) or "@" not in email:
        raise OAuthError("no_account")
    return email[:320]
