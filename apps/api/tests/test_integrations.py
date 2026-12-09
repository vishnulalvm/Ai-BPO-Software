"""Connecting a company's account at a provider: the way there and back, keeping it alive, ending it."""

import time
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.models import Membership, User
from opsdesk_api.modules.integrations import oauth
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.models import Integration, IntegrationCredential
from opsdesk_api.modules.integrations.service import ConnectionBusyError, Connections, NotConnectedError

from .conftest import Member, add_member
from .connections import APP, CALLBACK, GOOGLE, FakeGoogle, come_back, connect, connected, integration

pytestmark = pytest.mark.usefixtures("clean_database")

GMAIL = IntegrationKind.GMAIL
SETTINGS = "Someone who manages integrations does that in Settings, under Integrations."


@pytest.fixture
def google(app: FastAPI, settings: Settings) -> FakeGoogle:
    return connected(app, settings)


@pytest.fixture
async def vera(demo: Member, admin_db: Database) -> Member:
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)
    return demo.as_("vera")


@pytest.fixture
async def ravi(demo: Member, admin_db: Database) -> Member:
    """An admin: may manage integrations."""
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.ADMIN)
    return demo.as_("ravi")


async def credential(db: Database, integration_id: str) -> IntegrationCredential | None:
    async with db.session() as session:
        query = sa.select(IntegrationCredential).where(IntegrationCredential.integration_id == UUID(integration_id))
        return await session.scalar(query)


async def begin(member: Member, google: FakeGoogle, kind: IntegrationKind = GMAIL) -> tuple[dict[str, Any], str, str]:
    """Ask to connect and sign in at Google. Gives the integration, the state and the code to come back with."""
    one = await integration(member, kind)
    url = (await member.post(f"/integrations/{one['id']}/connect"))["url"]
    return one, parse_qs(urlsplit(url).query)["state"][0], google.sign_in(url)


# What can be connected


