"""A pretend Opsdesk and a pretend Tally for the connector's tests: real HTTP servers on this computer,
so the connector's own requests are what is tested."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fake_tally import FakeTally

from opsdesk_connector.config import Config
from opsdesk_connector.store import Store

TOKEN = "opd_test-token"


class FakeOpsdesk:
    """Answers the connector's four requests and remembers what it was sent."""

    def __init__(self) -> None:
        self.codes = {"K7QM2XFD": "Northstar Distribution"}
        self.commands: list[dict[str, Any]] = []
        self.watch: list[str] = []
        self.polls: list[dict[str, Any]] = []
        self.answers: list[tuple[str, dict[str, Any]]] = []
        self.files: list[dict[str, Any]] = []
        self.fetched: list[dict[str, Any]] = []
        self.paired: list[dict[str, Any]] = []
        # What to answer in place of the usual, once each: (status, body).
        self.instead: list[tuple[int, dict[str, Any]]] = []
        self.refuse_files = ""
        self.address = ""

    def handle(self, path: str, query: dict[str, str], headers: Any, body: bytes) -> tuple[int, dict[str, Any] | None]:
        if self.instead:
            return self.instead.pop(0)
        if path == "/api/v1/connector/pair":
            said = json.loads(body)
            company = self.codes.pop("".join(c for c in said["code"].upper() if c.isalnum()), None)
            if company is None:
                return 404, {"detail": "This code is not valid, or it has run out."}
            self.paired.append(said)
            return 200, {"token": TOKEN, "deviceId": "device-1", "name": said["name"], "company": company}
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return 401, {"detail": "This computer is not connected to Opsdesk any more."}
        if path == "/api/v1/connector/poll":
            self.polls.append(json.loads(body))
            commands, self.commands = self.commands, []
            return 200, {"commands": commands, "watch": self.watch}
        if path.startswith("/api/v1/connector/commands/") and path.endswith("/file"):
            self.fetched.append({"command": path.split("/")[5], **query, "data": body})
            return 200, {"kept": True}
        if path.startswith("/api/v1/connector/commands/"):
            self.answers.append((path.split("/")[5], json.loads(body)))
            return 204, None
        if path == "/api/v1/connector/files":
            if self.refuse_files:
                return 200, {"tasks": 0, "refusal": self.refuse_files}
            self.files.append({**query, "data": body})
            return 200, {"tasks": 1, "refusal": None}
        return 404, {"detail": "No such address."}


def serve(answer: Any) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            parts = urlsplit(self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            query = {name: values[0] for name, values in parse_qs(parts.query).items()}
            status, said = answer(parts.path, query, self.headers, body)
            data = said if isinstance(said, bytes) else (json.dumps(said).encode() if said is not None else b"")
            self.send_response(status)
            self.send_header("Content-Type", "text/xml" if isinstance(said, bytes) else "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def opsdesk() -> Iterator[FakeOpsdesk]:
    fake = FakeOpsdesk()
    server, fake.address = serve(fake.handle)
    yield fake
    server.shutdown()
    server.server_close()


@pytest.fixture
def tally() -> Iterator[FakeTally]:
    """Tally with the books of a small distributor open in it."""
    fake = FakeTally()
    fake.ledger("Mehta Traders", "Sundry Creditors", "27AAACM1234A1Z5", closing="48200.00")
    fake.ledger("Mehta & Sons Packaging", "Sundry Creditors", "24AAACM9999A1Z2", kept="party")
    fake.ledger("Purchase Account", "Purchase Accounts", closing="-915000.00")
    fake.ledger("Input CGST", "Duties & Taxes", closing="-18250.00")
    fake.ledger("Input SGST", "Duties & Taxes", closing="-18250.00")
    fake.ledger("HDFC Bank", "Bank Accounts", opening="-250000.00", closing="-161340.50")
    fake.ledger("श्री ट्रेडर्स", "Sundry Debtors")
    fake.items = [
        {
            "name": "Corrugated Box 12x10",
            "group": "Packaging",
            "unit": "nos",
            "quantity": "1200 nos",
            "rate": "15.00/nos",
            "value": "-18000.00",
        },
        {"name": "Packing Tape 48mm", "group": "Packaging", "unit": "", "quantity": "", "rate": "", "value": ""},
    ]
    # Asked by name each time, so that a test can put its own answer in the way.
    server, fake.address = serve(lambda *request: fake.handle(*request))
    yield fake
    server.shutdown()
    server.server_close()


@pytest.fixture
def store() -> Iterator[Store]:
    made = Store(":memory:")
    yield made
    made.close()


@pytest.fixture
def shared(tmp_path: Path) -> Path:
    """A folder on this computer, to share."""
    folder = tmp_path / "Scans" / "Invoices"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def config(opsdesk: FakeOpsdesk, shared: Path) -> Config:
    """A paired computer that shares one folder."""
    return Config(
        server=opsdesk.address,
        token=TOKEN,
        device_id="device-1",
        name="OFFICE-PC",
        company="Northstar Distribution",
        folders={"Invoices": str(shared)},
    )
