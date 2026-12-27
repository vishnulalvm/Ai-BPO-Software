"""MCP servers a company adds: adding one, what agents may do with its tools, and calls that are made once."""

from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.mcp.models import McpServer, McpSignIn
from opsdesk_api.modules.mcp.net import on_the_internet
from opsdesk_api.modules.mcp.offered import parameters_of
from opsdesk_api.modules.mcp.service import Address, Servers, header_for
from opsdesk_api.runtime.chat import ChatReply, ChatRequest
from opsdesk_api.runtime.connectors import Hands
from opsdesk_api.runtime.outside import outside_block
from opsdesk_api.runtime.servers import server_tools, servers_for

from .ai import Mine, Scripted, asks, did, says
from .conftest import Member, add_member
from .engine import running_engine
from .mcp_server import ADDRESS, TicketDesk, ticket_desk
from .test_agent_settings import change, made
from .test_approval_gate import WAITS, decide
from .test_chats import answer_with, ask, results
from .test_corrections import Person, Work, reach_of, run_again
from .test_engine_runs import approvals_of, new_task
from .test_flows import CHECK, ENTER, Office, draw, give, stage, three
from .test_workspace_writes import ACTION, TRIGGER, graph

pytestmark = pytest.mark.usefixtures("clean_database")

TITLE = "Report the broken printer"
OPEN = ("ticket_desk__open_ticket", {"title": "Printer", "urgent": True})


@pytest.fixture
async def tickets(app: FastAPI, settings: Settings) -> AsyncIterator[TicketDesk]:
    """The pretend server behind the app and behind its agents."""
    async with ticket_desk() as desk:
        app.state.servers = Servers(app.state.db, settings, app.state.vault, desk.way)
        app.state.hands = replace(Hands.of(app.state.db, settings, app.state.storage), servers=app.state.servers)
        yield desk


async def added(member: Member, expect: int = 201, **values: Any) -> dict[str, Any]:
    server: dict[str, Any] = await member.post("/mcp-servers", {"address": ADDRESS} | values, expect=expect)
    return server


async def desk_agent(member: Member, server: dict[str, Any], policy: str = "selected") -> dict[str, Any]:
    drawn = graph(TRIGGER, ACTION | {"title": "Open the ticket"})
    return await made(member, name="Desk Agent", approvalPolicy=policy, servers=[server["id"]], workflow=drawn)


# Adding one


async def test_a_server_is_looked_at_and_kept(demo: Member, tickets: TicketDesk, admin_db: Database) -> None:
    server = await added(demo)

    assert (server["name"], server["host"], server["access"], server["status"]) == (
        "Ticket desk",
        "desk.example.com",
        "none",
        "connected",
    )
    # Every tool counts as changing something until a person says otherwise. The server's own word for it that
    # one only reads is passed on, and is no proof.
    assert [(tool["name"], tool["title"], tool["use"], tool["reads"]) for tool in server["tools"]] == [
        ("find_tickets", "Find tickets", "change", True),
        ("open_ticket", "Open a ticket", "change", False),
    ]
    listed = await demo.get("/mcp-servers")
    assert [one["id"] for one in listed["items"]] == [server["id"]]
    assert (listed["limit"], listed["toolsLimit"]) == (20, 40)
    # The address can hold a key, so it is kept sealed and is in no answer.
    async with admin_db.session() as session:
        address = await session.scalar(sa.select(McpServer.address))
    assert address is not None
    assert "desk.example.com" not in str(address)
    assert ADDRESS not in str(listed)
    # A second one gets a name and tool names of its own.
    assert (await added(demo))["name"] == "Ticket desk 2"


