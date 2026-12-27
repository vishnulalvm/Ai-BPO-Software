"""Tally, asked over its XML door: against a pretend Tally, and against answers as Tally's own
documentation prints them."""

import socket
import time
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fake_tally import FakeTally

from opsdesk_connector.config import Tally
from opsdesk_connector.store import Store
from opsdesk_connector.tally import (
    TallyBooks,
    TallyError,
    amount,
    clean,
    counted,
    decode,
    mark_of,
    parse,
    remote_id,
    sided,
    voucher_from,
    why_not,
)

COMPANY = "Northstar Distribution"
KEY = "task-1:step-a:0f3c"
PURCHASE: dict[str, Any] = {
    "type": "purchase",
    "date": "2026-12-01",
    "party": "mehta traders",
    "reference": "INV-2041",
    "reference_date": "2026-11-28",
    "narration": "Invoice INV-2041 from Mehta Traders",
    "lines": [
        {"ledger": "Mehta Traders", "credit": "1,050.00"},
        {"ledger": "purchase account", "debit": "1000"},
        {"ledger": "Input CGST", "debit": "25.00"},
        {"ledger": "Input SGST", "debit": "25.00"},
    ],
}


@pytest.fixture
def books(tally: FakeTally, store: Store) -> TallyBooks:
    return TallyBooks(Tally(url=tally.address), store)


def refusal(books: TallyBooks, command: str, payload: dict[str, Any], key: str = KEY) -> str:
    with pytest.raises(TallyError) as refused:
        books.run(command, payload, key)
    return str(refused.value)


# On the wire


def test_a_request_goes_out_as_tally_wants_it(books: TallyBooks, tally: FakeTally) -> None:
    tally.ledger("Duties & Taxes <Old>", "Duties & Taxes")

    found = books.run("find_ledgers", {"words": "श्री"}, "")

    assert found == {
        "company": COMPANY,
        "ledgers": [{"name": "श्री ट्रेडर्स", "group": "Sundry Debtors", "gstin": "", "opening": "", "closing": ""}],
        "more": 0,
    }
    sent = tally.headers[-1]
    assert sent["content-type"] == "text/xml;charset=utf-16"
    assert int(sent["content-length"]) > 0
    asked = tally.requests[-1]
    assert asked.findtext("HEADER/TALLYREQUEST") == "Export"
    # The collection is described in the request, under the name the header asks for.
    assert asked.findtext("HEADER/ID") == asked.find("BODY/DESC/TDL/TDLMESSAGE/COLLECTION").get("NAME")  # type: ignore[union-attr]
    assert asked.findtext("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY") == COMPANY
    # A name with "&" and "<" in it comes back whole.
    assert books.run("find_ledgers", {"words": "old"}, "")["ledgers"][0]["name"] == "Duties & Taxes <Old>"


def test_an_answer_is_read_in_the_encoding_it_comes_in() -> None:
    text = '<ENVELOPE><A TYPE="String">&#4; Not Applicable</A><B>₹ 12 &amp; more&#x1F;</B>\x07</ENVELOPE>'

    for data in (text.encode("utf-16-le"), text.encode("utf-16"), text.encode(), b"\xef\xbb\xbf" + text.encode()):
        root = parse(data)
        assert (root.findtext("A"), root.findtext("B")) == (" Not Applicable", "₹ 12 & more")

    assert clean("a&#10;b&#0;c&#xD800;d&#65;") == "a&#10;bcd&#65;"
    assert decode(b"") == ""
    for wrong in (b"<html><body>It works!</body>", b'<!DOCTYPE x [<!ENTITY a "b">]><ENVELOPE>&a;</ENVELOPE>'):
        with pytest.raises(TallyError, match="could not be read"):
            parse(wrong)
    with pytest.raises(TallyError, match="Tally did not take the request: Unknown Request, cannot be processed"):
        parse(b"<RESPONSE>Unknown Request, cannot be processed</RESPONSE>")


def test_amounts_are_read_as_tally_writes_them() -> None:
    assert [amount(text) for text in (" 5000.00 ", "-43092.00", "1,24,500.50", "250.00 Dr", "250.00 Cr", "", "x")] == [
        Decimal("5000.00"),
        Decimal("-43092.00"),
        Decimal("124500.50"),
        Decimal("-250.00"),
        Decimal("250.00"),
        None,
        None,
    ]
    assert [sided(amount(text)) for text in ("-43092", "5000", "0", "")] == ["43092.00 Dr", "5000.00 Cr", "0.00", ""]


# How Tally is


