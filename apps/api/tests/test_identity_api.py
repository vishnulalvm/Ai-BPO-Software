"""Sign-in, companies, members and invitations through the HTTP API, with the app on its restricted role."""

import asyncio
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from httpx import AsyncClient

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.models import Company, CompanySettings, Invitation, Membership, User
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.invitation_email import ClerkInvitationMailer, NoInvitationMailer, invitation_mailer

from .conftest import TokenSigner

pytestmark = pytest.mark.usefixtures("clean_database")
V1 = "/api/v1"


class Api:
    """Calls the API as one of several signed-in people."""

    def __init__(self, client: AsyncClient, signer: TokenSigner) -> None:
        self.client = client
        self.signer = signer

    async def call(
        self, method: str, path: str, who: str, company: object = None, json: Any = None, **claims: Any
    ) -> httpx.Response:
        headers = self.signer.headers(f"user_{who}", company_id=company, **claims)
        return await self.client.request(method, f"{V1}{path}", headers=headers, json=json)

    async def me(self, who: str, **claims: Any) -> dict[str, Any]:
        response = await self.call("GET", "/me", who, **claims)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def create_company(self, who: str, name: str = "Acme Traders") -> str:
        response = await self.call("POST", "/companies", who, json={"name": name})
        assert response.status_code == 201, response.text
        company_id: str = response.json()["company"]["id"]
        return company_id

    async def add_member(self, owner: str, company: str, who: str, role: str) -> str:
        """Invite someone and have them sign in. Returns their user id."""
        response = await self.call(
            "POST", "/invitations", owner, company, json={"email": f"{who}@example.com", "role": role}
        )
        assert response.status_code == 201, response.text
        user_id: str = (await self.me(who))["user"]["id"]
        return user_id


@pytest.fixture
def api(client: AsyncClient, signer: TokenSigner, migrated: None) -> Api:
    return Api(client, signer)


# Sign-in


async def test_requests_without_a_token_are_refused(client: AsyncClient, migrated: None) -> None:
    for method, path in (("GET", "/me"), ("POST", "/companies"), ("GET", "/company"), ("GET", "/members")):
        response = await client.request(method, f"{V1}{path}")
        assert response.status_code == 401, path
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json()["type"] == "/problems/unauthorized"


async def test_a_bad_token_is_refused_without_saying_why(client: AsyncClient, signer: TokenSigner) -> None:
    response = await client.get(f"{V1}/me", headers=signer.headers(iss="https://evil.example.com"))
    assert response.status_code == 401
    body = response.json()
    assert body["type"] == "/problems/invalid-token"
    assert "detail" not in body


async def test_first_sign_in_creates_the_user(api: Api, admin_db: Database) -> None:
    body = await api.me("asha", name="Asha Rao")
    assert body["memberships"] == []
    assert body["user"]["email"] == "asha@example.com"
    assert body["user"]["name"] == "Asha Rao"

    again = await api.me("asha", name="Asha R. Rao")
    assert again["user"]["id"] == body["user"]["id"]
    assert again["user"]["name"] == "Asha R. Rao"  # follows the identity provider

    async with admin_db.session() as session:
        users = (await session.scalars(sa.select(User))).all()
    assert [(u.external_auth_id, u.email) for u in users] == [("user_asha", "asha@example.com")]


async def test_first_requests_arriving_together_create_one_user(api: Api, admin_db: Database) -> None:
    bodies = await asyncio.gather(*(api.me("asha") for _ in range(5)))
    assert len({body["user"]["id"] for body in bodies}) == 1
    async with admin_db.session() as session:
        assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 1


async def test_sign_in_links_a_user_row_that_was_waiting(api: Api, admin_db: Database) -> None:
    """The demo owner exists before anyone signs in. The first verified sign-in with that address claims it."""
    async with admin_db.session() as session:
        company = Company(slug="northstar", name="Northstar Distribution")
        user = User(email="Meera@Northstar.example", name="Meera Kulkarni")
        session.add_all([company, user])
        await session.flush()
        session.add(Membership(user_id=user.id, company_id=company.id, role=Role.OWNER, title="Operations manager"))

    body = await api.me("meera", email="meera@northstar.example", name=None)
    assert body["user"]["id"] == str(user.id)
    assert body["user"]["name"] == "Meera Kulkarni"
    (membership,) = body["memberships"]
    assert membership["company"]["slug"] == "northstar"
    assert (membership["role"], membership["title"]) == ("owner", "Operations manager")
    assert "company.delete" in membership["permissions"]