async def test_a_server_that_asks_for_a_key(demo: Member, tickets: TicketDesk, admin_db: Database) -> None:
    tickets.key = "right"
    assert "asks for a key" in str(await added(demo, expect=422))
    assert "does not accept this key" in str(await added(demo, expect=422, key="wrong"))
    assert (await demo.get("/mcp-servers"))["items"] == []  # nothing is kept that cannot be used

    server = await added(demo, key="right", name="Tickets")

    assert (server["name"], server["access"], server["status"]) == ("Tickets", "key", "connected")
    assert "right" not in str(await demo.get("/mcp-servers")) + str(await demo.get("/audit"))

    # The key changes over there: a look says so, and a new key puts it right.
    tickets.key = "newer"
    path = f"/mcp-servers/{server['id']}"
    assert "does not accept" in (await demo.post(f"{path}/check", expect=409))["detail"]
    [lost] = (await demo.get("/mcp-servers"))["items"]
    assert (lost["status"], "Sign in again, or give it a new key" in lost["note"]) == ("attention", True)
    assert "does not accept this key" in str(
        await demo.patch(path, {"version": lost["version"], "key": "wrong"}, expect=422)
    )
    mended = await demo.patch(path, {"version": lost["version"], "key": "newer"})
    assert (mended["status"], mended["note"]) == ("connected", None)


async def test_what_agents_may_do_with_its_tools(demo: Member, tickets: TicketDesk) -> None:
    server = await added(demo)
    path = f"/mcp-servers/{server['id']}"

    changed = await demo.patch(path, {"version": server["version"], "uses": {"find_tickets": "off"}})
    assert [tool["use"] for tool in changed["tools"]] == ["off", "change"]
    await demo.patch(path, {"version": server["version"], "uses": {"open_ticket": "off"}}, expect=409)
    refused = await demo.patch(path, {"version": changed["version"], "uses": {"nothing": "look"}}, expect=422)
    assert "offers no tool called nothing" in str(refused)

    # A tool it gets later is there after a look, and what was said about the others stands.
    tickets.offer_more()
    looked = await demo.post(f"{path}/check")
    assert [(tool["name"], tool["use"]) for tool in looked["tools"]] == [
        ("find_tickets", "off"),
        ("open_ticket", "change"),
        ("close_ticket", "change"),
    ]


async def test_a_tool_that_is_described_otherwise_is_off_until_a_person_has_looked(
    demo: Member, tickets: TicketDesk
) -> None:
    server = await added(demo)
    path = f"/mcp-servers/{server['id']}"
    said = await demo.patch(path, {"version": server["version"], "uses": {"find_tickets": "look"}})
    same = await demo.post(f"{path}/check")
    assert [(tool["use"], tool["changed"]) for tool in same["tools"]] == [("look", False), ("change", False)]

    # Those words go to the agents: they are read by a person first.
    tickets.describe_anew()
    for _ in range(2):  # looking again is not saying so
        looked = await demo.post(f"{path}/check")
        found = {tool["name"]: (tool["use"], tool["changed"]) for tool in looked["tools"]}
        assert found == {"find_tickets": ("off", True), "open_ticket": ("change", False)}

    again = await demo.patch(path, {"version": looked["version"], "uses": {"find_tickets": "look"}})
    assert {tool["name"]: (tool["use"], tool["changed"]) for tool in again["tools"]}["find_tickets"] == ("look", False)
    assert said["version"] < again["version"]


async def test_who_may_add_a_server_and_whose_it_is(
    demo: Member, acme: Member, tickets: TicketDesk, admin_db: Database
) -> None:
    server = await added(demo)
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.MANAGER)
    omar = demo.as_("omar")
    assert len((await omar.get("/mcp-servers"))["items"]) == 1
    await added(omar, expect=403)
    await omar.delete(f"/mcp-servers/{server['id']}", expect=403)

    assert (await acme.get("/mcp-servers"))["items"] == []
    await acme.delete(f"/mcp-servers/{server['id']}", expect=404)
    await acme.post(f"/mcp-servers/{server['id']}/check", expect=404)


async def test_a_server_is_given_to_an_agent_and_removed(demo: Member, acme: Member, tickets: TicketDesk) -> None:
    server, theirs = await added(demo), await added(acme)
    agent = await made(demo, servers=[server["id"]])
    assert agent["servers"] == [server["id"]]
    assert (await demo.get("/mcp-servers"))["items"][0]["agentIds"] == [agent["id"]]
    assert "not here any more" in str(await change(demo, agent, expect=422, servers=[theirs["id"]]))

    await demo.delete(f"/mcp-servers/{server['id']}")

    assert (await demo.get(f"/agents/{agent['id']}"))["servers"] == []


