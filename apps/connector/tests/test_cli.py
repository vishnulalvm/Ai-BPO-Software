"""The connector's commands, as the person who sets up the office computer types them."""

import io
import socket
import stat
import sys
from pathlib import Path

import pytest
from conftest import TOKEN, FakeOpsdesk
from fake_tally import FakeTally

from opsdesk_connector import __version__
from opsdesk_connector.cli import main
from opsdesk_connector.config import Config, Tally, load, save


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "connector"


def typed(home: Path, *words: str) -> tuple[int, str]:
    said: list[str] = []
    return main(list(words), directory=home, say=said.append), "\n".join(said)


def test_a_computer_is_paired_with_a_code(home: Path, opsdesk: FakeOpsdesk) -> None:
    code, said = typed(home, "pair", "k7qm-2xfd", "--server", opsdesk.address, "--name", "OFFICE-PC")

    assert code == 0
    assert said.startswith("This computer (OFFICE-PC) now works for Northstar Distribution.")
    config = load(home)
    assert (config.server, config.token, config.company, config.name) == (
        opsdesk.address,
        TOKEN,
        "Northstar Distribution",
        "OFFICE-PC",
    )
    assert TOKEN not in said  # what proves this computer is never shown
    if sys.platform != "win32":
        assert stat.S_IMODE((home / "config.json").stat().st_mode) == 0o600
    [sent] = opsdesk.paired
    assert (sent["name"], sent["version"]) == ("OFFICE-PC", __version__)

    # A code works once.
    again, said = typed(home, "pair", "K7QM-2XFD", "--server", opsdesk.address)
    assert (again, said) == (1, "This code is not valid, or it has run out.")
    assert load(home).token == TOKEN  # and a wrong code leaves the pairing alone


def test_pairing_says_what_is_wrong_with_the_address(home: Path) -> None:
    assert typed(home, "pair", "K7QM-2XFD", "--server", "http://opsdesk.example.com") == (
        1,
        "The address must begin with https://. Without it the connection could be read on the way.",
    )
    assert typed(home, "pair", "K7QM-2XFD")[1] == "“https://” is not an address. It looks like https://app.example.com."
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        nobody = f"http://127.0.0.1:{taken.getsockname()[1]}"
    code, said = typed(home, "pair", "K7QM-2XFD", "--server", nobody)
    assert code == 1
    assert said.startswith(f"Opsdesk could not be reached at {nobody} (")
    assert said.endswith("Check the address and the connection.")
    assert not (home / "config.json").exists()


def test_tally_is_set_up_and_the_company_is_chosen_at_the_computer(home: Path, tally: FakeTally) -> None:
    code, said = typed(home, "tally", "--url", tally.address)
    assert (code, said) == (
        0,
        f"Tally answers at {tally.address}. Opsdesk works in “Northstar Distribution”, the one that is open.",
    )
    assert load(home).tally == Tally(url=tally.address, company=None)

    tally.companies = ["Northstar Distribution", "Northstar Retail"]
    code, said = typed(home, "tally")
    assert code == 1
    assert said.splitlines() == [
        "Several companies are open in Tally. Say which one Opsdesk works in:",
        '  opsdesk-connector tally --company "Northstar Distribution"',
        '  opsdesk-connector tally --company "Northstar Retail"',
    ]
    assert typed(home, "tally", "--company", "northstar retail") == (
        0,
        f"Tally answers at {tally.address}. Opsdesk works in “Northstar Retail”.",
    )
    assert load(home).tally == Tally(url=tally.address, company="Northstar Retail")  # spelled as Tally spells it
    assert typed(home, "tally", "--company", "Southstar") == (
        1,
        "“Southstar” is not open in Tally. Open now: Northstar Distribution, Northstar Retail.",
    )
    # The company that was chosen stays chosen when the command is run again.
    assert typed(home, "tally")[0] == 0
    assert load(home).tally == Tally(url=tally.address, company="Northstar Retail")
    tally.companies = ["Northstar Distribution"]
    assert typed(home, "tally", "--any")[0] == 0
    assert load(home).tally == Tally(url=tally.address, company=None)

    tally.companies = []
    assert typed(home, "tally") == (
        1,
        "Tally answers, but no company is open in it. Open the company's books in Tally and run this again.",
    )
    assert typed(home, "tally", "--off") == (0, "Tally is not used on this computer any more.")
    assert load(home).tally is None
    code, said = typed(home, "tally", "--url", "http://127.0.0.1:9")
    assert code == 1
    assert said.startswith("Tally does not answer at http://127.0.0.1:9. Open Tally on this computer")


