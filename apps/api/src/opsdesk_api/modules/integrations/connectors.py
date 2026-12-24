"""Which outside systems Opsdesk can connect, and what it asks each for.

A ``Connector`` says, for one kind of integration: which provider signs the company in, which scopes are
asked for (the least that the agents' tools need), and the same in words for the person who connects it.
The tools an agent gets from a connection are in ``runtime/connections`` and listed in
``runtime.tools.CONNECTORS``.

A kind with no connector here (Tally, a local folder, an ERP) cannot be connected yet: it is shown, and
says so.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import httpx

from opsdesk_api.core.config import Settings
from opsdesk_api.core.ids import uuid7

from .enums import IntegrationKind, IntegrationStatus
from .models import Integration
from .oauth import OAuthError, Provider

GOOGLE = "google"
MICROSOFT = "microsoft"
# Asked for with every connection of a provider, besides what the tools need: at Google to say which
# account was connected, at Microsoft for that and for a refresh token. The providers name them differently
# when they answer, or not at all, so they are not among the scopes a connector insists on.
ALSO_ASKED = {GOOGLE: ("openid", "email"), MICROSOFT: ("offline_access", "User.Read")}
# Microsoft may answer with a scope's full name.
GRAPH_SCOPE = "https://graph.microsoft.com/"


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
        return (*ALSO_ASKED.get(self.provider, ()), *self.scopes)

    def given(self, scopes: Sequence[str]) -> bool:
        """Whether what the person agreed to covers what the tools need."""
        if self.provider == MICROSOFT:
            have = {scope.removeprefix(GRAPH_SCOPE).casefold() for scope in scopes}
            return {scope.casefold() for scope in self.scopes} <= have
        return set(self.scopes) <= set(scopes)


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
        Connector(
            IntegrationKind.EXCEL,
            MICROSOFT,
            name="Microsoft Excel",
            description="Work with workbooks stored in the OneDrive of a Microsoft 365 work account.",
            # The least that reads and writes a workbook. It covers the account's own files, not the files
            # other people shared with it (that is Files.ReadWrite.All).
            scopes=("Files.ReadWrite",),
            permissions=(
                "Read and change the files in this account's OneDrive (Opsdesk opens Excel workbooks only)",
                "Add rows and change cells in those workbooks",
                "No access to mail, or to files other people shared with this account",
            ),
        ),
    )
}

PROVIDER_NAMES = {GOOGLE: "Google", MICROSOFT: "Microsoft"}


@dataclass(frozen=True)
class GoogleAddresses:
    authorize: str = "https://accounts.google.com/o/oauth2/v2/auth"
    token: str = "https://oauth2.googleapis.com/token"  # noqa: S105  an address, not a secret
    revoke: str = "https://oauth2.googleapis.com/revoke"
    userinfo: str = "https://openidconnect.googleapis.com/v1/userinfo"
    gmail: str = "https://gmail.googleapis.com/gmail/v1"
    # Where a message with files goes: the same API, for bodies too large for its JSON.
    gmail_upload: str = "https://gmail.googleapis.com/upload/gmail/v1"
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
            gmail_upload=f"{base}/upload/gmail/v1",
            sheets=f"{base}/v4/spreadsheets",
        )


@dataclass(frozen=True)
class MicrosoftAddresses:
    authorize: str
    token: str
    graph: str = "https://graph.microsoft.com/v1.0"

    @classmethod
    def of(cls, settings: Settings) -> "MicrosoftAddresses":
        base = (settings.integration_base_urls.get(MICROSOFT) or "").rstrip("/")
        sign_in = f"{base or 'https://login.microsoftonline.com'}/{settings.microsoft_tenant}/oauth2/v2.0"
        if not base:
            return cls(authorize=f"{sign_in}/authorize", token=f"{sign_in}/token")
        # A stand-in serves everything from one address (tests).
        return cls(authorize=f"{sign_in}/authorize", token=f"{sign_in}/token", graph=f"{base}/v1.0")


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
    if key == MICROSOFT and settings.microsoft_client_id and settings.microsoft_client_secret:
        microsoft = MicrosoftAddresses.of(settings)
        return Provider(
            key=MICROSOFT,
            name=PROVIDER_NAMES[MICROSOFT],
            authorize_url=microsoft.authorize,
            token_url=microsoft.token,
            # Microsoft has no address to revoke a token at. Disconnecting deletes the tokens here.
            revoke_url=None,
            client_id=settings.microsoft_client_id,
            client_secret=settings.microsoft_client_secret.get_secret_value(),
            # The person picks the account, also when the browser is signed in to another one.
            consent={"prompt": "select_account", "response_mode": "query"},
        )
    return None


# The kinds that are not an account at a provider: the company's office computer brings them, once Opsdesk
# Connector runs there and is paired (``modules.devices``).
BY_COMPUTER: dict[IntegrationKind, tuple[str, str, tuple[str, ...]]] = {
    IntegrationKind.TALLY: (
        "Tally",
        "Look up ledgers, vouchers and stock in the company's books, and post vouchers after approval.",
        (
            "Read ledgers, vouchers and stock items of the company that is open in Tally",
            "Post purchase, sales, payment, receipt and journal vouchers",
            "Nothing in Tally is changed or deleted, and no other company's books are opened",
        ),
    ),
    IntegrationKind.FOLDERS: (
        "Local folders",
        "Take in files that are put in the office's shared folders, and save files there.",
        (
            "Read the files in the folders that were shared at the office computer",
            "Save new files in those folders",
            "No other folder is opened, and no file is changed or deleted",
        ),
    ),
}


def way_of(kind: IntegrationKind) -> str | None:
    """How this kind is connected: by signing in to an "account", through the office "computer", or not
    at all yet (None)."""
    if kind in BY_COMPUTER:
        return "computer"
    return "account" if kind in CONNECTORS else None


def setup_problem(settings: Settings, kind: IntegrationKind, name: str) -> str | None:
    """Why this kind cannot be connected on this server, as a sentence. None: it can."""
    if kind in BY_COMPUTER:
        return None
    connector = CONNECTORS.get(kind)
    if connector is None:
        return f"{name} cannot be connected from Opsdesk yet."
    if provider_of(settings, connector.provider) is None:
        provider = PROVIDER_NAMES[connector.provider]
        return f"Opsdesk is not registered with {provider} on this server yet, so {name} cannot be connected."
    return None


def unconnected(company_id: UUID) -> list[Integration]:
    """What a new company can connect: one integration per connector, not connected."""
    accounts = [
        (connector.kind, connector.name, connector.description, connector.permissions)
        for connector in CONNECTORS.values()
    ]
    computer = [(kind, *words) for kind, words in BY_COMPUTER.items()]
    return [
        Integration(
            id=uuid7(),
            company_id=company_id,
            kind=kind,
            name=name,
            description=description,
            status=IntegrationStatus.NOT_CONNECTED,
            permissions=list(permissions),
        )
        for kind, name, description, permissions in [*accounts, *computer]
    ]


async def account_of(http: httpx.AsyncClient, settings: Settings, connector: Connector, access: str) -> str:
    """Which account the tokens belong to, as the person knows it: the mailbox's address, or the name
    they sign in to Microsoft with."""
    headers = {"Authorization": f"Bearer {access}"}
    try:
        if connector.provider == MICROSOFT:
            url = f"{MicrosoftAddresses.of(settings).graph}/me"
            response = await http.get(url, params={"$select": "mail,userPrincipalName"}, headers=headers)
            me = response.json() if response.status_code == 200 else {}
            email = me.get("mail") or me.get("userPrincipalName")
        else:
            response = await http.get(GoogleAddresses.of(settings).userinfo, headers=headers)
            email = response.json().get("email") if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError) as error:
        raise OAuthError("unreachable") from error
    if not isinstance(email, str) or "@" not in email:
        raise OAuthError("no_account")
    return email[:320]
