"""The connector at work against a pretend Opsdesk: commands, answers, and files from watched folders."""

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeOpsdesk

from opsdesk_connector import __version__
from opsdesk_connector.cloud import Cloud, OfflineError, UnpairedError
from opsdesk_connector.config import Config
from opsdesk_connector.folders import RefusedError
from opsdesk_connector.runner import SCAN_SECONDS, Runner, scan_seconds
from opsdesk_connector.store import Store


class Ledger:
    """Stands in for the part that talks to Tally."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, Any], str]] = []

    def health(self) -> dict[str, Any]:
        return {"reachable": True, "company": "Northstar Distribution", "companies": ["Northstar Distribution"]}

    def run(self, command: str, payload: dict[str, Any], key: str) -> dict[str, Any]:
        self.asked.append((command, payload, key))
        if command == "post_voucher" and not payload.get("entries"):
            raise RefusedError("A voucher needs entries.")
        return {"did": command}


@pytest.fixture
def runner(config: Config, store: Store) -> Runner:
    return Runner(config, store, Cloud(config.server, config.token, timeout=5), books=Ledger(), sleep=lambda _: None)


def command(id_: str, adapter: str, what: str, key: str = "", /, **payload: Any) -> dict[str, Any]:
    return {"id": id_, "adapter": adapter, "command": what, "payload": payload, "key": key or f"once-{id_}"}


def age(path: Path, seconds: float) -> None:
    then = path.stat().st_mtime - seconds
    os.utime(path, (then, then))


def test_it_says_how_it_is_and_does_what_it_is_asked(runner: Runner, opsdesk: FakeOpsdesk, shared: Path) -> None:
    (shared / "march.pdf").write_bytes(b"%PDF-1")
    opsdesk.commands = [
        command("c1", "tally", "find_ledgers", words="mehta"),
        command("c2", "folders", "list", folder="Invoices"),
        command("c3", "tally", "post_voucher", "v-1"),
        command("c4", "printer", "print"),
    ]

    assert runner.work_once(wait=0) == 4

    [poll] = opsdesk.polls
    assert poll["wait"] == 0
    assert poll["health"]["version"] == __version__
    assert poll["health"]["tally"]["company"] == "Northstar Distribution"
    assert poll["health"]["folders"] == [{"name": "Invoices", "problem": None}]
    answers = dict(opsdesk.answers)
    assert answers["c1"] == {"ok": True, "result": {"did": "find_ledgers"}}
    assert answers["c2"]["result"]["files"][0]["name"] == "march.pdf"
    assert answers["c3"] == {"ok": False, "error": "A voucher needs entries."}
    assert answers["c4"] == {
        "ok": False,
        "error": f"This version of Opsdesk Connector ({__version__}) does not know how to do “printer print”. "
        "It needs to be updated.",
    }
    assert runner.store.answers() == []  # all delivered


def test_a_computer_without_tally_says_so(config: Config, store: Store, opsdesk: FakeOpsdesk) -> None:
    runner = Runner(config, store, Cloud(config.server, config.token))
    opsdesk.commands = [command("c1", "tally", "find_ledgers")]

    runner.work_once(wait=0)

    assert opsdesk.polls[0]["health"]["tally"] is None
    assert opsdesk.answers[0][1]["error"].startswith("Tally is not set up on this computer.")


def test_a_file_is_saved_once_for_a_key(runner: Runner, opsdesk: FakeOpsdesk, shared: Path) -> None:
    save = command("c1", "folders", "save", "task-1:step-a", folder="Invoices", name="posted.csv", text="a,b\n")
    opsdesk.commands = [save]
    runner.work_once(wait=0)
    # Opsdesk did not hear the answer and asks again, under a new id but with the same key.
    opsdesk.commands = [{**save, "id": "c2"}]
    runner.work_once(wait=0)

    first, second = opsdesk.answers
    assert first[1] == second[1]
    saved = first[1]["result"]
    assert (saved["folder"], saved["name"], saved["size"]) == ("Invoices", "posted.csv", 7)
    assert [path.name for path in shared.iterdir()] == ["posted.csv"]


def test_a_saved_file_is_replaced_and_taken_away_when_asked(runner: Runner, opsdesk: FakeOpsdesk, shared: Path) -> None:
    where = {"folder": "Invoices", "name": "posted.csv"}

    def answered(at: str, name: str, key: str, **payload: str) -> dict[str, Any]:
        opsdesk.commands = [command(at, "folders", name, key, **where, **payload)]
        runner.work_once(wait=0)
        found: dict[str, Any] = opsdesk.answers[-1][1]
        assert found["ok"], found
        result: dict[str, Any] = found["result"]
        return result

    saved = answered("c1", "save", "k1", text="a,b\n")
    better = answered("c2", "replace", "k2", text="a,c\n", was=saved["mark"])
    assert (shared / "posted.csv").read_bytes().endswith(b"a,c\n")
    answered("c3", "remove", "k3", was=better["mark"])
    assert list(shared.iterdir()) == []

    assert answered("c4", "save", "k4", text="a,b\n") == saved
    assert (shared / "posted.csv").exists()


def test_a_file_that_is_asked_for_is_sent_as_the_answer(runner: Runner, opsdesk: FakeOpsdesk, shared: Path) -> None:
    (shared / "march.pdf").write_bytes(b"%PDF-1 march")
    opsdesk.commands = [
        command("c1", "folders", "fetch", folder="Invoices", name="march.pdf"),
        command("c2", "folders", "fetch", folder="Invoices", name="may.pdf"),
    ]

    runner.work_once(wait=0)

    assert opsdesk.fetched == [{"command": "c1", "name": "march.pdf", "data": b"%PDF-1 march"}]
    # The file was the first command's answer. The second has none to send, and says why.
    assert opsdesk.answers == [("c2", {"ok": False, "error": "There is no file “may.pdf” in the folder “Invoices”."})]


def test_an_answer_that_cannot_be_delivered_is_kept_and_delivered_first(runner: Runner, opsdesk: FakeOpsdesk) -> None:
    opsdesk.commands = [command("c1", "tally", "find_ledgers")]
    # The poll is answered; then Opsdesk is away when the answer is sent.
    opsdesk.instead = [(200, {"commands": opsdesk.commands, "watch": []}), (503, {})]

    with pytest.raises(OfflineError):
        runner.work_once(wait=0)

    assert [name for name, _ in runner.store.answers()] == ["c1"]
    opsdesk.commands = []
    runner.work_once(wait=0)
    assert opsdesk.answers == [("c1", {"ok": True, "result": {"did": "find_ledgers"}})]
    assert runner.store.answers() == []
    books = runner.books
    assert isinstance(books, Ledger)
    assert len(books.asked) == 1  # not done a second time


def test_a_command_that_breaks_the_connector_is_answered_all_the_same(
    runner: Runner, opsdesk: FakeOpsdesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner.books, "run", lambda *_: 1 / 0)
    opsdesk.commands = [command("c1", "tally", "find_ledgers")]

    runner.work_once(wait=0)

    assert opsdesk.answers == [
        ("c1", {"ok": False, "error": "Opsdesk Connector could not do this (ZeroDivisionError)."})
    ]


def test_a_new_file_in_a_watched_folder_is_sent_once_it_has_settled(
    runner: Runner, opsdesk: FakeOpsdesk, shared: Path
) -> None:
    (shared / "old.pdf").write_bytes(b"%PDF-1 old")
    assert runner.scan_once() == 0  # nobody has said yet what is watched

    opsdesk.watch = ["Invoices", "A folder this computer does not share"]
    runner.work_once(wait=0)
    assert runner.scan_once() == 0  # the first look notes what is there: none of it is new
    (shared / "march.pdf").write_bytes(b"%PDF-1 mar")
    assert runner.scan_once() == 0  # seen for the first time: it may still be growing
    (shared / "march.pdf").write_bytes(b"%PDF-1 march")
    assert runner.scan_once() == 0  # it changed since the last look
    assert runner.scan_once() == 1

    [sent] = opsdesk.files
    assert (sent["folder"], sent["name"], sent["data"]) == ("Invoices", "march.pdf", b"%PDF-1 march")
    assert len(sent["mark"]) == 64
    assert runner.scan_once() == 0
    assert runner.scan_once() == 0  # and never again

    # The same name with other content is a new file. One that only sits there is not.
    (shared / "march.pdf").write_bytes(b"%PDF-1 march, corrected")
    runner.scan_once()
    assert runner.scan_once() == 1
    assert [file["data"] for file in opsdesk.files] == [b"%PDF-1 march", b"%PDF-1 march, corrected"]


def test_files_that_opsdesk_does_not_read_or_refuses_are_passed_over_once(
    runner: Runner, opsdesk: FakeOpsdesk, shared: Path, caplog: pytest.LogCaptureFixture
) -> None:
    opsdesk.watch = ["Invoices"]
    runner.work_once(wait=0)
    runner.scan_once()
    (shared / "setup.exe").write_bytes(b"MZ")
    (shared / "locked.pdf").write_bytes(b"%PDF-1 locked")
    opsdesk.refuse_files = "“locked.pdf” is locked with a password. Remove the password and put it in again."

    runner.scan_once()
    assert runner.scan_once() == 0

    assert opsdesk.files == []
    assert "“locked.pdf” in “Invoices” was not taken" in caplog.text
    assert runner.store.sent("invoices", "setup.exe") is not None
    opsdesk.refuse_files = ""
    assert runner.scan_once() == 0  # neither is tried again as long as it does not change


def test_a_folder_nobody_waits_on_any_more_starts_afresh_later(
    runner: Runner, opsdesk: FakeOpsdesk, shared: Path
) -> None:
    opsdesk.watch = ["Invoices"]
    runner.work_once(wait=0)
    runner.scan_once()

    opsdesk.watch = []
    runner.work_once(wait=0)
    (shared / "while-nobody-waited.pdf").write_bytes(b"%PDF-1")
    assert runner.scan_once() == 0
    assert runner.store.watching() == set()

    opsdesk.watch = ["Invoices"]
    runner.work_once(wait=0)
    runner.scan_once()
    runner.scan_once()
    assert runner.scan_once() == 0
    assert opsdesk.files == []  # what arrived meanwhile is not new


def test_a_file_waits_in_its_folder_while_opsdesk_is_away(runner: Runner, opsdesk: FakeOpsdesk, shared: Path) -> None:
    opsdesk.watch = ["Invoices"]
    runner.work_once(wait=0)
    runner.scan_once()
    (shared / "march.pdf").write_bytes(b"%PDF-1 march")
    runner.scan_once()
    opsdesk.instead = [(503, {})]

    with pytest.raises(OfflineError):
        runner.scan_once()

    assert runner.scan_once() == 1
    assert [file["name"] for file in opsdesk.files] == ["march.pdf"]


def test_the_loop_waits_longer_each_time_and_stops_when_unpaired(
    runner: Runner, opsdesk: FakeOpsdesk, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []

    def wait(seconds: float | None = None) -> bool:
        waits.append(seconds or 0)
        return False

    monkeypatch.setattr(runner.stop, "wait", wait)
    opsdesk.instead = [(503, {}), (503, {}), (200, {"commands": [], "watch": []}), (401, {"detail": "Removed."})]

    runner._loop(lambda: runner.work_once(wait=0), every=0.0, what="working")

    assert waits == [2.0, 4.0]
    assert runner.stop.is_set()
    assert "This computer must be paired again" in caplog.text
    with pytest.raises(UnpairedError):
        Cloud(opsdesk.address, "wrong").poll({}, wait=0)


def test_the_first_request_for_work_does_not_wait(runner: Runner, opsdesk: FakeOpsdesk) -> None:
    # Its answer says which folders to look into, and a quiet request stays open for a long time.
    runner.work_once(wait=20)
    runner.work_once(wait=20)

    assert [poll["wait"] for poll in opsdesk.polls] == [0, 20]


def test_how_often_the_folders_are_looked_into_can_be_set(monkeypatch: pytest.MonkeyPatch) -> None:
    assert scan_seconds() == SCAN_SECONDS
    for given, expected in (("2", 2.0), ("0", 0.2), ("soon", SCAN_SECONDS), ("", SCAN_SECONDS), ("86400", 3600.0)):
        monkeypatch.setenv("OPSDESK_CONNECTOR_SCAN_SECONDS", given)
        assert scan_seconds() == expected


def test_running_asks_for_work_and_looks_into_the_folders_until_it_is_stopped(
    runner: Runner, opsdesk: FakeOpsdesk, shared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPSDESK_CONNECTOR_SCAN_SECONDS", "0.2")
    opsdesk.watch = ["Invoices"]
    opsdesk.commands = [command("c1", "folders", "list", folder="Invoices")]

    def until(done: Any) -> None:
        end = time.monotonic() + 10
        while not done():
            assert time.monotonic() < end, "the connector did not get there in 10 seconds"
            time.sleep(0.02)

    working = threading.Thread(target=runner.run)
    working.start()
    try:
        until(lambda: "invoices" in runner.store.watching())
        (shared / "march.pdf").write_bytes(b"%PDF-1 march")
        until(lambda: opsdesk.files)
    finally:
        runner.stop.set()
        working.join(timeout=10)

    assert not working.is_alive()
    assert [file["name"] for file in opsdesk.files] == ["march.pdf"]
    assert opsdesk.answers[0][0] == "c1"