async def test_an_integration_says_whether_it_can_be_connected_here(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    gmail, erp = await integration(demo), await integration(demo, IntegrationKind.ERP)

    assert (gmail["status"], gmail["account"], gmail["connectable"]) == ("not_connected", None, False)
    assert gmail["setup"] == "Opsdesk is not registered with Google on this server yet, so Gmail cannot be connected."
    assert (gmail["way"], erp["way"]) == ("account", None)
    assert (erp["connectable"], erp["setup"]) == (False, "Generic ERP cannot be connected from Opsdesk yet.")
    refused = await demo.post(f"/integrations/{gmail['id']}/connect", expect=409)
    assert refused["detail"] == gmail["setup"]

    connected(app, settings)

    gmail, erp = await integration(demo), await integration(demo, IntegrationKind.ERP)
    assert (gmail["connectable"], gmail["setup"], erp["connectable"]) == (True, None, False)
    assert (await demo.post(f"/integrations/{erp['id']}/connect", expect=409))["detail"] == erp["setup"]


async def test_a_new_company_lists_what_it_can_connect(acme: Member) -> None:
    listed = await acme.get("/integrations")

    assert [(one["kind"], one["status"], one["account"]) for one in listed] == [
        ("gmail", "not_connected", None),
        ("sheets", "not_connected", None),
        ("folders", "not_connected", None),
        ("excel", "not_connected", None),
        ("tally", "not_connected", None),
    ]
    assert listed[0]["permissions"][0] == "Read the messages and attachments of this mailbox"


# The way there and back


async def test_connecting_sends_the_person_to_the_provider_and_keeps_what_comes_back(
    demo: Member, google: FakeGoogle, admin_db: Database, app: FastAPI
) -> None:
    gmail = await integration(demo)

    url = (await demo.post(f"/integrations/{gmail['id']}/connect"))["url"]

    address, asked = urlsplit(url), {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
    assert f"{address.scheme}://{address.netloc}{address.path}" == f"{GOOGLE}/o/oauth2/v2/auth"
    assert (asked["client_id"], asked["redirect_uri"], asked["response_type"]) == ("opsdesk-client", CALLBACK, "code")
    assert asked["scope"].split() == [
        "openid",
        "email",
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.compose",
    ]
    # A refresh token, so the connection outlasts an hour; and a code only this server can redeem.
    assert (asked["access_type"], asked["prompt"], asked["code_challenge_method"]) == ("offline", "consent", "S256")
    assert "opsdesk-client-secret" not in url
    assert str(demo.company_id) not in asked["state"]  # what travels with the person is sealed

    back = await come_back(demo, state=asked["state"], code=google.sign_in(url))

    assert back == {"section": "integrations", "connect": "connected", "integration": gmail["id"]}
    assert google.paths() == ["/token", "/v1/userinfo"]
    sent = google.form()
    assert (sent["grant_type"], sent["code"], sent["redirect_uri"]) == ("authorization_code", "the-code", CALLBACK)
    now = await integration(demo)
    assert (now["status"], now["account"], now["note"]) == ("connected", "accounts@northstar.example", None)
    assert now["lastSyncAt"] is not None
    assert now["permissions"][0] == "Read the messages and attachments of this mailbox"
    # The tokens are kept sealed, and no answer carries one.
    kept = await credential(admin_db, gmail["id"])
    assert kept is not None
    assert kept.provider == "google"
    assert "access-1" not in kept.access
    assert kept.refresh is not None
    assert "refresh-1" not in kept.refresh
    assert (app.state.vault.open(kept.access), app.state.vault.open(kept.refresh)) == ("access-1", "refresh-1")
    assert "https://www.googleapis.com/auth/gmail.readonly" in kept.scopes
    assert "access-1" not in str(now)
    assert "refresh-1" not in str(now)
    assert (await demo.get("/activity"))["items"][0]["message"] == "Asha connected Gmail (accounts@northstar.example)"


async def test_connecting_again_replaces_what_was_kept(
    demo: Member, google: FakeGoogle, admin_db: Database, app: FastAPI
) -> None:
    gmail = await connect(demo, google)
    google.email = "billing@northstar.example"

    again = await connect(demo, google)

    assert again["account"] == "billing@northstar.example"
    kept = await credential(admin_db, gmail["id"])
    assert kept is not None
    assert app.state.vault.open(kept.access) == "access-2"
    assert (await demo.get("/activity"))["items"][0]["message"] == "Asha reconnected Gmail (billing@northstar.example)"


@pytest.mark.parametrize(("error", "result"), [("access_denied", "denied"), ("server_error", "failed"), ("", "failed")])
async def test_a_person_who_does_not_agree_connects_nothing(
    demo: Member, google: FakeGoogle, admin_db: Database, error: str, result: str
) -> None:
    gmail, state, _ = await begin(demo, google)

    back = await come_back(demo, state=state, error=error)

    assert back == {"section": "integrations", "connect": result, "integration": gmail["id"]}
    assert google.requests == []
    assert (await integration(demo))["status"] == "not_connected"
    assert await credential(admin_db, gmail["id"]) is None


async def test_a_state_that_is_old_or_not_ours_connects_nothing(demo: Member, google: FakeGoogle, app: FastAPI) -> None:
    _, state, code = await begin(demo, google)
    claims = app.state.vault.open(state).encode()
    old = app.state.vault._fernet.encrypt_at_time(claims, int(time.time()) - 601).decode()

    for bad in (old, state[:-4] + "AAAA", "", "x" * 80):
        assert await come_back(demo, state=bad, code=code) == {"section": "integrations", "connect": "expired"}

    assert google.requests == []
    assert (await integration(demo))["status"] == "not_connected"


async def test_a_code_the_provider_refuses_connects_nothing(
    demo: Member, google: FakeGoogle, admin_db: Database
) -> None:
    gmail, state, _ = await begin(demo, google)

    assert (await come_back(demo, state=state, code="made-up"))["connect"] == "failed"
    google.down = httpx.ConnectError("no route")
    assert (await come_back(demo, state=state, code="the-code"))["connect"] == "failed"
    google.down = 503
    assert (await come_back(demo, state=state, code="the-code"))["connect"] == "failed"

    assert await credential(admin_db, gmail["id"]) is None
    assert (await integration(demo))["status"] == "not_connected"


async def test_half_a_permission_is_no_connection(demo: Member, google: FakeGoogle, admin_db: Database) -> None:
    gmail, state, code = await begin(demo, google)
    # The person unticked "save drafts" on Google's screen.
    google.grants = (
        "openid https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/gmail.readonly"
    )

    back = await come_back(demo, state=state, code=code)

    assert back["connect"] == "partial"
    assert google.revoked == ["refresh-1"]  # what was given is handed back
    assert await credential(admin_db, gmail["id"]) is None
    assert (await integration(demo))["status"] == "not_connected"


async def test_an_account_that_cannot_be_named_is_not_connected(
    demo: Member, google: FakeGoogle, admin_db: Database
) -> None:
    gmail, state, code = await begin(demo, google)
    google.email = ""

    assert (await come_back(demo, state=state, code=code))["connect"] == "failed"

    assert google.revoked == ["refresh-1"]
    assert await credential(admin_db, gmail["id"]) is None


async def test_connecting_needs_a_role_that_manages_integrations(
    demo: Member, vera: Member, ravi: Member, google: FakeGoogle, admin_db: Database
) -> None:
    gmail = await integration(vera)
    for method in ("connect", "disconnect"):
        refused = await vera.post(f"/integrations/{gmail['id']}/{method}", expect=403)
        assert refused["permission"] == "integrations.manage"

    # Ravi begins, and loses the role before he is back from Google.
    _, state, code = await begin(ravi, google)
    async with admin_db.session() as session:
        ravi_id = await session.scalar(sa.select(User.id).where(User.email == "ravi@example.com"))
        await session.execute(
            sa.update(Membership)
            .where(Membership.user_id == ravi_id, Membership.company_id == demo.company_id)
            .values(role=Role.VIEWER)
        )

    assert (await come_back(ravi, state=state, code=code))["connect"] == "forbidden"
    assert google.requests == []
    assert await credential(admin_db, gmail["id"]) is None


async def test_an_integration_of_another_company_is_not_found(demo: Member, acme: Member, google: FakeGoogle) -> None:
    theirs = await integration(acme)

    await demo.post(f"/integrations/{theirs['id']}/connect", expect=404)
    await demo.post(f"/integrations/{theirs['id']}/disconnect", expect=404)


# Ending it


async def test_disconnecting_deletes_the_tokens_and_tells_the_provider(
    demo: Member, google: FakeGoogle, admin_db: Database
) -> None:
    gmail = await connect(demo, google)

    ended = await demo.post(f"/integrations/{gmail['id']}/disconnect")

    assert (ended["status"], ended["account"], ended["lastSyncAt"], ended["connectable"]) == (
        "not_connected",
        None,
        None,
        True,
    )
    assert google.revoked == ["refresh-1"]
    assert await credential(admin_db, gmail["id"]) is None
    assert (await demo.get("/activity"))["items"][0]["message"] == (
        "Asha disconnected Gmail (accounts@northstar.example)"
    )
    # Once more changes nothing and says nothing.
    await demo.post(f"/integrations/{gmail['id']}/disconnect")
    assert len(google.revoked) == 1
    assert (await demo.get("/activity"))["items"][0]["message"].startswith("Asha disconnected")


async def test_disconnecting_works_when_the_provider_does_not_answer(
    demo: Member, google: FakeGoogle, admin_db: Database
) -> None:
    gmail = await connect(demo, google)
    google.revoke_works = False

    assert (await demo.post(f"/integrations/{gmail['id']}/disconnect"))["status"] == "not_connected"
    assert await credential(admin_db, gmail["id"]) is None

    await connect(demo, google)
    google.down = httpx.ConnectError("no route")
    assert (await demo.post(f"/integrations/{gmail['id']}/disconnect"))["status"] == "not_connected"


# Using a connection


async def expire(db: Database, integration_id: str, *, seconds: int = 30) -> None:
    """The access token has this long left."""
    async with db.session() as session:
        await session.execute(
            sa.update(IntegrationCredential)
            .where(IntegrationCredential.integration_id == UUID(integration_id))
            .values(expires_at=utcnow() + timedelta(seconds=seconds))
        )


async def test_a_token_is_handed_out_and_renewed_before_it_runs_out(
    demo: Member, google: FakeGoogle, admin_db: Database, app: FastAPI
) -> None:
    connections: Connections = app.state.connections
    gmail = await connect(demo, google)

    assert await connections.token(demo.company_id, GMAIL) == "access-1"
    assert google.paths() == ["/token", "/v1/userinfo"]  # nothing was asked of Google for that

    await expire(admin_db, gmail["id"])

    assert await connections.token(demo.company_id, GMAIL) == "access-2"
    sent = google.form()
    assert (sent["grant_type"], sent["refresh_token"]) == ("refresh_token", "refresh-1")
    kept = await credential(admin_db, gmail["id"])
    assert kept is not None
    assert kept.refresh is not None
    # Google gives no new refresh token when it renews: the old one stays.
    assert (app.state.vault.open(kept.access), app.state.vault.open(kept.refresh)) == ("access-2", "refresh-1")
    assert kept.expires_at is not None
    assert kept.expires_at > utcnow() + timedelta(minutes=50)
    assert await connections.token(demo.company_id, GMAIL) == "access-2"


async def test_a_connection_the_provider_ended_says_so_everywhere(
    demo: Member, google: FakeGoogle, admin_db: Database, app: FastAPI
) -> None:
    connections: Connections = app.state.connections
    gmail = await connect(demo, google)
    await expire(admin_db, gmail["id"])
    google.refresh_tokens.clear()  # the person removed Opsdesk in their Google account

    with pytest.raises(NotConnectedError) as lost:
        await connections.token(demo.company_id, GMAIL)

    note = "Gmail needs to be connected again: Google ended its sign-in."
    assert lost.value.reason == f"{note} {SETTINGS}"
    now = await integration(demo)
    assert (now["status"], now["note"], now["account"]) == ("attention", note, "accounts@northstar.example")
    line = (await demo.get("/activity"))["items"][0]
    assert (line["message"], line["outcome"], line["type"]) == (note, "warning", "integration")
    # Said once, however often it is tried.
    with pytest.raises(NotConnectedError):
        await connections.token(demo.company_id, GMAIL)
    assert [one["message"] for one in (await demo.get("/activity"))["items"]].count(note) == 1

    # Connecting again clears it.
    again = await connect(demo, google)
    assert (again["status"], again["note"]) == ("connected", None)
    assert await connections.token(demo.company_id, GMAIL) == "access-2"


async def test_a_provider_that_cannot_be_reached_is_not_a_lost_connection(
    demo: Member, google: FakeGoogle, admin_db: Database, app: FastAPI
) -> None:
    connections: Connections = app.state.connections
    gmail = await connect(demo, google)
    await expire(admin_db, gmail["id"])

    for down in (httpx.ReadTimeout("slow"), 503):
        google.down = down
        with pytest.raises(ConnectionBusyError):
            await connections.token(demo.company_id, GMAIL)

    assert (await integration(demo))["status"] == "connected"
    google.down = None
    assert await connections.token(demo.company_id, GMAIL) == "access-2"


async def test_asking_for_a_token_without_a_connection_says_what_to_do(
    demo: Member, google: FakeGoogle, admin_db: Database, app: FastAPI
) -> None:
    connections: Connections = app.state.connections

    with pytest.raises(NotConnectedError) as none:
        await connections.token(demo.company_id, GMAIL)
    assert none.value.reason == (
        "Gmail is not connected. Someone who manages integrations connects it in Settings, under Integrations."
    )

    # A token that ran out and cannot be renewed: Google gave no refresh token.
    gmail = await connect(demo, google)
    async with admin_db.session() as session:
        await session.execute(sa.update(IntegrationCredential).values(refresh=None))
    await expire(admin_db, gmail["id"])
    with pytest.raises(NotConnectedError) as over:
        await connections.token(demo.company_id, GMAIL)
    assert over.value.reason == f"Gmail needs to be connected again: its sign-in has run out. {SETTINGS}"

    # Tokens sealed with a key this server no longer has.
    await connect(demo, google)
    async with admin_db.session() as session:
        await session.execute(sa.update(IntegrationCredential).values(access="gAAAAA-not-ours"))
    with pytest.raises(NotConnectedError) as unreadable:
        await connections.token(demo.company_id, GMAIL)
    assert "its saved sign-in can no longer be read" in unreadable.value.reason
    # And such a connection can still be ended.
    assert (await demo.post(f"/integrations/{gmail['id']}/disconnect"))["status"] == "not_connected"


async def test_a_deleted_integration_takes_its_tokens_with_it(
    demo: Member, google: FakeGoogle, admin_db: Database
) -> None:
    gmail = await connect(demo, google)

    async with admin_db.session() as session:
        await session.execute(sa.delete(Integration).where(Integration.id == UUID(gmail["id"])))

    assert await credential(admin_db, gmail["id"]) is None


# The pieces


def test_a_challenge_is_made_from_its_verifier() -> None:
    verifier, challenge = oauth.pkce()
    other, _ = oauth.pkce()

    assert len(verifier) >= 43
    assert verifier != other
    assert len(challenge) == 43
    assert "=" not in challenge


async def test_what_a_provider_answers_is_read_with_care() -> None:
    provider = oauth.Provider("p", "P", "https://p.test/auth", "https://p.test/token", None, "id", "secret")
    answers: list[httpx.Response] = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: answers.pop(0)))
    asked = ("read", "write")

    # No scope in the answer: what was asked for was given. No lifetime: it is not known.
    answers.append(httpx.Response(200, json={"access_token": "a"}))
    tokens = await oauth.exchange(http, provider, code="c", verifier="v", redirect_uri="https://app.test", asked=asked)
    assert (tokens.access, tokens.refresh, tokens.expires_at, tokens.scopes) == ("a", None, None, asked)
    assert "secret" not in repr(provider)
    assert "'a'" not in repr(tokens)

    # A provider that rotates refresh tokens gives a new one.
    answers.append(httpx.Response(200, json={"access_token": "b", "refresh_token": "r2", "expires_in": "3600"}))
    renewed = await oauth.renew(http, provider, refresh="r1", scopes=asked)
    assert renewed.refresh == "r2"
    assert renewed.expires_at is not None

    for answer, code, gone in (
        (httpx.Response(200, json={"token_type": "Bearer"}), "no_access_token", False),
        (httpx.Response(200, text="<html>"), "http_200", False),
        (httpx.Response(502, text="Bad gateway"), "http_502", False),
        (httpx.Response(400, json={"error": "invalid_grant"}), "invalid_grant", True),
        (httpx.Response(500, json={"message": "boom"}), "http_500", False),
    ):
        answers.append(answer)
        with pytest.raises(oauth.OAuthError) as problem:
            await oauth.renew(http, provider, refresh="r1", scopes=asked)
        assert (problem.value.code, problem.value.gone) == (code, gone)

    # No address to revoke at: nothing is asked.
    assert await oauth.revoke(http, provider, "r1") is False
    assert answers == []


def test_the_registration_with_a_provider_is_whole_or_absent(settings: Settings) -> None:
    half = settings.model_dump() | {"google_client_id": "id"}
    with pytest.raises(ValidationError, match="OPSDESK_GOOGLE_CLIENT_ID and OPSDESK_GOOGLE_CLIENT_SECRET go together"):
        Settings(_env_file=None, **half)
    stand_in = half | {
        "google_client_secret": SecretStr("s"),
        "integration_base_urls": {"google": "http://localhost:1"},
        "env": "production",
        "secrets_key": SecretStr("x"),
        "files_bucket": "b",
    }
    with pytest.raises(ValidationError, match="OPSDESK_INTEGRATION_BASE_URLS is for tests"):
        Settings(_env_file=None, **stand_in)
    whole = half | {"google_client_secret": SecretStr("s"), "app_url": f"{APP}/"}
    assert Settings(_env_file=None, **whole).web_url == APP