async def test_an_unverified_email_cannot_sign_in_or_claim_a_row(api: Api, admin_db: Database) -> None:
    async with admin_db.session() as session:
        session.add(User(email="meera@northstar.example", name="Meera Kulkarni"))

    response = await api.call("GET", "/me", "mallory", email="meera@northstar.example", email_verified=False)
    assert response.status_code == 403
    assert response.json()["type"] == "/problems/email-not-verified"

    async with admin_db.session() as session:
        user = await session.scalar(sa.select(User))
    assert user is not None
    assert user.external_auth_id is None


async def test_an_email_that_belongs_to_another_account_is_refused(api: Api) -> None:
    await api.me("asha")
    response = await api.call("GET", "/me", "impostor", email="asha@example.com")
    assert response.status_code == 409


async def test_a_token_without_an_email_explains_the_missing_setup(api: Api) -> None:
    response = await api.call("GET", "/me", "asha", email=None)
    assert response.status_code == 401
    body = response.json()
    assert body["type"] == "/problems/token-missing-email"
    assert "Clerk session token" in body["detail"]


async def test_a_known_user_needs_only_the_subject(api: Api) -> None:
    first = await api.me("asha")
    later = await api.me("asha", email=None, email_verified=None, name=None)
    assert later["user"] == first["user"]


async def test_an_email_change_at_the_provider_is_followed_unless_taken(api: Api) -> None:
    await api.me("asha")
    await api.me("ravi")
    assert (await api.me("asha", email="asha@new.example"))["user"]["email"] == "asha@new.example"
    assert (await api.me("asha", email="ravi@example.com"))["user"]["email"] == "asha@new.example"
    assert (await api.me("asha", email="unverified@new.example", email_verified=False))["user"]["email"] == (
        "asha@new.example"
    )


# Companies


async def test_creating_a_company_makes_the_user_its_owner(api: Api, admin_db: Database) -> None:
    response = await api.call("POST", "/companies", "asha", json={"name": "  Om Sai Hardware Pvt. Ltd. "})
    assert response.status_code == 201
    body = response.json()
    assert body["company"]["name"] == "Om Sai Hardware Pvt. Ltd."
    assert body["company"]["slug"] == "om-sai-hardware-pvt-ltd"
    assert (body["company"]["timezone"], body["company"]["currency"]) == ("Asia/Kolkata", "INR")
    assert body["role"] == "owner"

    me = await api.me("asha")
    assert [m["company"]["id"] for m in me["memberships"]] == [body["company"]["id"]]
    async with admin_db.session() as session:
        settings = await session.scalar(sa.select(CompanySettings))
    assert settings is not None
    assert str(settings.company_id) == body["company"]["id"]


async def test_two_companies_with_the_same_name_get_different_addresses(api: Api) -> None:
    first = await api.call("POST", "/companies", "asha", json={"name": "Acme"})
    second = await api.call("POST", "/companies", "ravi", json={"name": "Acme"})
    third = await api.call("POST", "/companies", "asha", json={"name": "आकाश ट्रेडर्स"})
    assert first.json()["company"]["slug"] == "acme"
    assert second.json()["company"]["slug"].startswith("acme-")
    assert third.json()["company"]["slug"] == "company"
    assert len((await api.me("asha"))["memberships"]) == 2


@pytest.mark.parametrize("name", ["", " ", "A", "x" * 121])
async def test_company_names_are_validated(api: Api, name: str) -> None:
    response = await api.call("POST", "/companies", "asha", json={"name": name})
    assert response.status_code == 422