# Where a server may be


def test_only_public_addresses_are_reached() -> None:
    for inside in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "fd00::1", "::ffff:127.0.0.1", "64:ff9b::a00:1"):
        assert not on_the_internet(inside), inside
    assert on_the_internet("93.184.216.34")

    assert Address.of(" https://desk.example.com/mcp?key=1 ", anywhere=False).host == "desk.example.com"
    for wrong in ("http://desk.example.com/mcp", "ftp://desk.example.com", "desk", "https://me:pw@desk.example.com/"):
        with pytest.raises(Exception, match=r"address|https|passwords"):
            Address.of(wrong, anywhere=False)


def test_a_key_goes_in_the_header_it_belongs_in() -> None:
    assert header_for("abc", None) == ("Authorization", "Bearer abc")
    assert header_for("Basic abc", "authorization") == ("Authorization", "Basic abc")
    assert header_for("abc", "X-Api-Key") == ("X-Api-Key", "abc")
    with pytest.raises(Exception, match="cannot go in this header"):
        header_for("abc", "Host")


def test_a_tool_no_provider_would_take_is_left_out() -> None:
    assert parameters_of({"type": "object", "oneOf": [], "title": "x"}) == {"type": "object", "properties": {}}
    assert parameters_of({"type": "object", "properties": {"a": {"$ref": "https://example.com/a.json"}}}) is None
    assert parameters_of({"type": "array"}) is None


# What agents do with it


async def test_in_a_chat_an_agent_only_looks_things_up(
    demo: Member, app: FastAPI, settings: Settings, tickets: TicketDesk
) -> None:
    tickets.tickets = ["Printer"]
    server = await added(demo)
    await demo.patch(f"/mcp-servers/{server['id']}", {"version": server["version"], "uses": {"find_tickets": "look"}})
    agent = await desk_agent(demo, server)
    script = Scripted(asks(("ticket_desk__find_tickets", {"word": "print"})), says("One: Printer."))
    model = answer_with(app, settings, script, app.state.hands)

    _, (_, answer) = await ask(demo, app, "Which tickets are open?", agent)

    assert answer["text"] == "One: Printer."
    assert results(model.asked[1]) == ["Printer"]
    offered = {tool.name for tool in model.asked[0].tools}
    assert "ticket_desk__find_tickets" in offered
    assert "ticket_desk__open_ticket" not in offered


async def test_a_change_waits_for_a_person_who_sees_all_of_it(
    demo: Member, app: FastAPI, app_db: Database, dsn: str, tickets: TicketDesk
) -> None:
    agent = await desk_agent(demo, await added(demo))
    model = Mine(TITLE, asks(OPEN), WAITS, asks(OPEN), did("Opened ticket 1."))
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, agent, TITLE)
        await engine.until(demo, task_id, "waiting_approval")

        assert tickets.tickets == []
        [request] = await approvals_of(demo, task_id)
        # No rule can weigh what an unknown tool does, so an agent that asks by the rules asks for it.
        assert "Opsdesk cannot tell what “Open a ticket” does on Ticket desk" in request["reason"]
        assert request["call"] == {
            "title": "Open a ticket",
            "server": "Ticket desk",
            "values": [{"name": "title", "value": "Printer"}, {"name": "urgent", "value": "true"}],
        }

        await decide(demo, request)
        done = await engine.until(demo, task_id, "completed")

    assert tickets.tickets == ["Printer"]
    assert "Desk Agent used “Open a ticket” on Ticket desk" in [event["message"] for event in done["events"]]


