"""The office computer in tests: a pretend Opsdesk Connector that speaks to the API the way the real one
does, with a token and nothing else."""

import asyncio
import contextlib
import hashlib
from collections.abc import AsyncIterator, Callable
from typing import Any

from httpx import AsyncClient, Response

from .conftest import V1, Member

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