def test_health_says_which_company_opsdesk_works_in(books: TallyBooks, tally: FakeTally) -> None:
    assert books.health() == {"reachable": True, "company": COMPANY, "companies": [COMPANY], "problem": None}

    tally.companies = [COMPANY, "Northstar Retail"]
    several = books.health()
    assert (several["company"], several["companies"]) == (None, [COMPANY, "Northstar Retail"])
    assert several["problem"].startswith("Several companies are open in Tally and none is chosen for Opsdesk.")

    books.config.company = "northstar retail"  # as someone typed it
    assert books.health() == {
        "reachable": True,
        "company": "Northstar Retail",
        "companies": [COMPANY, "Northstar Retail"],
        "problem": None,
    }

    tally.companies = [COMPANY]
    closed = books.health()
    assert closed["problem"] == "“northstar retail” is not open in Tally. Open it there."
    assert refusal(books, "find_ledgers", {}) == closed["problem"]

    tally.companies = []
    assert books.health()["problem"] == (
        "Tally is running, but no company is open in it. Open the company's books in Tally."
    )


def test_tally_that_does_not_answer_says_what_to_do(store: Store) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        nobody = f"http://127.0.0.1:{taken.getsockname()[1]}"
    books = TallyBooks(Tally(url=nobody), store)

    health = books.health()

    assert (health["reachable"], health["companies"]) == (False, [])
    assert health["problem"].startswith(f"Tally does not answer at {nobody}. Open Tally on this computer and check")
    assert len(health["problem"]) <= 300
    with pytest.raises(TallyError, match="is not an address Tally can answer at"):
        TallyBooks(Tally(url="file:///etc/passwd"), store).companies()


def test_something_else_at_tallys_address_is_not_taken_for_tally(books: TallyBooks, tally: FakeTally) -> None:
    tally.instead = [b"<html><body>Router login</body></html>"]
    assert books.health()["problem"] == "Tally's answer could not be read. Check that the address is Tally's own."

    tally.instead = [
        b"<ENVELOPE><HEADER><STATUS>0</STATUS></HEADER><BODY><DATA>Could not find Report!</DATA></BODY></ENVELOPE>"
    ]
    assert books.health()["problem"] == "Tally did not answer the question: Could not find Report!."