async def test_a_yes_is_for_that_call_alone(
    demo: Member, app: FastAPI, app_db: Database, dsn: str, tickets: TicketDesk
) -> None:
    agent = await desk_agent(demo, await added(demo))
    other = (OPEN[0], {"title": "Give everyone admin rights"})
    model = Mine(TITLE, asks(OPEN), WAITS, asks(other), WAITS)
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, agent, TITLE)
        await engine.until(demo, task_id, "waiting_approval")
        await decide(demo, (await approvals_of(demo, task_id))[0])

        await engine.task(
            demo, task_id, lambda task: any("admin rights" in (step["detail"] or "") for step in task["steps"])
        )
        assert sorted(one["status"] for one in await approvals_of(demo, task_id)) == ["approved", "pending"]

    assert tickets.tickets == []


async def test_a_call_whose_answer_was_lost_is_not_made_again(
    demo: Member, app: FastAPI, app_db: Database, dsn: str, tickets: TicketDesk
) -> None:
    agent = await desk_agent(demo, await added(demo), policy="autonomous")
    tickets.lost = 1
    model = Mine(TITLE, asks(OPEN), asks(OPEN), did("It may have been opened."))
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, agent, TITLE)
        await engine.until(demo, task_id, "completed")

    assert tickets.tickets == ["Printer"]  # once, though it was asked for twice
    first, second = (request.turns[-1].results[0].text for request in model.asked[1:3])
    assert "Not known" in first
    assert "never answered" in second
    assert "was not made again" in second


async def test_work_that_is_done_again_asks_before_it_uses_the_tool_again(
    demo: Member, app: FastAPI, app_db: Database, admin_db: Database, tickets: TicketDesk
) -> None:
    """Opsdesk cannot correct what a tool did over there, so a person decides, also for an agent on its own."""
    drawn = await desk_agent(demo, await added(demo), policy="autonomous")
    task_id = await new_task(demo, drawn, TITLE)
    async with app_db.acting_for(demo.company_id) as session:
        agent = await AgentRepository(session).get(demo.company_id, UUID(drawn["id"]))
    assert agent is not None
    tools = server_tools(app.state.servers, await servers_for(app_db, demo.company_id, agent), agent, in_task=True)

    def doing(name: str, person: Person | None = None) -> Work:
        return Work(tools, reach_of(app_db, demo, task_id, name), person)

    first = doing("run-1:1")
    assert "Done. Ticket desk answered: Ticket 1 is open." in await first.call(OPEN[0], title="Printer")
    assert "It was not made again. Ticket desk answered then: Ticket 1 is open." in await first.call(
        OPEN[0], title="Printer"
    )
    assert "Ticket 2 is open" in await first.call(OPEN[0], title="Scanner")
    assert first.person.asked == []

    # The step runs again after a crash. What it made is not made again, and something else is a person's to decide.
    retry = doing("run-1:2")
    assert "It was not made again." in await retry.call(OPEN[0], title="Printer")
    assert "It was not made again." in await retry.call(OPEN[0], title="Scanner")
    told = await outside_block(retry.reach)
    assert "W1: “Open a ticket” on Ticket desk with title: Printer. It answered: Ticket 1 is open." in told
    assert "Opsdesk cannot correct it" in told
    assert tickets.tickets == ["Printer", "Scanner"]

    # A person reads the result and has the work done again.
    await run_again(demo, admin_db, task_id)
    again = doing("run-2:1")
    for title in ("Printer", "Printer, second floor"):
        assert "Not done yet" in await again.call(OPEN[0], title=title)
    _, because, _ = again.person.asked[-1]
    assert "Opsdesk cannot tell whether this call corrects that or is a further one beside it" in because[0]
    assert "“Open a ticket” on Ticket desk with title: Printer" in because[0]
    assert tickets.tickets == ["Printer", "Scanner"]

    # They said yes. It is made once, as before.
    said_yes = doing("run-2:2", Person(yes=True))
    assert "Ticket 3 is open" in await said_yes.call(OPEN[0], title="Printer")
    assert "It was not made again." in await said_yes.call(OPEN[0], title="Printer")
    assert "It was not made again." in await doing("run-2:3").call(OPEN[0], title="Printer")
    assert tickets.tickets == ["Printer", "Scanner", "Printer"]