async def test_the_company_header_selects_the_company(api: Api) -> None:
    acme = await api.create_company("asha", "Acme")
    other = await api.create_company("asha", "Other")
    for company, name in ((acme, "Acme"), (other, "Other")):
        response = await api.call("GET", "/company", "asha", company)
        assert response.status_code == 200
        assert (response.json()["id"], response.json()["name"]) == (company, name)


async def test_the_company_header_is_checked(api: Api) -> None:
    mine = await api.create_company("asha", "Mine")
    theirs = await api.create_company("ravi", "Theirs")

    missing = await api.call("GET", "/company", "asha")
    assert missing.status_code == 400
    assert "X-Company-ID" in missing.json()["detail"]

    malformed = await api.call("GET", "/company", "asha", "not-a-uuid")
    assert malformed.status_code == 422

    # Someone else's company and a company that does not exist look the same from outside.
    for company in (theirs, uuid4()):
        response = await api.call("GET", "/company", "asha", company)
        assert response.status_code == 403
        assert response.json()["detail"] == "You are not a member of this company."

    assert (await api.call("GET", "/company", "asha", mine)).status_code == 200


async def test_one_companys_people_are_invisible_from_another(api: Api) -> None:
    mine = await api.create_company("asha", "Mine")
    theirs = await api.create_company("ravi", "Theirs")
    ravi = (await api.me("ravi"))["user"]["id"]
    await api.call("POST", "/invitations", "ravi", theirs, json={"email": "guest@example.com"})

    members = await api.call("GET", "/members", "asha", mine)
    assert [m["email"] for m in members.json()] == ["asha@example.com"]
    assert (await api.call("GET", "/invitations", "asha", mine)).json() == []
    # Acting in her own company, Asha addresses Ravi by id: he is not there.
    assert (await api.call("PATCH", f"/members/{ravi}", "asha", mine, json={"role": "viewer"})).status_code == 404
    assert (await api.call("DELETE", f"/members/{ravi}", "asha", mine)).status_code == 404
    assert [m["role"] for m in (await api.call("GET", "/members", "ravi", theirs)).json()] == ["owner"]


# Members and roles


async def test_members_are_listed_with_their_roles(api: Api) -> None:
    company = await api.create_company("asha")
    await api.add_member("asha", company, "ravi", "manager")
    response = await api.call("GET", "/members", "ravi", company)  # any member may see the team
    assert response.status_code == 200
    assert [(m["name"], m["role"]) for m in response.json()] == [("Asha", "owner"), ("Ravi", "manager")]
    assert set(response.json()[0]) == {"userId", "name", "email", "role", "title", "joinedAt"}


async def test_only_admins_and_owners_manage_members(api: Api) -> None:
    company = await api.create_company("asha")
    target = await api.add_member("asha", company, "tara", "viewer")
    for who, role in (("vik", "viewer"), ("omar", "operator"), ("mina", "manager")):
        await api.add_member("asha", company, who, role)
        for method, path, body in (
            ("PATCH", f"/members/{target}", {"role": "operator"}),
            ("DELETE", f"/members/{target}", None),
            ("GET", "/invitations", None),
            ("POST", "/invitations", {"email": "new@example.com"}),
        ):
            response = await api.call(method, path, who, company, json=body)
            assert response.status_code == 403, (role, method, path)
            assert response.json()["permission"] == "members.manage"

    await api.add_member("asha", company, "adi", "admin")
    changed = await api.call("PATCH", f"/members/{target}", "adi", company, json={"role": "operator"})
    assert changed.status_code == 200
    assert changed.json()["role"] == "operator"
    assert (await api.call("DELETE", f"/members/{target}", "adi", company)).status_code == 204
    assert (await api.me("tara"))["memberships"] == []