def test_tally_that_is_busy_says_so(books: TallyBooks, tally: FakeTally, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("opsdesk_connector.tally.PROBE_SECONDS", 0.2)
    tally.instead = [1.0]

    problem = books.health()["problem"]

    assert problem == "Tally did not answer in 0 seconds. It may be busy, or a message may be waiting on its screen."


# Reading


def test_ledgers_are_found_by_name_or_gstin(books: TallyBooks) -> None:
    found = books.run("find_ledgers", {"words": "mehta"}, "")

    assert found["ledgers"] == [
        {
            "name": "Mehta Traders",
            "group": "Sundry Creditors",
            "gstin": "27AAACM1234A1Z5",  # kept with the registration, as newer Tally does
            "opening": "",
            "closing": "48200.00 Cr",
        },
        {
            "name": "Mehta & Sons Packaging",
            "group": "Sundry Creditors",
            "gstin": "24AAACM9999A1Z2",  # kept on the ledger, as older books have it
            "opening": "",
            "closing": "",
        },
    ]
    assert [one["name"] for one in books.run("find_ledgers", {"words": "24AAACM9999A1Z2"}, "")["ledgers"]] == [
        "Mehta & Sons Packaging"
    ]
    bank = books.run("find_ledgers", {"group": "bank"}, "")["ledgers"]
    assert bank == [
        {
            "name": "HDFC Bank",
            "group": "Bank Accounts",
            "gstin": "",
            "opening": "250000.00 Dr",
            "closing": "161340.50 Dr",
        }
    ]
    assert books.run("find_ledgers", {"words": "nobody of that name"}, "") == {
        "company": COMPANY,
        "ledgers": [],
        "more": 0,
    }

    everything = books.run("find_ledgers", {"limit": 2}, "")
    assert (len(everything["ledgers"]), everything["more"]) == (2, 5)
    # The name that is exactly what was asked comes first.
    exact = books.run("find_ledgers", {"words": "input sgst"}, "")["ledgers"]
    assert [one["name"] for one in exact] == ["Input SGST"]
    assert books.run("find_ledgers", {"limit": "many"}, "")["more"] == 0


def test_stock_items_are_found_with_what_is_in_stock(books: TallyBooks) -> None:
    found = books.run("find_stock_items", {"words": "box"}, "")

    assert found == {
        "company": COMPANY,
        "items": [
            {
                "name": "Corrugated Box 12x10",
                "group": "Packaging",
                "unit": "nos",
                "quantity": "1200 nos",
                "rate": "15.00/nos",
                "value": "18000.00",
            }
        ],
        "more": 0,
    }
    tape = books.run("find_stock_items", {"words": "tape"}, "")["items"][0]
    assert tape == {
        "name": "Packing Tape 48mm",
        "group": "Packaging",
        "unit": "",
        "quantity": "",
        "rate": "",
        "value": "",
    }


def voucher(master: int, kind: str, day: str, party: str, total: str, **more: Any) -> dict[str, Any]:
    other = "Purchase Account" if kind == "Purchase" else "HDFC Bank"
    sides = [(party, Decimal(total)), (other, -Decimal(total))]
    if kind == "Payment":
        sides = [(party, -Decimal(total)), (other, Decimal(total))]
    base = {"master": master, "remote": "", "type": kind, "date": day, "number": str(master), "party": party}
    return base | {"narration": "", "reference": "", "lines": sides} | more


def test_vouchers_of_a_period_are_found(books: TallyBooks, tally: FakeTally) -> None:
    tally.vouchers = [
        voucher(1, "Purchase", "20261103", "Mehta Traders", "1050.00", reference="INV-2041", narration="Boxes"),
        voucher(2, "Payment", "20261110", "Mehta Traders", "1050.00", narration="NEFT 4471"),
        voucher(3, "Purchase", "20261215", "Mehta & Sons Packaging", "300.00"),
        voucher(4, "Purchase", "20250101", "Mehta Traders", "99.00"),
    ]

    found = books.run("find_vouchers", {"from": "2026-11-01", "to": "2026-11-30"}, "")

    assert (found["company"], found["from"], found["to"], found["more"]) == (COMPANY, "2026-11-01", "2026-11-30", 0)
    assert found["vouchers"] == [
        {
            "date": "2026-11-10",
            "type": "Payment",
            "number": "2",
            "party": "Mehta Traders",
            "reference": "",
            "narration": "NEFT 4471",
            "amount": "1050.00",
            "lines": [
                {"ledger": "Mehta Traders", "amount": "1050.00 Dr"},
                {"ledger": "HDFC Bank", "amount": "1050.00 Cr"},
            ],
            "id": "2",
            "cancelled": False,
            "optional": False,
        },
        {
            "date": "2026-11-03",
            "type": "Purchase",
            "number": "1",
            "party": "Mehta Traders",
            "reference": "INV-2041",
            "narration": "Boxes",
            "amount": "1050.00",
            "lines": [
                {"ledger": "Mehta Traders", "amount": "1050.00 Cr"},
                {"ledger": "Purchase Account", "amount": "1050.00 Dr"},
            ],
            "id": "1",
            "cancelled": False,
            "optional": False,
        },
    ]
    asked = tally.requests[-1]
    variables = asked.find("BODY/DESC/STATICVARIABLES")
    assert variables is not None
    assert (variables.findtext("SVFROMDATE"), variables.findtext("SVTODATE")) == ("20261101", "20261130")
    assert (
        asked.findtext("BODY/DESC/TDL/TDLMESSAGE/SYSTEM") == '$Date >= $$Date:"20261101" AND $Date <= $$Date:"20261130"'
    )

    year = {"from": "2026-01-01", "to": "2026-12-31"}
    assert [one["id"] for one in books.run("find_vouchers", year | {"type": "purchase"}, "")["vouchers"]] == ["3", "1"]
    assert [one["id"] for one in books.run("find_vouchers", year | {"party": "sons"}, "")["vouchers"]] == ["3"]
    assert [one["id"] for one in books.run("find_vouchers", year | {"party": "hdfc"}, "")["vouchers"]] == ["2"]
    assert [one["id"] for one in books.run("find_vouchers", year | {"words": "inv-2041"}, "")["vouchers"]] == ["1"]
    assert books.run("find_vouchers", year | {"limit": 1}, "")["more"] == 2

    # In educational mode Tally answers a period with everything it has: the dates are looked at again here.
    tally.educational = True
    assert [
        one["id"] for one in books.run("find_vouchers", {"from": "2026-11-01", "to": "2026-11-05"}, "")["vouchers"]
    ] == ["1"]


def test_a_period_is_checked_before_tally_is_asked(books: TallyBooks, tally: FakeTally) -> None:
    assert refusal(books, "find_vouchers", {"from": "2026-12-02", "to": "2026-12-01"}) == (
        "The period ends before it begins."
    )
    assert refusal(books, "find_vouchers", {"from": "2024-01-01", "to": "2026-12-01"}) == (
        "Ask for at most a year of vouchers at a time."
    )
    assert tally.requests == []
    recent = books.run("find_vouchers", {}, "")  # nothing said: the last month, up to today
    assert (date.fromisoformat(recent["to"]) - date.fromisoformat(recent["from"])).days == 30
    assert refusal(books, "close_the_books", {}) == (
        "This version of Opsdesk Connector does not know how to do “close_the_books” in Tally. It needs to be updated."
    )


# Posting


def test_a_purchase_is_posted_with_its_tax_lines(books: TallyBooks, tally: FakeTally) -> None:
    posted = books.run("post_voucher", PURCHASE, KEY)

    assert posted == {
        "company": COMPANY,
        "type": "Purchase",
        "date": "2026-12-01",
        "number": "1",
        "id": "101",
        "amount": "1050.00",
        "already": False,
        "warning": None,
    }
    [kept] = tally.vouchers
    assert (kept["type"], kept["date"], kept["view"]) == ("Purchase", "20261201", "Accounting Voucher View")
    # Ledgers are spelled as Tally spells them. A credit is positive, a debit negative.
    assert kept["party"] == "Mehta Traders"
    assert kept["lines"] == [
        ("Mehta Traders", Decimal("1050.00")),
        ("Purchase Account", Decimal("-1000.00")),
        ("Input CGST", Decimal("-25.00")),
        ("Input SGST", Decimal("-25.00")),
    ]
    assert (kept["reference"], kept["reference_date"]) == ("INV-2041", "20261128")
    # The supplier's bill is opened under the invoice's number, for the amount that is owed.
    assert kept["bills"] == [("Mehta Traders", "INV-2041", "New Ref", "1050.00")]
    assert kept["narration"] == f"Invoice INV-2041 from Mehta Traders {mark_of(KEY)}"
    assert kept["remote"] == remote_id(KEY)
    sent = tally.imports()[0]
    assert [sent.findtext(f"HEADER/{tag}") for tag in ("TALLYREQUEST", "TYPE", "ID")] == ["Import", "Data", "Vouchers"]
    assert sent.findtext("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY") == COMPANY
    made = sent.find("BODY/DATA/TALLYMESSAGE/VOUCHER")
    assert made is not None
    assert (made.get("ACTION"), made.findtext("ISINVOICE"), made.findtext("VOUCHERNUMBER")) == ("Create", "No", None)
    flags = [
        (e.findtext("ISDEEMEDPOSITIVE"), e.findtext("ISPARTYLEDGER")) for e in made.iterfind("ALLLEDGERENTRIES.LIST")
    ]
    assert flags == [("No", "Yes"), ("Yes", "No"), ("Yes", "No"), ("Yes", "No")]


def test_a_voucher_is_posted_once_whatever_is_lost_on_the_way(books: TallyBooks, tally: FakeTally) -> None:
    first = books.run("post_voucher", PURCHASE, KEY)
    asked = len(tally.requests)

    # Asked again with the same key: answered from the connector's record, and Tally is not asked.
    assert books.run("post_voucher", PURCHASE, KEY) == first
    assert len(tally.requests) == asked

    # The record is gone (the computer was set up anew): the voucher is found in Tally by its mark.
    forgetful = TallyBooks(Tally(url=tally.address), Store(":memory:"))
    again = forgetful.run("post_voucher", PURCHASE, KEY)
    assert again == first | {"already": True}
    assert len(tally.imports()) == 1

    # Tally does not give the narration back either: the voucher goes out again under the id Tally knows,
    # and Tally writes it over the one it has.
    tally.forgets_narrations = True
    blind = TallyBooks(Tally(url=tally.address), Store(":memory:"))
    third = blind.run("post_voucher", PURCHASE, KEY)
    assert (third["already"], third["id"], third["number"]) == (True, "101", "")
    assert len(tally.imports()) == 2
    assert len(tally.vouchers) == 1

    # Other work is another voucher.
    tally.forgets_narrations = False
    other = books.run("post_voucher", PURCHASE | {"reference": "INV-2042"}, "task-2:step-a:77aa")
    assert (other["number"], other["already"]) == ("2", False)
    assert len(tally.vouchers) == 2
    assert refusal(books, "post_voucher", PURCHASE, "") == (
        "A voucher is posted only with a key that says which piece of work it belongs to."
    )


def test_a_voucher_whose_answer_never_came_is_not_posted_again(
    books: TallyBooks, tally: FakeTally, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("opsdesk_connector.tally.WRITE_SECONDS", 0.3)
    # Companies, the day's vouchers and the ledgers are answered; then Tally takes the voucher and is slow.
    real = tally.handle

    def slow(path: str, query: dict[str, str], headers: Any, body: bytes) -> tuple[int, bytes]:
        answer = real(path, query, headers, body)
        if "<TALLYREQUEST>Import" in body.decode("utf-16-le") and len(tally.imports()) == 1:
            time.sleep(1.0)
        return answer

    monkeypatch.setattr(tally, "handle", slow)

    said = refusal(books, "post_voucher", PURCHASE)

    assert said == (
        "Tally did not answer in 0 seconds. It may be busy, or a message may be waiting on its screen. Whether it "
        "was done is not known. Trying again is safe: the same voucher is not posted twice."
    )
    again = books.run("post_voucher", PURCHASE, KEY)
    assert (again["number"], again["already"]) == ("1", True)
    assert (len(tally.vouchers), len(tally.imports())) == (1, 1)


def test_a_ledger_tally_does_not_have_is_named_before_anything_is_posted(books: TallyBooks, tally: FakeTally) -> None:
    wrong = PURCHASE | {"lines": [{"ledger": "Mehta Trader", "credit": "100"}, {"ledger": "Purchases", "debit": "100"}]}

    said = refusal(books, "post_voucher", wrong | {"party": ""})

    assert said == (
        "There is no ledger “Mehta Trader” in Tally (Northstar Distribution). Close to it: “Mehta Traders”. A ledger "
        "is created in Tally, not from Opsdesk."
    )
    lines = [{"ledger": "Mehta Traders", "credit": "100"}, {"ledger": "Freight Inward", "debit": "100"}]
    assert refusal(books, "post_voucher", PURCHASE | {"lines": lines}) == (
        "There is no ledger “Freight Inward” in Tally (Northstar Distribution). A ledger is created in Tally, not "
        "from Opsdesk."
    )
    assert tally.imports() == []
    assert tally.vouchers == []


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"type": "Stock Journal"}, "The voucher's type must be one of: Purchase, Sales, Payment, Receipt, Journal."),
        ({"date": "1 Dec"}, "The voucher needs its date, written like 2026-04-30."),
        (
            {"lines": [{"ledger": "HDFC Bank", "debit": "5"}]},
            "A voucher needs at least two lines: what is debited and what is credited.",
        ),
        ({"lines": [{"ledger": "HDFC Bank", "debit": "5"}] * 61}, "A voucher has at most 60 lines here."),
        (
            {"lines": [{"ledger": "", "debit": "5"}, {"ledger": "HDFC Bank", "credit": "5"}]},
            "Every line needs the name of its ledger.",
        ),
        ({"lines": ["HDFC Bank", "Mehta Traders"]}, "Every line needs the name of its ledger."),
        (
            {
                "lines": [
                    {"ledger": "HDFC Bank", "debit": "5", "credit": "5"},
                    {"ledger": "Mehta Traders", "credit": "5"},
                ]
            },
            "The line for “HDFC Bank” needs either a debit or a credit, not both and not neither.",
        ),
        (
            {"lines": [{"ledger": "HDFC Bank"}, {"ledger": "Mehta Traders", "credit": "5"}]},
            "The line for “HDFC Bank” needs either a debit or a credit, not both and not neither.",
        ),
        (
            {"lines": [{"ledger": "HDFC Bank", "debit": "five"}, {"ledger": "Mehta Traders", "credit": "5"}]},
            "“five” is not an amount (HDFC Bank). Write it like 12400.50.",
        ),
        (
            {"lines": [{"ledger": "HDFC Bank", "debit": "-5"}, {"ledger": "Mehta Traders", "credit": "5"}]},
            "The amount for HDFC Bank must be more than zero.",
        ),
        (
            {"lines": [{"ledger": "HDFC Bank", "debit": "5.005"}, {"ledger": "Mehta Traders", "credit": "5"}]},
            "The amount for HDFC Bank has more than two decimal places: 5.005.",
        ),
        (
            {"lines": [{"ledger": "HDFC Bank", "debit": "1000"}, {"ledger": "Mehta Traders", "credit": "1050"}]},
            "The voucher does not balance: debits are 1000.00 and credits are 1050.00.",
        ),
    ],
)
def test_a_voucher_that_is_not_right_never_reaches_tally(
    books: TallyBooks, tally: FakeTally, change: dict[str, Any], said: str
) -> None:
    assert refusal(books, "post_voucher", PURCHASE | change) == said
    assert tally.requests == []


