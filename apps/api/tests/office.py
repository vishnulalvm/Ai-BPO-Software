"""The office computer in tests: a pretend Opsdesk Connector that speaks to the API the way the real one
does, with a token and nothing else."""

import asyncio
import contextlib
import hashlib
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

from httpx import AsyncClient, Response

from opsdesk_connector.config import Config, Tally
from opsdesk_connector.folders import Folders, RefusedError
from opsdesk_connector.store import Store
from opsdesk_connector.tally import TallyBooks

from .conftest import V1, Member

# The pretend Tally is the connector's own test double: one description of Tally for both sides.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "connector" / "tests"))
from fake_tally import FakeTally, serve

__all__ = ["FOLDERS", "TALLY", "Computer", "FakeTally", "folder_on_the_computer", "paired", "tally_on_the_computer"]

type Answer = Callable[[dict[str, Any]], dict[str, Any] | str]

TALLY = {"reachable": True, "company": "Northstar Distribution", "companies": ["Northstar Distribution"]}
FOLDERS = [{"name": "Invoices"}, {"name": "Statements"}]


class Computer:
    def __init__(self, client: AsyncClient, name: str = "OFFICE-PC") -> None:
        self.client = client
        self.name = name
        self.token = ""
        self.id = ""
        # What the computer says about itself whenever it asks for work.
        self.health: dict[str, Any] = {"version": "0.1.0", "platform": "Windows-11", "tally": TALLY, "folders": FOLDERS}
        # The commands it was handed, in order.
        self.taken: list[dict[str, Any]] = []

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def call(self, path: str, expect: int = 200, **more: Any) -> Any:
        response: Response = await self.client.post(f"{V1}/connector{path}", headers=self.headers, **more)
        assert response.status_code == expect, response.text
        return response.json() if response.content else None

    async def pair(self, member: Member, *, code: str | None = None, expect: int = 200) -> Any:
        """A person gets a code on the Integrations screen and types it into the connector."""
        code = code or (await member.post("/devices/pairing-code"))["code"]
        body = {"code": code, "name": self.name, "version": "0.1.0", "platform": "Windows-11"}
        response = await self.client.post(f"{V1}/connector/pair", json=body)
        assert response.status_code == expect, response.text
        paired = response.json()
        if expect == 200:
            self.token, self.id = paired["token"], paired["deviceId"]
        return paired

    async def poll(self, *, wait: float = 0, expect: int = 200) -> Any:
        work = await self.call("/poll", expect, json={"health": self.health, "wait": wait})
        if expect == 200:
            self.taken += work["commands"]
        return work

    async def answer(self, command: dict[str, Any], result: dict[str, Any] | str) -> None:
        """A dict is the answer. A text is why the computer could not do it."""
        body = {"ok": True, "result": result} if isinstance(result, dict) else {"ok": False, "error": result}
        await self.call(f"/commands/{command['id']}/result", 204, json=body)

    async def file(self, folder: str, name: str, data: bytes, *, mark: str | None = None, expect: int = 200) -> Any:
        """A file it found in one of its shared folders."""
        mark = mark or hashlib.sha256(data).hexdigest()
        return await self.call("/files", expect, params={"folder": folder, "name": name, "mark": mark}, content=data)

    @contextlib.asynccontextmanager
    async def at_work(self, answer: Answer) -> AsyncIterator[None]:
        """While this is open the computer collects its commands and answers each with ``answer(command)``."""

        async def work() -> None:
            while True:
                for command in (await self.poll())["commands"]:
                    await self.answer(command, answer(command))
                await asyncio.sleep(0.02)

        task = asyncio.create_task(work())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def paired(member: Member, name: str = "OFFICE-PC") -> Computer:
    """A computer of the member's company that has said how it is."""
    computer = Computer(member.client, name)
    await computer.pair(member)
    await computer.poll()
    return computer


def folder_on_the_computer(place: Path, name: str = "Invoices") -> Answer:
    """A shared folder of the office computer, with the connector's own part in front of it."""
    folders = Folders(Config(folders={name: str(place)}))

    def answer(command: dict[str, Any]) -> dict[str, Any] | str:
        given = command["payload"]
        try:
            if command["command"] == "list":
                return folders.list(given["folder"])
            if command["command"] == "save":
                return folders.save(given["folder"], given["name"], given["text"])
            if command["command"] == "replace":
                return folders.replace(given["folder"], given["name"], given["text"], given["was"])
            assert command["command"] == "remove"
            return folders.remove(given["folder"], given["name"], given["was"])
        except RefusedError as refused:
            return str(refused)

    return answer


@contextlib.contextmanager
def tally_on_the_computer() -> Iterator[tuple[FakeTally, Answer]]:
    """A pretend Tally with a small distributor's books, and the connector's own Tally part in front of it.
    The second value answers a command the way the office computer does: give it to ``Computer.at_work``,
    and what a tool asks goes all the way into Tally's XML and back."""
    tally = FakeTally()
    tally.ledger("Mehta Traders", "Sundry Creditors", "27AAACM1234A1Z5", closing="48200.00")
    tally.ledger("Mehta & Sons Packaging", "Sundry Creditors", "24AAACM9999A1Z2", kept="party")
    tally.ledger("Purchase Account", "Purchase Accounts", closing="-915000.00")
    tally.ledger("Input CGST", "Duties & Taxes", closing="-18250.00")
    tally.ledger("Input SGST", "Duties & Taxes", closing="-18250.00")
    tally.ledger("HDFC Bank", "Bank Accounts", opening="-250000.00", closing="-161340.50")
    tally.items = [
        {
            "name": "Corrugated Box 12x10",
            "group": "Packaging",
            "unit": "nos",
            "quantity": "1200 nos",
            "rate": "15.00/nos",
            "value": "-18000.00",
        }
    ]
    server, tally.address = serve(lambda *request: tally.handle(*request))
    store = Store(":memory:")
    books = TallyBooks(Tally(url=tally.address), store)

    def answer(command: dict[str, Any]) -> dict[str, Any] | str:
        try:
            return books.run(command["command"], command["payload"], command["key"])
        except RefusedError as refused:
            return str(refused)

    try:
        yield tally, answer
    finally:
        store.close()
        server.shutdown()
        server.server_close()