async def test_nobody_reaches_above_their_own_role(api: Api) -> None:
    company = await api.create_company("asha")
    owner = (await api.me("asha"))["user"]["id"]
    admin = await api.add_member("asha", company, "adi", "admin")
    other = await api.add_member("asha", company, "ravi", "operator")

    promote = await api.call("PATCH", f"/members/{other}", "adi", company, json={"role": "owner"})
    assert promote.status_code == 403
    demote_owner = await api.call("PATCH", f"/members/{owner}", "adi", company, json={"role": "viewer"})
    assert demote_owner.status_code == 403
    assert (await api.call("DELETE", f"/members/{owner}", "adi", company)).status_code == 403
    invite_owner = await api.call(
        "POST", "/invitations", "adi", company, json={"email": "x@example.com", "role": "owner"}
    )
    assert invite_owner.status_code == 403
    own_role = await api.call("PATCH", f"/members/{admin}", "adi", company, json={"role": "admin"})
    assert own_role.status_code == 403

    peer = await api.add_member("asha", company, "bina", "admin")
    assert (await api.call("PATCH", f"/members/{peer}", "adi", company, json={"role": "manager"})).status_code == 200


async def test_a_company_always_keeps_an_owner(api: Api) -> None:
    company = await api.create_company("asha")
    asha = (await api.me("asha"))["user"]["id"]
    assert (await api.call("DELETE", f"/members/{asha}", "asha", company)).status_code == 409

    ravi = await api.add_member("asha", company, "ravi", "owner")
    assert (await api.call("PATCH", f"/members/{asha}", "ravi", company, json={"role": "admin"})).status_code == 200
    last = await api.call("DELETE", f"/members/{ravi}", "ravi", company)
    assert last.status_code == 409
    assert "at least one owner" in last.json()["detail"]


async def test_anyone_may_leave_a_company(api: Api) -> None:
    company = await api.create_company("asha")
    viewer = await api.add_member("asha", company, "vik", "viewer")
    assert (await api.call("DELETE", f"/members/{viewer}", "vik", company)).status_code == 204
    assert (await api.call("GET", "/company", "vik", company)).status_code == 403


# Invitations


async def test_an_invited_person_is_in_after_signing_up(api: Api, admin_db: Database) -> None:
    company = await api.create_company("asha")
    created = await api.call(
        "POST", "/invitations", "asha", company, json={"email": " Ravi@Example.COM ", "role": "manager"}
    )
    assert created.status_code == 201
    body = created.json()
    assert (body["email"], body["role"], body["expired"], body["emailSent"]) == (
        "ravi@example.com",
        "manager",
        False,
        False,
    )

    listed = await api.call("GET", "/invitations", "asha", company)
    assert [i["email"] for i in listed.json()] == ["ravi@example.com"]

    me = await api.me("ravi")
    assert [(m["company"]["id"], m["role"]) for m in me["memberships"]] == [(company, "manager")]
    assert "approvals.decide" in me["memberships"][0]["permissions"]
    assert "agents.edit" not in me["memberships"][0]["permissions"]
    assert (await api.call("GET", "/invitations", "asha", company)).json() == []  # accepted: no longer open

    async with admin_db.session() as session:
        invitation = await session.scalar(sa.select(Invitation))
    assert invitation is not None
    assert invitation.accepted_at is not None
    assert str(invitation.accepted_by) == me["user"]["id"]


async def test_an_invitation_needs_a_verified_matching_email(api: Api) -> None:
    company = await api.create_company("asha")
    await api.call("POST", "/invitations", "asha", company, json={"email": "ravi@example.com"})
    assert (await api.me("mallory"))["memberships"] == []
    # Mallory cannot claim Ravi's address without the provider verifying it.
    refused = await api.call("GET", "/me", "mallory2", email="ravi@example.com", email_verified=False)
    assert refused.status_code == 403
    assert len((await api.me("ravi"))["memberships"]) == 1


async def test_an_existing_user_joins_a_second_company_by_invitation(api: Api) -> None:
    own = await api.create_company("ravi", "Ravi Traders")
    acme = await api.create_company("asha", "Acme")
    await api.call("POST", "/invitations", "asha", acme, json={"email": "ravi@example.com", "role": "viewer"})
    memberships = (await api.me("ravi"))["memberships"]
    assert {(m["company"]["id"], m["role"]) for m in memberships} == {(own, "owner"), (acme, "viewer")}
    assert [m["company"]["name"] for m in memberships] == ["Acme", "Ravi Traders"]


