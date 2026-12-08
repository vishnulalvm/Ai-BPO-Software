"""A company's own API keys for AI providers: saved encrypted, never given back, and used when the company
pays its providers itself."""

from typing import Any

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.exc import DBAPIError

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, set_rls_context, utcnow
from opsdesk_api.core.secrets import UnreadableSecretError, Vault
from opsdesk_api.models import ModelCall, ProviderKey
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.ai.access import Access, NoAccess, access_to
from opsdesk_api.modules.ai.enums import CallStatus, KeySource
from opsdesk_api.modules.ai.service import providers_out
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.system.models import OutboxEvent

from .conftest import Member, add_member, with_keys
from .test_workspace_writes import messages

KEY = "sk-ant-api03-not-a-real-key-7Qx4"


# Encryption


def test_a_secret_is_stored_unreadable_and_read_back() -> None:
    vault = Vault([Fernet.generate_key()])

    sealed = vault.seal(KEY)

    assert KEY not in sealed
    assert vault.seal(KEY) != sealed  # the same secret never looks the same twice
    assert vault.open(sealed) == KEY


def test_the_encryption_key_can_be_replaced_without_losing_what_was_saved() -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    before = Vault.from_settings(Settings(_env_file=None, secrets_key=old))
    during = Vault.from_settings(Settings(_env_file=None, secrets_key=f"{new}, {old}"))
    after = Vault.from_settings(Settings(_env_file=None, secrets_key=new))

    sealed = before.seal(KEY)

    assert during.open(sealed) == KEY  # the old key still reads
    assert after.open(during.seal(KEY)) == KEY  # and the new one writes
    with pytest.raises(UnreadableSecretError):
        after.open(sealed)
    with pytest.raises(UnreadableSecretError):
        after.open("not a token at all")


def test_a_key_that_is_not_one_is_refused_without_repeating_it() -> None:
    for wrong in ("hunter2-hunter2", " , "):
        with pytest.raises(ValueError, match="OPSDESK_SECRETS_KEY is not a Fernet key") as refused:
            Vault.from_settings(Settings(_env_file=None, secrets_key=wrong))
        assert "hunter2" not in str(refused.value)


def test_a_developers_machine_needs_no_key_of_its_own() -> None:
    one, other = (Vault.from_settings(Settings(_env_file=None, env="local")) for _ in range(2))

    assert other.open(one.seal(KEY)) == KEY


# The endpoints