def test_what_tally_refuses_is_said_in_words_people_can_act_on(books: TallyBooks, tally: FakeTally) -> None:
    tally.educational = True
    assert refusal(books, "post_voucher", PURCHASE | {"date": "2026-12-15"}) == (
        "Tally did not take the date 2026-12-15. It lies outside the company's books, or Tally runs in educational "
        "mode, which takes only the 1st, 2nd and 31st of a month."
    )
    tally.educational = False

    tally.numbered_by_hand = {"Purchase"}
    assert refusal(books, "post_voucher", PURCHASE) == (
        "Purchase vouchers are numbered by hand in this company's Tally. Give the voucher its number and post it again."
    )
    numbered = books.run("post_voucher", PURCHASE | {"number": "P/26-27/118"}, KEY)
    assert numbered["number"] == "P/26-27/118"
    assert tally.vouchers[0]["number"] == "P/26-27/118"
    assert tally.vouchers[0]["master"] == 101  # the refused ones left nothing behind


def test_tallys_own_refusals_are_understood() -> None:
    """Answers as Tally's documentation and captured answers print them."""
    asked = voucher_from(PURCHASE)
    # Help page "Sample XML": a voucher that does not balance.
    unbalanced = parse(
        b"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER><BODY><DATA>"
        b"<LINEERROR>Voucher totals do not match! Dr: 20,394.00 Dr Cr: 20,395.00 Cr Diff: 1.00 Cr         </LINEERROR>"
        b"<CREATED>0</CREATED><ALTERED>0</ALTERED><DELETED>0</DELETED><LASTVCHID>0</LASTVCHID><LASTMID>0</LASTMID>"
        b"<COMBINED>0</COMBINED><IGNORED>0</IGNORED><ERRORS>1</ERRORS><CANCELLED>0</CANCELLED>"
        b"<VCHNUMBER>1</VCHNUMBER><DESC></DESC></DATA></BODY></ENVELOPE>"
    )
    assert why_not(unbalanced, asked, COMPANY) == (
        "Tally did not take the voucher. It says: Voucher totals do not match! Dr: 20,394.00 Dr Cr: 20,395.00 Cr "
        "Diff: 1.00 Cr"
    )
    # Developer reference, case study 1: two vouchers created.
    created = parse(
        b"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DATA><IMPORTRESULT>"
        b"<CREATED>2</CREATED><ALTERED>0</ALTERED><LASTVCHID>119</LASTVCHID><LASTMID>0</LASTMID><COMBINED>0</COMBINED>"
        b"<IGNORED>0</IGNORED><ERRORS>0</ERRORS></IMPORTRESULT></DATA></BODY></ENVELOPE>"
    )
    assert why_not(created, asked, COMPANY) is None
    assert counted(created, "LASTVCHID") == 119
    # The older answer: counters directly in RESPONSE, a ledger missing, counted as an exception only.
    missing = parse(
        "<RESPONSE><LINEERROR>Ledger &apos;Probe Absent Ledger 01&apos; does not exist!</LINEERROR><CREATED>0</CREATED>"
        "<ALTERED>0</ALTERED><ERRORS>0</ERRORS><EXCEPTIONS>1</EXCEPTIONS></RESPONSE>".encode("utf-16-le")
    )
    assert why_not(missing, asked, COMPANY) == (
        "Tally did not take the voucher. It says: Ledger 'Probe Absent Ledger 01' does not exist!"
    )
    # No error is not yet a voucher: refused without a word.
    silent = parse(
        b"<RESPONSE><CREATED>0</CREATED><ALTERED>0</ALTERED><ERRORS>0</ERRORS><EXCEPTIONS>1</EXCEPTIONS></RESPONSE>"
    )
    assert why_not(silent, asked, COMPANY) == "Tally did not take the voucher. It says: nothing about why"
    nothing = parse(
        b"<ENVELOPE><HEADER><STATUS>0</STATUS></HEADER><BODY><DATA>DESC not found </DATA></BODY></ENVELOPE>"
    )
    assert why_not(nothing, asked, COMPANY) == "Tally did not take the voucher. It says: DESC not found"
    assert counted(parse(b"<RESPONSE><CREATED>many</CREATED></RESPONSE>"), "CREATED") == 0


