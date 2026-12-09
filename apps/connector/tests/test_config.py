"""The connector's own file and record."""

import json
import stat
import sys
from pathlib import Path

import pytest

from opsdesk_connector.config import Config, ConfigError, Tally, folder_name, home, load, save, server_address
from opsdesk_connector.store import Store


def test_settings_are_kept_in_one_file_for_its_owner_only(tmp_path: Path) -> None:
    assert load(tmp_path) == Config()
    config = Config(
        server="https://app.example.com",
        token="opd_secret",
        device_id="d1",
        name="OFFICE-PC",
        company="Northstar Distribution",
        tally=Tally(company="Northstar Distribution"),
        folders={"Invoices": "D:\\Scans\\Invoices"},
    )

    save(config, tmp_path)

    assert load(tmp_path) == config
    assert config.paired
    assert config.folder("INVOICES") == ("Invoices", Path("D:\\Scans\\Invoices"))
    assert config.folder("Payroll") is None
    assert [path.name for path in tmp_path.iterdir()] == ["config.json"]
    if sys.platform != "win32":
        assert stat.S_IMODE((tmp_path / "config.json").stat().st_mode) == 0o600

    (tmp_path / "config.json").write_text("{not json")
    with pytest.raises(ConfigError, match="cannot be read"):
        load(tmp_path)
    (tmp_path / "config.json").write_text(json.dumps(["a list"]))
    with pytest.raises(ConfigError, match="is not a connector's file"):
        load(tmp_path)


def test_where_the_file_lives(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OPSDESK_CONNECTOR_HOME", str(tmp_path))
    assert home() == tmp_path
    monkeypatch.delenv("OPSDESK_CONNECTOR_HOME")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("PROGRAMDATA", "C:\\ProgramData")
    assert str(home()).replace("/", "\\").endswith("C:\\ProgramData\\Opsdesk Connector")


def test_an_address_and_a_folder_name_are_checked_when_they_are_typed() -> None:
    assert server_address("app.example.com/") == "https://app.example.com"
    assert server_address("https://app.example.com/settings") == "https://app.example.com"
    assert server_address("http://localhost:8000") == "http://localhost:8000"
    with pytest.raises(ConfigError, match="must begin with https://"):
        server_address("http://app.example.com")
    with pytest.raises(ConfigError, match="is not an address"):
        server_address("ftp://app.example.com")

    assert folder_name("  GRN   scans ") == "GRN scans"
    for wrong in ("", "a/b", "C:\\Scans", "x" * 61, "what?"):
        with pytest.raises(ConfigError):
            folder_name(wrong)


def test_the_record_outlasts_a_restart(tmp_path: Path) -> None:
    store = Store(tmp_path / "deep" / "state.db")
    store.remember("task-1:step-a", {"voucher": "42"})
    store.keep_answer("c1", {"ok": True, "result": {}})
    store.watch("invoices")
    store.mark_sent("invoices", "march.pdf", 12, 1700000000.5, "sent")
    store.close()

    again = Store(tmp_path / "deep" / "state.db")

    assert again.done("task-1:step-a") == {"voucher": "42"}
    assert again.done("task-2:step-a") is None
    assert again.answers() == [("c1", {"ok": True, "result": {}})]
    assert again.watching() == {"invoices"}
    assert again.sent("invoices", "march.pdf") == (12, 1700000000.5)
    again.forget_missing("invoices", {"april.pdf"})
    assert again.sent("invoices", "march.pdf") is None
    again.delivered("c1")
    again.forget_old()
    assert (again.answers(), again.done("task-1:step-a")) == ([], {"voucher": "42"})
    again.close()