def test_folders_are_shared_by_name(home: Path, tmp_path: Path) -> None:
    scans = tmp_path / "Scans"
    scans.mkdir()
    assert typed(home, "folder", "list") == (
        0,
        "No folder is shared. Share one with: opsdesk-connector folder add NAME PATH",
    )

    code, said = typed(home, "folder", "add", "Invoices", str(scans))
    assert code == 0
    assert said.splitlines() == [
        f"“Invoices” is shared: {scans.resolve()}",
        "Opsdesk may read the files directly in it and save new files there. It changes and deletes nothing.",
    ]
    # Shared again under the same name, whatever its capitals: the one name, the new place.
    other = tmp_path / "Other"
    other.mkdir()
    assert typed(home, "folder", "add", "INVOICES", str(other))[0] == 0
    assert load(home).folders == {"INVOICES": str(other.resolve())}
    other.rmdir()
    assert typed(home, "folder", "list") == (0, f"INVOICES: {other.resolve()}  (not there)")

    assert typed(home, "folder", "add", "Bank", str(tmp_path / "nowhere")) == (
        1,
        f"“{tmp_path / 'nowhere'}” is not a folder on this computer.",
    )
    assert typed(home, "folder", "add", "a/b", str(scans)) == (
        1,
        "A folder's name is 1 to 60 characters, without / \\ : * ? \" < > |.",
    )
    assert typed(home, "folder", "remove", "Bank") == (1, "No folder is shared as “Bank”.")
    assert typed(home, "folder", "remove", "invoices") == (
        0,
        "“INVOICES” is not shared any more. Its files stay where they are.",
    )
    assert load(home).folders == {}


def test_status_says_how_everything_is(home: Path, opsdesk: FakeOpsdesk, tally: FakeTally, shared: Path) -> None:
    code, said = typed(home, "status")
    assert code == 1
    assert "Not paired. Get a code in Opsdesk (Settings, Integrations), then run:" in said

    save(Config(server=opsdesk.address, token=TOKEN, name="OFFICE-PC", company="Northstar Distribution"), home)
    code, said = typed(home, "status")
    assert code == 0
    assert said.splitlines()[1:] == [
        f"Paired with Northstar Distribution at {opsdesk.address}, as OFFICE-PC.",
        "Tally: not set up.",
        "Folders: none shared.",
        "Opsdesk: reachable.",
    ]

    config = load(home)
    config.tally, config.folders = Tally(url=tally.address), {"Invoices": str(shared), "Bank": str(shared / "gone")}
    save(config, home)
    code, said = typed(home, "status")
    assert code == 0
    assert said.splitlines()[2:] == [
        "Tally: answers, company “Northstar Distribution”",
        "Folder “Invoices”: shared",
        f"Folder “Bank”: The folder “Bank” ({shared / 'gone'}) is not there, or cannot be opened from this computer.",
        "Opsdesk: reachable.",
    ]
    assert opsdesk.polls[-1]["health"]["tally"]["company"] == "Northstar Distribution"

    tally.companies = []
    assert "Tally: Tally is running, but no company is open in it." in typed(home, "status")[1]

    # Removed in Opsdesk: the computer is told so.
    opsdesk.instead = [(401, {"detail": "This computer is not connected to Opsdesk any more."})]
    assert typed(home, "status")[1].splitlines()[-1] == "Opsdesk: This computer is not connected to Opsdesk any more."
    opsdesk.instead = [(503, {})]
    assert typed(home, "status")[1].splitlines()[-1] == "Opsdesk: cannot be reached (Opsdesk answered 503.)."


def test_running_needs_a_pairing_and_unpairing_forgets_it(home: Path, opsdesk: FakeOpsdesk) -> None:
    assert typed(home, "run") == (1, "This computer is not paired yet: opsdesk-connector pair CODE --server ADDRESS")

    typed(home, "pair", "K7QM-2XFD", "--server", opsdesk.address)
    code, said = typed(home, "unpair")

    assert (code, said) == (0, "This computer is no longer paired. Remove it in Opsdesk too: Settings, Integrations.")
    assert (load(home).token, load(home).paired) == ("", False)

    (home / "config.json").write_text("{broken")
    code, said = typed(home, "status")
    assert code == 1
    assert "cannot be read" in said


def test_a_console_without_the_letters_does_not_stop_the_program(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The console of an older Windows: no typographic quotation marks, no rupee sign.
    written = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(written, encoding="cp437"))

    assert main(["status"], directory=home) == 1
    print("“Invoices” ₹1,050.00")
    sys.stdout.flush()

    assert b"Not paired." in written.getvalue()
    assert b"?Invoices? ?1,050.00" in written.getvalue()
