"""The shared folders: what the connector reads and writes there, and what it never touches."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from opsdesk_connector.config import Config
from opsdesk_connector.folders import Folders, RefusedError, is_document, mark_of, safe_name


def test_a_shared_folder_lists_its_documents(config: Config, shared: Path) -> None:
    (shared / "march.pdf").write_bytes(b"%PDF-1")
    (shared / "april.pdf").write_bytes(b"%PDF-1 longer")
    os.utime(shared / "march.pdf", (1_700_000_000, 1_700_000_000))
    os.utime(shared / "april.pdf", (1_700_100_000, 1_700_100_000))
    # Not documents: what Office and browsers leave while they work, hidden files, folders.
    for name in ("~$march.docx", ".DS_Store", "scan.pdf.crdownload", "copy.tmp"):
        (shared / name).write_bytes(b"x")
    (shared / "Older").mkdir()
    (shared / "Older" / "january.pdf").write_bytes(b"%PDF-1")

    listed = Folders(config).list("invoices")  # whatever its capitals

    assert listed == {
        "folder": "Invoices",
        "files": [
            {"name": "april.pdf", "size": 13, "modified": 1_700_100_000},
            {"name": "march.pdf", "size": 6, "modified": 1_700_000_000},
        ],
        "more": 0,
    }
    assert [is_document(name) for name in ("a.pdf", "~$a.docx", ".hidden", "a.part")] == [True, False, False, False]


def test_only_a_file_directly_in_a_shared_folder_can_be_named(config: Config, shared: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("the payroll")
    (shared / "link.txt").symlink_to(secret)
    folders = Folders(config)

    for name in (
        "../secret.txt",
        "..",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "a/b.txt",
        "",
        "con.txt",
        "x.txt.",
        "a\nb",
    ):
        with pytest.raises(RefusedError):
            folders.file("Invoices", name)
    with pytest.raises(RefusedError, match="not a file in the folder"):
        folders.read("Invoices", "link.txt")  # a link out of the folder is not followed
    with pytest.raises(RefusedError) as unknown:
        folders.list("Payroll")
    assert str(unknown.value) == "No folder is shared as “Payroll” on this computer. Shared: “Invoices”."
    assert safe_name(" invoice 12.pdf ") == "invoice 12.pdf"


def test_a_file_is_read_whole_or_not_at_all(config: Config, shared: Path) -> None:
    (shared / "march.pdf").write_bytes(b"%PDF-1 march")
    (shared / "setup.exe").write_bytes(b"MZ")
    folders = Folders(config)

    assert folders.read("Invoices", "march.pdf") == b"%PDF-1 march"
    with pytest.raises(RefusedError, match="not a kind of file Opsdesk reads"):
        folders.read("Invoices", "setup.exe")
    with pytest.raises(RefusedError) as missing:
        folders.read("Invoices", "may.pdf")
    assert str(missing.value) == "There is no file “may.pdf” in the folder “Invoices”."
    assert len(mark_of(b"%PDF-1 march")) == 64


def test_a_new_text_file_is_saved_and_nothing_is_written_over(config: Config, shared: Path) -> None:
    folders = Folders(config)

    saved = folders.save("Invoices", "posted.csv", "Voucher,Amount\r\nPUR-12,12400.50\r\n")

    held = b"\xef\xbb\xbfVoucher,Amount\r\nPUR-12,12400.50\r\n"
    assert saved == {"folder": "Invoices", "name": "posted.csv", "size": 36, "mark": mark_of(held)}
    # A CSV begins with the mark that makes Excel read it as UTF-8, and its line ends are kept as given.
    assert (shared / "posted.csv").read_bytes() == held
    assert folders.save("Invoices", "note.txt", "₹ 12,400")["size"] == len("₹ 12,400".encode())
    assert sorted(path.name for path in shared.iterdir()) == ["note.txt", "posted.csv"]  # nothing left behind

    with pytest.raises(RefusedError) as there:
        folders.save("Invoices", "posted.csv", "other")
    assert str(there.value) == "“posted.csv” was not saved: the folder “Invoices” already has a file of that name."
    assert b"PUR-12" in (shared / "posted.csv").read_bytes()
    with pytest.raises(RefusedError, match="only text files are written here"):
        folders.save("Invoices", "run.bat", "format c:")
    with pytest.raises(RefusedError, match="longer than 1,000,000 characters"):
        folders.save("Invoices", "big.txt", "x" * 1_000_001)


def test_only_a_file_as_it_was_saved_is_replaced_or_taken_away(config: Config, shared: Path) -> None:
    folders = Folders(config)
    first = folders.save("Invoices", "posted.csv", "PUR-12,12400.50")

    second = folders.replace("Invoices", "posted.csv", "PUR-12,12900.50", first["mark"])

    assert (shared / "posted.csv").read_bytes() == b"\xef\xbb\xbfPUR-12,12900.50"
    assert second["mark"] == mark_of(b"\xef\xbb\xbfPUR-12,12900.50") != first["mark"]
    # Asked again after the answer was lost: it already is what it should be.
    assert folders.replace("Invoices", "posted.csv", "PUR-12,12900.50", first["mark"]) == second
    assert sorted(path.name for path in shared.iterdir()) == ["posted.csv"]

    # Someone wrote in it since: it is theirs now.
    (shared / "posted.csv").write_text("PUR-12,12900.50,checked by Asha")
    changed = "“posted.csv” is not as Opsdesk saved it: someone changed it since. It was left alone."
    touches: tuple[Callable[[], object], ...] = (
        lambda: folders.replace("Invoices", "posted.csv", "other", second["mark"]),
        lambda: folders.remove("Invoices", "posted.csv", second["mark"]),
        lambda: folders.remove("Invoices", "posted.csv", ""),
    )
    for touch in touches:
        with pytest.raises(RefusedError) as refused:
            touch()
        assert str(refused.value) == changed
    assert "Asha" in (shared / "posted.csv").read_text()

    note = folders.save("Invoices", "note.txt", "wrong")
    assert folders.remove("Invoices", "note.txt", note["mark"]) == {"folder": "Invoices", "name": "note.txt"}
    assert not (shared / "note.txt").exists()
    # Gone is gone, whoever took it away. But there is nothing to write over.
    assert folders.remove("Invoices", "note.txt", note["mark"]) == {"folder": "Invoices", "name": "note.txt"}
    with pytest.raises(RefusedError, match="is not in the folder “Invoices” any more"):
        folders.replace("Invoices", "note.txt", "right", note["mark"])
    with pytest.raises(RefusedError, match="is not a file name"):
        folders.remove("Invoices", "../note.txt", note["mark"])


def test_a_folder_that_is_gone_says_so(config: Config, shared: Path) -> None:
    config.folders["Statements"] = str(shared.parent / "Statements")
    folders = Folders(config)

    assert folders.health() == [
        {"name": "Invoices", "problem": None},
        {
            "name": "Statements",
            "problem": f"The folder “Statements” ({shared.parent / 'Statements'}) is not there, or cannot be opened "
            "from this computer.",
        },
    ]
    with pytest.raises(RefusedError, match="is not there, or cannot be opened"):
        folders.list("Statements")