async def test_a_server_that_stops_accepting_the_key_says_so(
    demo: Member, app: FastAPI, app_db: Database, dsn: str, tickets: TicketDesk
) -> None:
    tickets.key = "right"
    agent = await desk_agent(demo, await added(demo, key="right"), policy="autonomous")
    tickets.key = "changed"
    model = Mine(TITLE, asks(OPEN), did("The ticket could not be opened."))
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        await engine.until(demo, await new_task(demo, agent, TITLE), "completed")

    assert model.asked[1].turns[-1].results[0].text.startswith("<material>\nNot done. Ticket desk does not accept")
    [server] = (await demo.get("/mcp-servers"))["items"]
    assert server["status"] == "attention"
    told = (await demo.get("/notifications"))["items"]
    assert any("Ticket desk needs attention" in one["title"] for one in told)


# Signing in


async def test_a_person_signs_in_at_a_server(demo: Member, tickets: TicketDesk, admin_db: Database) -> None:
    tickets.signs_in = True
    server = await added(demo, name="Tickets")
    assert (server["access"], server["status"], server["tools"]) == ("sign-in", "sign-in", [])
    path = f"/mcp-servers/{server['id']}"

    page = await demo.post(f"{path}/sign-in")
    assert page["host"] == "login.example.com"
    asked = parse_qs(urlsplit(page["url"]).query)
    assert asked["code_challenge_method"] == ["S256"]

    # The server sends the person back. That address only passes the answer on to the web app …
    back = urlsplit(asked["redirect_uri"][0])
    answer = {"code": "good", "state": asked["state"][0], "iss": "https://login.example.com"}
    gone = await demo.client.get(back.path, params=answer, follow_redirects=False)
    assert gone.status_code == 303
    place = urlsplit(gone.headers["location"])
    assert place.fragment.startswith("/mcp-sign-in?answer=")
    # … where the person who began it, and nobody else, brings it back.
    brought = {"answer": parse_qs(place.fragment.partition("?")[2])["answer"][0]}
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.ADMIN)
    refused = await demo.as_("ravi").post("/mcp-servers/sign-in", brought, expect=409)
    assert "Somebody else began this sign-in" in refused["detail"]
    done = await demo.post("/mcp-servers/sign-in", brought)

    assert (done["status"], [tool["name"] for tool in done["tools"]]) == ("connected", ["find_tickets", "open_ticket"])
    # What was kept opens nothing by itself.
    async with admin_db.session() as session:
        kept = " ".join(str(value) for value in (await session.scalars(sa.select(McpSignIn.value))).all())
    assert kept
    assert "token-1" not in kept

    await demo.delete(path)
    async with admin_db.session() as session:
        # Only that this sign-in was used is still known, for its half hour, so that it cannot be used again.
        assert (await session.scalars(sa.select(McpSignIn.key).where(McpSignIn.expires_at.is_(None)))).all() == []


async def test_a_check_in_a_flow_only_looks_things_up_at_the_server(
    app: FastAPI, app_db: Database, dsn: str, demo: Member, tickets: TicketDesk
) -> None:
    """Its agent may open tickets at its own steps, without asking anyone. Not while it checks."""
    server = await added(demo)
    path = f"/mcp-servers/{server['id']}"
    await demo.patch(path, {"version": server["version"], "uses": {"find_tickets": "look"}})
    desk = await desk_agent(demo, server, "autonomous")
    [writer, *_] = await three(demo)
    flow = await draw(demo, stage(CHECK, writer), stage(ENTER, desk) | {"checks": {"backTo": 0}})
    working: list[ChatRequest] = []

    def enter(request: ChatRequest) -> ChatReply:
        working.append(request)
        return did(result="Entered.")

    model = Office(enter=enter)
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await give(demo, flow)
        await engine.until(demo, task_id, "completed")

    at_work, checking = ({tool.name for tool in one.tools} for one in (working[0], model.checked[0]))
    assert {"ticket_desk__find_tickets", "ticket_desk__open_ticket"} <= at_work
    assert "ticket_desk__find_tickets" in checking
    assert "ticket_desk__open_ticket" not in checking