async def test_expired_and_revoked_invitations_do_not_work(api: Api, admin_db: Database) -> None:
    company = await api.create_company("asha")
    await api.call("POST", "/invitations", "asha", company, json={"email": "late@example.com"})
    revoked = await api.call("POST", "/invitations", "asha", company, json={"email": "gone@example.com"})
    async with admin_db.session() as session:
        await session.execute(
            sa.update(Invitation)
            .where(Invitation.email == "late@example.com")
            .values(expires_at=utcnow() - timedelta(minutes=1))
        )

    listed = (await api.call("GET", "/invitations", "asha", company)).json()
    assert {i["email"]: i["expired"] for i in listed} == {"late@example.com": True, "gone@example.com": False}

    invitation_id = revoked.json()["id"]
    assert (await api.call("DELETE", f"/invitations/{invitation_id}", "asha", company)).status_code == 204
    assert (await api.call("DELETE", f"/invitations/{invitation_id}", "asha", company)).status_code == 404
    assert (await api.me("late"))["memberships"] == []
    assert (await api.me("gone"))["memberships"] == []


async def test_inviting_again_renews_the_invitation(api: Api, admin_db: Database) -> None:
    company = await api.create_company("asha")
    first = await api.call(
        "POST", "/invitations", "asha", company, json={"email": "ravi@example.com", "role": "viewer"}
    )
    async with admin_db.session() as session:
        await session.execute(sa.update(Invitation).values(expires_at=utcnow() - timedelta(days=1)))
    second = await api.call(
        "POST", "/invitations", "asha", company, json={"email": "RAVI@example.com", "role": "admin"}
    )

    assert second.json()["id"] == first.json()["id"]
    assert (second.json()["role"], second.json()["expired"]) == ("admin", False)
    assert [m["role"] for m in (await api.me("ravi"))["memberships"]] == ["admin"]


async def test_a_member_cannot_be_invited_again(api: Api) -> None:
    company = await api.create_company("asha")
    await api.add_member("asha", company, "ravi", "viewer")
    response = await api.call("POST", "/invitations", "asha", company, json={"email": "ravi@example.com"})
    assert response.status_code == 409


@pytest.mark.parametrize("email", ["", "not-an-email", "a@b", "two words@example.com"])
async def test_invitation_emails_are_validated(api: Api, email: str) -> None:
    company = await api.create_company("asha")
    response = await api.call("POST", "/invitations", "asha", company, json={"email": email})
    assert response.status_code == 422


# Invitation email


async def test_the_api_reports_whether_an_email_was_sent(api: Api, app: FastAPI) -> None:
    sent: list[str] = []

    class Mailer:
        async def send(self, email: str) -> bool:
            sent.append(email)
            return True

    app.state.invitation_mailer = Mailer()
    company = await api.create_company("asha")
    response = await api.call("POST", "/invitations", "asha", company, json={"email": "ravi@example.com"})
    assert response.json()["emailSent"] is True
    assert sent == ["ravi@example.com"]


async def test_clerk_sends_the_invitation_email() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "inv_1"})

    mailer = ClerkInvitationMailer("sk_test_abc", "https://app.example.com", httpx.MockTransport(handler))
    assert await mailer.send("ravi@example.com") is True
    (request,) = requests
    assert (request.method, str(request.url)) == ("POST", "https://api.clerk.com/v1/invitations")
    assert request.headers["authorization"] == "Bearer sk_test_abc"
    assert request.read() == b'{"email_address":"ravi@example.com","redirect_url":"https://app.example.com"}'


async def test_a_failed_email_is_reported_not_raised() -> None:
    def refuses(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"errors": [{"code": "duplicate_record"}]})

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host")

    for handler in (refuses, unreachable):
        mailer = ClerkInvitationMailer("sk_test_abc", "https://app.example.com", httpx.MockTransport(handler))
        assert await mailer.send("ravi@example.com") is False


def test_the_mailer_depends_on_the_clerk_secret_key(settings: Any) -> None:
    assert isinstance(invitation_mailer(settings), NoInvitationMailer)
    with_key = settings.model_copy(update={"clerk_secret_key": settings.database_url})
    assert isinstance(invitation_mailer(with_key), ClerkInvitationMailer)