def by_provider(providers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {provider["provider"]: provider for provider in providers}


async def pay_providers_directly(member: Member) -> None:
    settings = await member.get("/settings")
    await member.patch("/settings", {"version": settings["version"], "billingMode": "byok"})


@pytest.mark.usefixtures("clean_database")
async def test_the_providers_say_whether_agents_can_use_them(demo: Member) -> None:
    providers = by_provider(await demo.get("/providers"))

    assert list(providers) == ["claude", "openai", "gemini"]
    # The demo company lets Opsdesk pay the providers, and the test server has an account with none.
    assert providers["claude"] == {
        "provider": "claude",
        "hasKey": False,
        "keyHint": None,
        "keySavedAt": None,
        "ready": False,
        "problem": "Opsdesk has no Claude account on this server yet.",
    }
    await pay_providers_directly(demo)
    own = by_provider(await demo.get("/providers"))

    assert (own["claude"]["ready"], own["claude"]["problem"]) == (False, "Add your Claude API key.")
    # What is missing does not depend on the switch: Gemini is off, and would need a key too.
    assert (own["gemini"]["ready"], own["gemini"]["problem"]) == (False, "Add your Gemini API key.")


@pytest.mark.usefixtures("clean_database")
async def test_a_server_with_accounts_makes_the_switched_on_providers_ready(
    demo: Member, admin_db: Database, settings: Settings
) -> None:
    async with admin_db.session() as session:
        providers = await providers_out(session, demo.company_id, with_keys(settings))

    assert [(provider.provider.value, provider.ready, provider.problem) for provider in providers] == [
        ("claude", True, None),
        ("openai", True, None),
        ("gemini", False, None),  # nothing is missing: it is switched off
    ]


@pytest.mark.usefixtures("clean_database")
async def test_a_saved_key_is_encrypted_and_never_given_back(demo: Member, admin_db: Database) -> None:
    await pay_providers_directly(demo)

    response = await demo.client.put("/api/v1/providers/claude/key", headers=demo.headers, json={"key": f"  {KEY}\n"})

    assert response.status_code == 200
    assert KEY not in response.text
    claude = by_provider(response.json())["claude"]
    assert (claude["hasKey"], claude["keyHint"], claude["ready"], claude["problem"]) == (True, "7Qx4", True, None)
    assert claude["keySavedAt"] is not None
    assert by_provider(await demo.get("/providers"))["claude"] == claude
    async with admin_db.session() as session:
        row = (await session.scalars(sa.select(ProviderKey))).one()
        events = (
            await session.scalars(sa.select(OutboxEvent.topic).where(OutboxEvent.topic == "settings.updated"))
        ).all()
    assert KEY not in row.sealed
    assert Vault.from_settings(Settings(_env_file=None, env="test")).open(row.sealed) == KEY  # trimmed
    assert "Asha saved an API key for Claude" in await messages(demo)
    assert len(events) == 2  # the billing change and the key: other open windows read the settings again


@pytest.mark.usefixtures("clean_database")
async def test_a_key_can_be_replaced_and_removed(demo: Member, admin_db: Database) -> None:
    await demo.put("/providers/openai/key", {"key": "sk-proj-first-key-AAAA"})
    replaced = await demo.put("/providers/openai/key", {"key": "sk-proj-second-key-BBBB"})
    removed = await demo.send("DELETE", "/providers/openai/key", 200)
    again = await demo.send("DELETE", "/providers/openai/key", 200)

    assert by_provider(replaced)["openai"]["keyHint"] == "BBBB"
    assert (by_provider(removed)["openai"]["hasKey"], by_provider(removed)["openai"]["keyHint"]) == (False, None)
    assert again == removed
    async with admin_db.session() as session:
        assert (await session.scalars(sa.select(ProviderKey))).all() == []
    log = [line for line in await messages(demo) if "API key" in line]
    assert log == [
        "Asha removed the API key for OpenAI",  # once: removing what is not there changes nothing
        "Asha replaced the API key for OpenAI",
        "Asha saved an API key for OpenAI",
    ]


@pytest.mark.usefixtures("clean_database")
@pytest.mark.parametrize("key", ["sk-7Qx4", "sk-ant with a space in it", "", "k" * 401])
async def test_what_is_not_a_key_is_not_saved_and_not_repeated(demo: Member, key: str) -> None:
    response = await demo.client.put("/api/v1/providers/claude/key", headers=demo.headers, json={"key": key})

    assert response.status_code == 422
    assert not key or key not in response.text
    assert by_provider(await demo.get("/providers"))["claude"]["hasKey"] is False


@pytest.mark.usefixtures("clean_database")
async def test_only_people_who_may_change_settings_touch_keys(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    omar = demo.as_("omar")

    await omar.put("/providers/claude/key", {"key": KEY}, expect=403)
    await omar.send("DELETE", "/providers/claude/key", 403)
    await demo.put("/providers/mistral/key", {"key": KEY}, expect=422)  # not a provider

    assert by_provider(await omar.get("/providers"))["claude"]["hasKey"] is False  # reading is for every member


@pytest.mark.usefixtures("clean_database")
async def test_a_key_belongs_to_one_company(demo: Member, acme: Member, app_db: Database) -> None:
    await demo.put("/providers/claude/key", {"key": KEY})

    assert by_provider(await acme.get("/providers"))["claude"]["hasKey"] is False
    async with app_db.session() as session:
        await set_rls_context(session, company_id=acme.company_id)
        assert (await session.scalars(sa.select(ProviderKey))).all() == []  # the query that forgot its filter


# Which key a call uses


@pytest.mark.usefixtures("clean_database")
async def test_which_key_an_agents_call_uses(demo: Member, app_db: Database, settings: Settings) -> None:
    vault = Vault.from_settings(settings)

    async def access(provider: ModelProvider, server: Settings = settings) -> Access | NoAccess:
        async with app_db.acting_for(demo.company_id) as session:
            return await access_to(session, demo.company_id, provider, settings=server, vault=vault)

    keyed = with_keys(settings)
    # Opsdesk pays: its own account, where the server has one.
    assert await access(ModelProvider.CLAUDE) == NoAccess("Opsdesk has no Claude account on this server yet")
    assert await access(ModelProvider.CLAUDE, settings.model_copy(update={"anthropic_api_key": SecretStr("  ")})) == (
        NoAccess("Opsdesk has no Claude account on this server yet")
    )
    assert await access(ModelProvider.CLAUDE, keyed) == Access(
        ModelProvider.CLAUDE, "test-anthropic_api_key", KeySource.PLATFORM
    )
    assert await access(ModelProvider.OPENAI, keyed) == Access(
        ModelProvider.OPENAI, "test-openai_api_key", KeySource.PLATFORM
    )
    assert await access(ModelProvider.GEMINI, keyed) == NoAccess(
        "Gemini is switched off for this company. Switch it on in Settings, AI providers"
    )

    # The company pays: its own key, and never Opsdesk's.
    await pay_providers_directly(demo)
    assert await access(ModelProvider.CLAUDE, keyed) == NoAccess(
        "this company has no Claude API key. Add one in Settings, AI providers"
    )
    await demo.put("/providers/claude/key", {"key": KEY})
    mine = await access(ModelProvider.CLAUDE, keyed)
    assert mine == Access(ModelProvider.CLAUDE, KEY, KeySource.COMPANY)
    assert KEY not in repr(mine)  # a key is never part of a log line


@pytest.mark.usefixtures("clean_database")
async def test_a_key_saved_under_a_lost_encryption_key_says_so(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    await pay_providers_directly(demo)
    await demo.put("/providers/claude/key", {"key": KEY})
    async with admin_db.session() as session:
        await session.execute(sa.update(ProviderKey).values(sealed=Vault([Fernet.generate_key()]).seal(KEY)))

    async with app_db.acting_for(demo.company_id) as session:
        access = await access_to(
            session, demo.company_id, ModelProvider.CLAUDE, settings=settings, vault=Vault.from_settings(settings)
        )

    assert access == NoAccess("the saved Claude API key can no longer be read. Save it again in Settings, AI providers")


@pytest.mark.usefixtures("clean_database")
async def test_a_company_without_settings_has_no_provider(
    acme: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    async with admin_db.session() as session:
        await session.execute(sa.text("DELETE FROM company_settings"))

    async with app_db.acting_for(acme.company_id) as session:
        access = await access_to(
            session, acme.company_id, ModelProvider.CLAUDE, settings=settings, vault=Vault.from_settings(settings)
        )

    assert isinstance(access, NoAccess)
    await acme.get("/providers", expect=404)


# The record of model calls


@pytest.mark.usefixtures("clean_database")
async def test_the_record_of_model_calls_can_be_added_to_but_not_rewritten(demo: Member, app_db: Database) -> None:
    async with app_db.acting_for(demo.company_id) as session:
        session.add(
            ModelCall(
                company_id=demo.company_id,
                purpose="action",
                provider=ModelProvider.CLAUDE,
                model="claude-sonnet-5-5",
                key_source=KeySource.PLATFORM,
                status=CallStatus.OK,
                latency_ms=900,
                request={},
                at=utcnow(),
            )
        )

    for statement in ("UPDATE model_calls SET cost_micros = 0", "DELETE FROM model_calls"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_db.acting_for(demo.company_id) as session:
                await session.execute(sa.text(statement))