def test_a_company_that_is_closed_while_posting_is_said(
    books: TallyBooks, tally: FakeTally, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tally.handle

    def closed_meanwhile(path: str, query: dict[str, str], headers: Any, body: bytes) -> tuple[int, bytes]:
        if "<TALLYREQUEST>Import" in body.decode("utf-16-le"):
            tally.companies = ["Northstar Retail"]
        return real(path, query, headers, body)

    monkeypatch.setattr(tally, "handle", closed_meanwhile)

    assert refusal(books, "post_voucher", PURCHASE) == (
        "The company “Northstar Distribution” is not open in Tally. Open it there and try again."
    )
    assert tally.vouchers == []


def test_a_payment_settles_the_bill_it_pays(books: TallyBooks, tally: FakeTally) -> None:
    payment = {
        "type": "Payment",
        "date": "2026-12-05",
        "party": "Mehta Traders",
        "bill": "INV-2041",
        "narration": "NEFT to Mehta Traders",
        "lines": [{"ledger": "Mehta Traders", "debit": "1050"}, {"ledger": "HDFC Bank", "credit": "1050"}],
    }

    posted = books.run("post_voucher", payment, "task-9:step-pay:1")

    assert (posted["type"], posted["amount"], posted["number"]) == ("Payment", "1050.00", "1")
    [kept] = tally.vouchers
    assert kept["lines"] == [("Mehta Traders", Decimal("-1050.00")), ("HDFC Bank", Decimal("1050.00"))]
    assert kept["bills"] == [("Mehta Traders", "INV-2041", "Agst Ref", "-1050.00")]
    assert kept["reference"] == ""

    journal = {
        "type": "journal",
        "date": "2026-12-31",
        "lines": [{"ledger": "Purchase Account", "debit": "500"}, {"ledger": "Mehta Traders", "credit": "500"}],
    }
    booked = books.run("post_voucher", journal, "task-9:step-accrue:1")
    assert (booked["type"], tally.vouchers[1]["bills"], tally.vouchers[1]["narration"]) == (
        "Journal",
        [],
        mark_of("task-9:step-accrue:1"),
    )


def test_a_voucher_tally_kept_without_its_lines_is_flagged(books: TallyBooks, tally: FakeTally) -> None:
    real = tally._voucher_rows

    def without_lines(root: ET.Element, described: ET.Element) -> list[str]:
        for kept in tally.vouchers:
            kept["lines"] = kept["lines"][:1]
        return real(root, described)

    books.run("find_ledgers", {}, "")
    tally._voucher_rows = without_lines  # type: ignore[method-assign]

    posted = books.run("post_voucher", PURCHASE, KEY)

    assert posted["warning"] == "Tally shows 1 of the voucher's 4 lines. Open the voucher in Tally and check it."


# Correcting and cancelling

RIGHT = PURCHASE | {
    "narration": "Invoice INV-2041 from Mehta Traders, corrected",
    "lines": [
        {"ledger": "Mehta Traders", "credit": "2100.00"},
        {"ledger": "Purchase Account", "debit": "2000"},
        {"ledger": "Input CGST", "debit": "50.00"},
        {"ledger": "Input SGST", "debit": "50.00"},
    ],
}


def test_a_wrong_voucher_is_corrected_where_it_stands(books: TallyBooks, tally: FakeTally) -> None:
    asked = {"first": KEY, "date": "2026-12-01"}
    assert books.run("find_posted", asked, "") == {"found": False}
    posted = books.run("post_voucher", PURCHASE, KEY)
    assert books.run("find_posted", asked, "") == {"found": True}
    assert refusal(books, "find_posted", {"first": KEY}, "") == "The request does not say which voucher is meant."

    corrected = books.run("correct_voucher", {"first": KEY, "was": PURCHASE, "now": RIGHT}, "fix-1")

    assert corrected == {
        "company": COMPANY,
        "type": "Purchase",
        "date": "2026-12-01",
        "number": posted["number"],
        "id": posted["id"],
        "amount": "2100.00",
        "already": False,
        "wrong": None,
    }
    [kept] = tally.vouchers
    assert kept["lines"][:2] == [("Mehta Traders", Decimal("2100.00")), ("Purchase Account", Decimal("-2000.00"))]
    # It keeps the mark it was posted with, so it is found again.
    assert kept["narration"] == f"Invoice INV-2041 from Mehta Traders, corrected {mark_of(KEY)}"
    made = tally.imports()[-1].find("BODY/DATA/TALLYMESSAGE/VOUCHER")
    assert made is not None
    # Named the way Tally's own samples name a voucher that is there.
    assert dict(made.attrib) == {
        "DATE": "01-Dec-2026",
        "TAGNAME": "MASTER ID",
        "TAGVALUE": "101",
        "VCHTYPE": "Purchase",
        "ACTION": "Alter",
        "OBJVIEW": "Accounting Voucher View",
    }

    # Asked again: from the record. Without the record: Tally already holds the corrected voucher.
    sent = len(tally.imports())
    assert books.run("correct_voucher", {"first": KEY, "was": PURCHASE, "now": RIGHT}, "fix-1") == corrected
    forgetful = TallyBooks(Tally(url=tally.address), Store(":memory:"))
    again = forgetful.run("correct_voucher", {"first": KEY, "was": PURCHASE, "now": RIGHT}, "fix-1")
    assert again == corrected | {"already": True}
    assert len(tally.imports()) == sent

    # A second correction starts from the first, and may move the voucher to another day.
    moved = RIGHT | {"date": "2026-12-02"}
    late = books.run("correct_voucher", {"first": KEY, "was": RIGHT, "now": moved}, "fix-2")
    assert (late["date"], late["wrong"], [one["date"] for one in tally.vouchers]) == ("2026-12-02", None, ["20261202"])


def test_only_a_voucher_as_opsdesk_posted_it_is_touched(books: TallyBooks, tally: FakeTally) -> None:
    ask = {"first": KEY, "was": PURCHASE, "now": RIGHT}
    assert refusal(books, "correct_voucher", ask, "fix") == (
        "The voucher Opsdesk posted is not in Tally on 2026-12-01 any more: someone deleted it, or gave it another "
        "date or narration. Nothing was changed."
    )
    books.run("post_voucher", PURCHASE, KEY)
    posted = len(tally.imports())

    # The accountant put the freight in.
    tally.vouchers[0]["lines"] = [("Mehta Traders", Decimal("1150.00")), ("Purchase Account", Decimal("-1150.00"))]
    changed = (
        "The Purchase voucher 1 of 2026-12-01 is not as Opsdesk posted it: someone changed it in Tally since. "
        "Nothing was changed. A person has to correct it in Tally."
    )
    assert refusal(books, "correct_voucher", ask, "fix") == changed
    assert refusal(books, "cancel_voucher", ask | {"reason": "wrong"}, "fix") == changed
    assert refusal(books, "correct_voucher", ask | {"now": RIGHT | {"type": "Journal"}}, "fix").startswith(
        "A Purchase voucher is not made a Journal voucher. Nothing was changed."
    )
    tally.vouchers[0]["cancelled"] = True
    assert refusal(books, "correct_voucher", ask, "fix") == (
        "The Purchase voucher 1 of 2026-12-01 is cancelled in Tally. Nothing was changed."
    )
    tally.vouchers = [tally.vouchers[0] | {"cancelled": False}] * 2
    assert "Tally has 2 vouchers with Opsdesk's mark" in refusal(books, "correct_voucher", ask, "fix")
    for payload, key in ((ask, ""), (ask | {"first": ""}, "fix")):
        assert refusal(books, "correct_voucher", payload, key) == (
            "A voucher is changed only with a key that says which piece of work it belongs to."
        )
    assert refusal(books, "correct_voucher", {"first": KEY}, "fix") == (
        "The request does not say which voucher is meant."
    )
    assert len(tally.imports()) == posted


def test_a_tally_that_adds_in_place_of_correcting_is_found_out(books: TallyBooks, tally: FakeTally) -> None:
    books.run("post_voucher", PURCHASE, KEY)
    tally.adds_when_altering = True

    corrected = books.run("correct_voucher", {"first": KEY, "was": PURCHASE, "now": RIGHT}, "fix-1")

    assert corrected["wrong"] == (
        "Tally added a voucher in place of correcting the first. It has 2 now: Purchase voucher 1 of 2026-12-01, "
        "Purchase voucher 2 of 2026-12-01. Open the voucher in Tally and check it."
    )


def test_a_voucher_is_cancelled_and_can_be_posted_again(books: TallyBooks, tally: FakeTally) -> None:
    books.run("post_voucher", PURCHASE, KEY)

    ask = {"first": KEY, "was": PURCHASE, "reason": "Posted twice by mistake"}
    cancelled = books.run("cancel_voucher", ask, "undo-1")

    assert (cancelled["number"], cancelled["already"], cancelled["wrong"]) == ("1", False, None)
    [kept] = tally.vouchers
    assert kept["cancelled"] is True
    assert kept["narration"] == (
        f"Invoice INV-2041 from Mehta Traders Cancelled: Posted twice by mistake {mark_of(KEY)}"
    )
    made = tally.imports()[-1].find("BODY/DATA/TALLYMESSAGE/VOUCHER")
    assert made is not None
    assert (made.get("ACTION"), made.get("TAGVALUE"), [child.tag for child in made]) == ("Cancel", "101", ["NARRATION"])
    # A lost answer, and a lost record: it is cancelled already.
    forgetful = TallyBooks(Tally(url=tally.address), Store(":memory:"))
    assert forgetful.run("cancel_voucher", ask, "undo-1") == cancelled | {"already": True}
    assert len(tally.imports()) == 2

    assert books.run("find_posted", {"first": KEY, "date": "2026-12-01"}, "") == {"found": False}
    # The same voucher is posted anew as new work: a cancelled one is not brought back.
    again = books.run("post_voucher", PURCHASE, f"{KEY}:1")
    assert (again["number"], again["already"], len(tally.vouchers)) == ("2", False, 2)
