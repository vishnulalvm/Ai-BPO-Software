"""Tally on this computer, asked the way Tally itself offers: XML over HTTP on its own port.

Reading (ledgers, stock items, vouchers of a period) asks Tally for a collection and picks from the
answer here, so no text from Opsdesk is ever put into a Tally formula. Posting sends one voucher at a
time, in accounting mode: ledger lines that balance.

A voucher is never posted twice. Three things see to it, each on its own:

1. The connector's record: work done under a key is answered from there.
2. A mark in the voucher's narration ("[Opsdesk 1a2b3c4d5e]"), looked for in Tally before posting.
3. The voucher's id for Tally (``REMOTEID``) comes from the key: Tally writes a voucher with an id it
   knows over the earlier one and does not add a second.

A voucher Opsdesk posted can be corrected (Tally's ``Alter``) and cancelled (``Cancel``; Tally keeps its
number), and no other: it is found by its mark, and touched only while it still is what Opsdesk posted. A
voucher someone changed in Tally since is left to people. Both are read back afterwards.

Tally does one thing at a time, so one request is open at a time. Its answers are read forgivingly: in
the encoding they come in, without the character references that are not XML, numbers with spaces around.
"""

import contextlib
import difflib
import hashlib
import re
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from .config import Tally
from .folders import RefusedError
from .store import Store

READ_SECONDS = 60.0
WRITE_SECONDS = 120.0
PROBE_SECONDS = 8.0
MAX_ANSWER = 64 * 1024 * 1024
VOUCHER_TYPES = ("Purchase", "Sales", "Payment", "Receipt", "Journal")
# A bill is opened by the voucher that creates the debt and settled by the one that pays it.
OPENS_BILL = ("Purchase", "Sales")
MOST_LINES = 60
MOST_AMOUNT = Decimal("9999999999999.99")
MOST_DAYS = 366
NOTHING = ("", "Not Applicable", "Primary")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

SWITCH_ON = (
    "Open Tally on this computer and check that it takes requests: in Tally, F1 (Help), Settings, Connectivity, "
    "“TallyPrime acts as” Both, port 9000."
)


class TallyError(RefusedError):
    """Tally did not do what was asked. ``str()`` is a sentence for whoever asked."""


# Reading an answer


def decode(data: bytes) -> str:
    """Tally answers in the encoding it was asked in, mostly without saying so at the start."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", "replace")
    if len(data) >= 2 and data[0] != 0 and data[1] == 0:
        return data.decode("utf-16-le", "replace")
    return data.decode("utf-8", "replace")


_REFERENCE = re.compile(r"&#(x[0-9A-Fa-f]{1,8}|[0-9]{1,10});")
_MARK = re.compile(r"\[Opsdesk [0-9a-f]{10}\]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def _allowed(code: int) -> bool:
    return code in (9, 10, 13) or 0x20 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF


def clean(text: str) -> str:
    """Without what Tally writes that XML does not allow, such as "&#4; Not Applicable"."""

    def keep(found: re.Match[str]) -> str:
        code = int(found[1][1:], 16) if found[1][0] in "xX" else int(found[1])
        return found[0] if _allowed(code) else ""

    return _CONTROL.sub("", _REFERENCE.sub(keep, text))


def parse(data: bytes) -> ET.Element:
    text = clean(decode(data)).strip()
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise TallyError("Tally's answer could not be read.")
    try:
        root = ET.fromstring(text)  # noqa: S314
    except ET.ParseError as error:
        raise TallyError("Tally's answer could not be read. Check that the address is Tally's own.") from error
    if root.tag.upper() not in ("ENVELOPE", "RESPONSE"):
        # Something answers at the address, and it is not Tally.
        raise TallyError("Tally's answer could not be read. Check that the address is Tally's own.")
    if root.tag.upper() == "RESPONSE" and len(root) == 0:
        # "Unknown Request, cannot be processed", or the greeting of something that is not Tally's XML door.
        raise TallyError(f"Tally did not take the request: {words(root.text)[:200] or 'it gave no reason'}.")
    return root


def words(text: str | None) -> str:
    return " ".join((text or "").split())


def value(row: ET.Element, tag: str) -> str:
    found = words(row.findtext(tag))
    return "" if found in NOTHING else found


def name_of(row: ET.Element) -> str:
    return words(row.get("NAME") or row.findtext("NAME") or row.findtext("LANGUAGENAME.LIST/NAME.LIST/NAME"))


def amount(text: str | None) -> Decimal | None:
    """An amount as Tally writes it: debit negative, credit positive. Some reports add "Dr" or "Cr"."""
    found = words(text).replace(",", "")
    side = found[-2:].casefold() if found[-2:].casefold() in ("dr", "cr") else ""
    try:
        number = Decimal(found[:-2].strip() if side else found)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    return -abs(number) if side == "dr" else abs(number) if side == "cr" else number


def sided(number: Decimal | None) -> str:
    """ "1250.00 Dr": the way an accountant reads a balance."""
    if number is None:
        return ""
    return f"{abs(number):.2f}" + (" Dr" if number < 0 else " Cr" if number > 0 else "")


def day(text: str | None) -> date | None:
    found = words(text)
    with contextlib.suppress(ValueError):
        if len(found) == 8 and found.isdigit():
            return date(int(found[:4]), int(found[4:6]), int(found[6:]))
        return date.fromisoformat(found)
    return None


def tally_day(when: date) -> str:
    return f"{when:%Y%m%d}"


def written_day(when: date) -> str:
    """ "02-Apr-2008": the way Tally's samples name the day of the voucher that is to be changed."""
    return f"{when.day:02d}-{MONTHS[when.month - 1]}-{when.year}"


# Building a request


def element(tag: str, *children: ET.Element, text: str | None = None, **attributes: str) -> ET.Element:
    made = ET.Element(tag, attributes)
    made.text = text
    made.extend(children)
    return made


def export(
    collection: str,
    kind: str,
    fields: str,
    *,
    company: str | None = None,
    period: tuple[date, date] | None = None,
    native: bool = False,
) -> ET.Element:
    """A request for a collection that is described in the request itself."""
    variables = [element("SVEXPORTFORMAT", text="$$SysName:XML")]
    if company:
        variables.append(element("SVCURRENTCOMPANY", text=company))
    described = element("COLLECTION", element("TYPE", text=kind), NAME=collection, ISMODIFY="No")
    message = element("TDLMESSAGE")
    if native:
        described.set("ISINITIALIZE", "Yes")
        described.extend(element("NATIVEMETHOD", text=field) for field in fields.split(","))
    else:
        described.append(element("FETCH", text=fields))
    if period is not None:
        # The two dates choose the period Tally loads; the formula chooses the vouchers. Both are needed.
        first, last = tally_day(period[0]), tally_day(period[1])
        variables += [element("SVFROMDATE", text=first, TYPE="Date"), element("SVTODATE", text=last, TYPE="Date")]
        within = f'$Date >= $$Date:"{first}" AND $Date <= $$Date:"{last}"'
        message.append(element("SYSTEM", text=within, TYPE="Formulae", NAME="OpsdeskPeriod"))
        described.append(element("FILTERS", text="OpsdeskPeriod"))
    message.append(described)
    return element(
        "ENVELOPE",
        element(
            "HEADER",
            element("VERSION", text="1"),
            element("TALLYREQUEST", text="Export"),
            element("TYPE", text="Collection"),
            element("ID", text=collection),
        ),
        element("BODY", element("DESC", element("STATICVARIABLES", *variables), element("TDL", message))),
    )


# A voucher to post


@dataclass(frozen=True)
class Line:
    ledger: str
    # Positive: a debit. Negative: a credit.
    debit: Decimal


@dataclass(frozen=True)
class Voucher:
    kind: str
    on: date
    lines: tuple[Line, ...]
    party: str = ""
    reference: str = ""
    reference_date: date | None = None
    narration: str = ""
    number: str = ""
    bill: str = ""

    @property
    def total(self) -> Decimal:
        return sum((line.debit for line in self.lines if line.debit > 0), Decimal(0))


def money(given: object, what: str) -> Decimal:
    text = str(given if given is not None else "").replace(",", "").replace("₹", "").strip()
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise TallyError(f"“{given}” is not an amount ({what}). Write it like 12400.50.") from None
    if not number.is_finite() or number <= 0 or number > MOST_AMOUNT:
        raise TallyError(f"The amount for {what} must be more than zero.")
    if number != number.quantize(Decimal("0.01")):
        raise TallyError(f"The amount for {what} has more than two decimal places: {given}.")
    return number.quantize(Decimal("0.01"))


def voucher_from(payload: dict[str, Any]) -> Voucher:
    """The voucher Opsdesk asks for, checked before Tally sees any of it."""
    kind = next(
        (known for known in VOUCHER_TYPES if known.casefold() == words(str(payload.get("type"))).casefold()), ""
    )
    if not kind:
        raise TallyError(f"The voucher's type must be one of: {', '.join(VOUCHER_TYPES)}.")
    when = day(str(payload.get("date") or ""))
    if when is None:
        raise TallyError("The voucher needs its date, written like 2026-04-30.")
    given = payload.get("lines")
    if not isinstance(given, list) or len(given) < 2:
        raise TallyError("A voucher needs at least two lines: what is debited and what is credited.")
    if len(given) > MOST_LINES:
        raise TallyError(f"A voucher has at most {MOST_LINES} lines here.")
    lines = []
    for one in given:
        ledger = words(str(one.get("ledger") or "")) if isinstance(one, dict) else ""
        if not ledger or len(ledger) > 200:
            raise TallyError("Every line needs the name of its ledger.")
        debit, credit = one.get("debit"), one.get("credit")
        if (debit in (None, "")) == (credit in (None, "")):
            raise TallyError(f"The line for “{ledger}” needs either a debit or a credit, not both and not neither.")
        lines.append(Line(ledger, money(debit, ledger) if debit not in (None, "") else -money(credit, ledger)))
    debits = sum((line.debit for line in lines if line.debit > 0), Decimal(0))
    credited = -sum((line.debit for line in lines if line.debit < 0), Decimal(0))
    if debits != credited:
        raise TallyError(f"The voucher does not balance: debits are {debits:.2f} and credits are {credited:.2f}.")
    reference_date = day(str(payload.get("reference_date") or "")) if payload.get("reference_date") else None
    return Voucher(
        kind,
        when,
        tuple(lines),
        party=words(str(payload.get("party") or ""))[:200],
        reference=words(str(payload.get("reference") or ""))[:100],
        reference_date=reference_date,
        narration=words(str(payload.get("narration") or ""))[:500],
        number=words(str(payload.get("number") or ""))[:50],
        bill=words(str(payload.get("bill") or ""))[:100],
    )


def mark_of(key: str) -> str:
    """What the voucher's narration ends with, so that it is found again whatever else is lost."""
    return f"[Opsdesk {hashlib.sha256(key.encode()).hexdigest()[:10]}]"


def remote_id(key: str) -> str:
    return f"opsdesk-{hashlib.sha256(key.encode()).hexdigest()[:32]}"


def voucher_import(voucher: Voucher, company: str, key: str, *, over: dict[str, Any] | None = None) -> ET.Element:
    """One voucher in accounting mode. A debit is ISDEEMEDPOSITIVE Yes with a negative AMOUNT, a credit is
    No with a positive one: Tally's own samples, for every voucher type. ``over``: the voucher in Tally
    that this one is written over; it keeps the mark it was posted with (``key`` is its first key)."""
    if over is None:
        made = element("VOUCHER", REMOTEID=remote_id(key), VCHTYPE=voucher.kind, ACTION="Create")
    else:
        made = known_voucher(over, "Alter")
    made.set("OBJVIEW", "Accounting Voucher View")
    made.append(element("DATE", text=tally_day(voucher.on)))
    made.append(element("EFFECTIVEDATE", text=tally_day(voucher.on)))
    made.append(element("VOUCHERTYPENAME", text=voucher.kind))
    if voucher.number:
        made.append(element("VOUCHERNUMBER", text=voucher.number))
    if voucher.reference:
        made.append(element("REFERENCE", text=voucher.reference))
        made.append(element("REFERENCEDATE", text=tally_day(voucher.reference_date or voucher.on)))
    if voucher.party:
        made.append(element("PARTYLEDGERNAME", text=voucher.party))
    made.append(element("NARRATION", text=f"{voucher.narration} {mark_of(key)}".strip()))
    made.append(element("PERSISTEDVIEW", text="Accounting Voucher View"))
    made.append(element("ISINVOICE", text="No"))
    bill = voucher.bill or (voucher.reference if voucher.kind in OPENS_BILL else "")
    for line in voucher.lines:
        is_party = bool(voucher.party) and line.ledger.casefold() == voucher.party.casefold()
        written = f"{-line.debit:.2f}"
        entry = element(
            "ALLLEDGERENTRIES.LIST",
            element("LEDGERNAME", text=line.ledger),
            element("ISDEEMEDPOSITIVE", text="Yes" if line.debit > 0 else "No"),
            element("ISPARTYLEDGER", text="Yes" if is_party else "No"),
            element("AMOUNT", text=written),
        )
        if is_party and bill:
            # Tally leaves this out by itself for a ledger that does not keep its bills one by one.
            entry.append(
                element(
                    "BILLALLOCATIONS.LIST",
                    element("NAME", text=bill),
                    element("BILLTYPE", text="New Ref" if voucher.kind in OPENS_BILL else "Agst Ref"),
                    element("AMOUNT", text=written),
                )
            )
        made.append(entry)
    return imported(made, company)


def known_voucher(there: dict[str, Any], action: str) -> ET.Element:
    """A voucher that is in Tally, named the way Tally wants it for a change: its day, its type, its id."""
    return element(
        "VOUCHER",
        DATE=written_day(date.fromisoformat(there["date"])),
        TAGNAME="MASTER ID",
        TAGVALUE=there["master"],
        VCHTYPE=there["type"],
        ACTION=action,
    )


def imported(made: ET.Element, company: str) -> ET.Element:
    message = element("TALLYMESSAGE", made)
    message.set("xmlns:UDF", "TallyUDF")
    return element(
        "ENVELOPE",
        element(
            "HEADER",
            element("VERSION", text="1"),
            element("TALLYREQUEST", text="Import"),
            element("TYPE", text="Data"),
            element("ID", text="Vouchers"),
        ),
        element(
            "BODY",
            element("DESC", element("STATICVARIABLES", element("SVCURRENTCOMPANY", text=company))),
            element("DATA", message),
        ),
    )


def counted(root: ET.Element, tag: str) -> int:
    found = next(root.iter(tag), None)
    try:
        return int(words(found.text if found is not None else "") or 0)
    except ValueError:
        return 0


def why_not(root: ET.Element, voucher: Voucher, company: str) -> str | None:
    """Why Tally did not take the voucher, as a sentence. None: it took it.

    "No errors" is not enough: Tally can refuse a voucher and count it as an exception only."""
    said = "; ".join(words(error.text) for error in root.iter("LINEERROR") if words(error.text))
    taken = counted(root, "CREATED") + counted(root, "ALTERED") + counted(root, "CANCELLED")
    if not said and not counted(root, "ERRORS") and not counted(root, "EXCEPTIONS") and taken >= 1:
        return None
    if not said:
        said = words(root.findtext("BODY/DATA"))[:200] if root.find("BODY/DATA/IMPORTRESULT") is None else ""
    if "svcurrentcompany" in said.casefold():
        return f"The company “{company}” is not open in Tally. Open it there and try again."
    if "voucher date is missing" in said.casefold():
        return (
            f"Tally did not take the date {voucher.on.isoformat()}. It lies outside the company's books, or Tally "
            "runs in educational mode, which takes only the 1st, 2nd and 31st of a month."
        )
    if "voucher number cannot be left blank" in said.casefold():
        return (
            f"{voucher.kind} vouchers are numbered by hand in this company's Tally. Give the voucher its number "
            "and post it again."
        )
    return f"Tally did not take the voucher. It says: {said[:600] or 'nothing about why'}"


def same(there: dict[str, Any], voucher: Voucher) -> bool:
    """Whether the voucher in Tally is this one, as far as Tally shows it. Its party counts only where the
    voucher names one: without, Tally fills in its own."""

    def sums(lines: Sequence[tuple[str, Decimal | None]]) -> dict[str, Decimal]:
        found: dict[str, Decimal] = {}
        for ledger, number in lines:
            found[ledger.casefold()] = found.get(ledger.casefold(), Decimal(0)) + (number or Decimal(0))
        return found

    kept = _MARK.sub("", there["narration"])
    return (
        there["type"].casefold() == voucher.kind.casefold()
        and there["date"] == voucher.on.isoformat()
        and sums([(line["ledger"], amount(line["amount"])) for line in there["lines"]])
        == sums([(line.ledger, -line.debit) for line in voucher.lines])
        and there["reference"].casefold() == voucher.reference.casefold()
        and words(kept) == words(voucher.narration)
        and (not voucher.party or there["party"].casefold() == voucher.party.casefold())
        and (not voucher.number or there["number"] == voucher.number)
    )


def called(there: dict[str, Any]) -> str:
    """ "Purchase voucher 12 of 2026-12-01": what a person looks for in Tally."""
    return f"{there['type']} voucher {there['number']}".strip() + f" of {there['date']}"


class TallyBooks:
    """The company's books in Tally: what the connector's ``tally`` commands do."""

    def __init__(self, config: Tally, store: Store) -> None:
        self.config = config
        self.store = store
        self._lock = threading.Lock()
        # Tally is on this computer or beside it: never through a proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # Asking

    def _ask(self, envelope: ET.Element, *, seconds: float = READ_SECONDS, writing: bool = False) -> ET.Element:
        url = self.config.url
        if urlsplit(url).scheme not in ("http", "https"):
            raise TallyError(f"“{url}” is not an address Tally can answer at. It looks like http://localhost:9000.")
        body = ET.tostring(envelope, encoding="unicode").encode("utf-16-le")
        headers = {"Content-Type": "text/xml;charset=utf-16", "Content-Length": str(len(body))}
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
        try:
            with self._lock, self._opener.open(request, timeout=seconds) as answer:
                data: bytes = answer.read(MAX_ANSWER + 1)
        except TimeoutError as error:
            raise self._slow(seconds, writing) from error
        except urllib.error.HTTPError as error:
            raise TallyError(f"Tally answered with an error ({error.code}) at {url}. {SWITCH_ON}") from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise self._slow(seconds, writing) from error
            raise TallyError(f"Tally does not answer at {url}. {SWITCH_ON}") from error
        except OSError as error:
            raise TallyError(f"Tally does not answer at {url}. {SWITCH_ON}") from error
        if len(data) > MAX_ANSWER:
            raise TallyError("Tally's answer is too large to read. Ask for a shorter period.")
        return parse(data)

    @staticmethod
    def _slow(seconds: float, writing: bool) -> TallyError:
        waited = (
            f"Tally did not answer in {seconds:.0f} seconds. It may be busy, or a message may be waiting on its screen."
        )
        if writing:
            return TallyError(
                f"{waited} Whether it was done is not known. Trying again is safe: the same voucher is not "
                "posted twice."
            )
        return TallyError(waited)

    def _rows(self, envelope: ET.Element, *, seconds: float = READ_SECONDS) -> list[ET.Element]:
        root = self._ask(envelope, seconds=seconds)
        if words(root.findtext("HEADER/STATUS")) in ("0", "-1"):
            raise TallyError(
                f"Tally did not answer the question: {words(root.findtext('BODY/DATA'))[:200] or 'no reason'}."
            )
        return list(root.iterfind("BODY/DATA/COLLECTION/*"))

    # Which company

    def companies(self, *, seconds: float | None = None) -> list[str]:
        """The companies that are open in Tally now. Raises ``TallyError`` when Tally does not answer."""
        rows = self._rows(export("OpsdeskCompanies", "Company", "NAME", native=True), seconds=seconds or PROBE_SECONDS)
        return [name[:120] for name in (name_of(row) for row in rows) if name][:50]

    def _chosen(self, open_now: list[str]) -> tuple[str | None, str | None]:
        """The company Opsdesk works in, and what is wrong when it cannot."""
        wanted = self.config.company
        if not open_now:
            return wanted, "Tally is running, but no company is open in it. Open the company's books in Tally."
        if wanted:
            found = next((name for name in open_now if name.casefold() == wanted.casefold()), None)
            return (found, None) if found else (wanted, f"“{wanted}” is not open in Tally. Open it there.")
        if len(open_now) > 1:
            return None, (
                "Several companies are open in Tally and none is chosen for Opsdesk. On the computer, run: "
                "opsdesk-connector tally --company NAME"
            )
        return open_now[0], None

    def health(self) -> dict[str, Any]:
        try:
            open_now = self.companies()
        except TallyError as error:
            return {"reachable": False, "company": self.config.company, "companies": [], "problem": str(error)[:300]}
        company, problem = self._chosen(open_now)
        return {"reachable": True, "company": company, "companies": open_now, "problem": problem}

    def _company(self) -> str:
        # Asked every time: with a company that is not open, Tally answers a question with nothing at all,
        # which would read as empty books.
        company, problem = self._chosen(self.companies(seconds=READ_SECONDS))
        if problem or company is None:
            raise TallyError(problem or "No company is open in Tally.")
        return company

    # Commands

    def run(self, command: str, payload: dict[str, Any], key: str) -> dict[str, Any]:
        if command == "find_ledgers":
            return self.find_ledgers(payload)
        if command == "find_stock_items":
            return self.find_stock_items(payload)
        if command == "find_vouchers":
            return self.find_vouchers(payload)
        if command == "post_voucher":
            return self.post_voucher(payload, key)
        if command == "find_posted":
            return self.find_posted(payload)
        if command == "correct_voucher":
            return self.correct_voucher(payload, key)
        if command == "cancel_voucher":
            return self.cancel_voucher(payload, key)
        raise TallyError(
            f"This version of Opsdesk Connector does not know how to do “{command}” in Tally. It needs to be updated."
        )

    def _ledgers(self, company: str) -> list[dict[str, str]]:
        fields = "NAME, PARENT, OPENINGBALANCE, CLOSINGBALANCE, PARTYGSTIN, LEDGSTREGDETAILS.LIST"
        ledgers = []
        for row in self._rows(export("OpsdeskLedgers", "Ledger", fields, company=company)):
            name = name_of(row)
            if not name:
                continue
            # Where the GSTIN is kept changed between Tally's versions: read both places.
            registered = [value(one, "GSTIN") for one in row.iterfind("LEDGSTREGDETAILS.LIST")]
            ledgers.append(
                {
                    "name": name,
                    "group": value(row, "PARENT"),
                    "gstin": value(row, "PARTYGSTIN") or next((one for one in reversed(registered) if one), ""),
                    "opening": sided(amount(row.findtext("OPENINGBALANCE"))),
                    "closing": sided(amount(row.findtext("CLOSINGBALANCE"))),
                }
            )
        return ledgers

    def find_ledgers(self, payload: dict[str, Any]) -> dict[str, Any]:
        company = self._company()
        group = words(str(payload.get("group") or "")).casefold()
        found = [
            ledger
            for ledger in self._ledgers(company)
            if matches(str(payload.get("words") or ""), ledger["name"], ledger["gstin"])
            and (not group or group in ledger["group"].casefold())
        ]
        return {"company": company} | page(found, payload, "ledgers", str(payload.get("words") or ""))

    def find_stock_items(self, payload: dict[str, Any]) -> dict[str, Any]:
        company = self._company()
        fields = "NAME, PARENT, BASEUNITS, CLOSINGBALANCE, CLOSINGRATE, CLOSINGVALUE"
        items = []
        for row in self._rows(export("OpsdeskStockItems", "StockItem", fields, company=company)):
            name = name_of(row)
            if name and matches(str(payload.get("words") or ""), name, value(row, "PARENT")):
                closing = amount(row.findtext("CLOSINGVALUE"))
                items.append(
                    {
                        "name": name,
                        "group": value(row, "PARENT"),
                        "unit": value(row, "BASEUNITS"),
                        # Tally writes a quantity and a rate with their unit: "100 nos", "15.00/nos".
                        "quantity": value(row, "CLOSINGBALANCE"),
                        "rate": value(row, "CLOSINGRATE"),
                        "value": f"{abs(closing):.2f}" if closing is not None else "",
                    }
                )
        return {"company": company} | page(items, payload, "items", str(payload.get("words") or ""))

    def _vouchers(self, company: str, first: date, last: date) -> list[dict[str, Any]]:
        fields = (
            "DATE, VOUCHERNUMBER, VOUCHERTYPENAME, PARTYLEDGERNAME, NARRATION, REFERENCE, GUID, MASTERID, "
            "ISCANCELLED, ISOPTIONAL, ALLLEDGERENTRIES.*"
        )
        vouchers = []
        for row in self._rows(export("OpsdeskVouchers", "Voucher", fields, company=company, period=(first, last))):
            when = day(row.findtext("DATE"))
            # Tally can answer with more than the period (it does in educational mode): looked at again here.
            if when is None or not first <= when <= last:
                continue
            lines = []
            for entry in [*row.iterfind("ALLLEDGERENTRIES.LIST"), *row.iterfind("LEDGERENTRIES.LIST")]:
                sum_ = amount(entry.findtext("AMOUNT"))
                if value(entry, "LEDGERNAME") and sum_ is not None:
                    lines.append({"ledger": value(entry, "LEDGERNAME"), "amount": sided(sum_)})
            debits = [amount(entry["amount"]) for entry in lines if entry["amount"].endswith("Dr")]
            vouchers.append(
                {
                    "date": when.isoformat(),
                    "type": value(row, "VOUCHERTYPENAME") or words(row.get("VCHTYPE")),
                    "number": value(row, "VOUCHERNUMBER"),
                    "party": value(row, "PARTYLEDGERNAME"),
                    "reference": value(row, "REFERENCE"),
                    "narration": value(row, "NARRATION"),
                    "amount": f"{sum((abs(one) for one in debits if one is not None), Decimal(0)):.2f}",
                    "lines": lines[:MOST_LINES],
                    "id": value(row, "MASTERID") or value(row, "GUID"),
                    "master": value(row, "MASTERID"),
                    "cancelled": value(row, "ISCANCELLED").casefold() == "yes",
                    "optional": value(row, "ISOPTIONAL").casefold() == "yes",
                }
            )
        return vouchers

    def find_vouchers(self, payload: dict[str, Any]) -> dict[str, Any]:
        last = day(str(payload.get("to") or "")) or date.today()
        first = day(str(payload.get("from") or "")) or last - timedelta(days=30)
        if first > last:
            raise TallyError("The period ends before it begins.")
        if (last - first).days > MOST_DAYS:
            raise TallyError("Ask for at most a year of vouchers at a time.")
        company = self._company()
        kind = words(str(payload.get("type") or "")).casefold()
        party = str(payload.get("party") or "")
        found = [
            voucher
            for voucher in self._vouchers(company, first, last)
            if (not kind or voucher["type"].casefold() == kind)
            and matches(party, voucher["party"], *(line["ledger"] for line in voucher["lines"]))
            and matches(
                str(payload.get("words") or ""),
                voucher["narration"],
                voucher["reference"],
                voucher["number"],
                voucher["party"],
            )
        ]
        found.sort(key=lambda voucher: voucher["date"], reverse=True)
        for voucher in found:
            voucher["narration"] = voucher["narration"][:500]
            del voucher["master"]
        return {"company": company, "from": first.isoformat(), "to": last.isoformat()} | page(
            found, payload, "vouchers"
        )

    def post_voucher(self, payload: dict[str, Any], key: str) -> dict[str, Any]:
        if not key:
            raise TallyError("A voucher is posted only with a key that says which piece of work it belongs to.")
        before = self.store.done(key)
        if before is not None:
            return before
        voucher = voucher_from(payload)
        company = self._company()
        voucher = self._as_in_tally(voucher, company)
        mark = mark_of(key)
        posted = self._marked(company, voucher.on, mark)
        already = posted is not None
        if posted is None:
            root = self._ask(voucher_import(voucher, company, key), seconds=WRITE_SECONDS, writing=True)
            refusal = why_not(root, voucher, company)
            if refusal is not None:
                raise TallyError(refusal)
            # Tally knew the id: it wrote over the voucher it had, which is this one.
            already = counted(root, "CREATED") == 0
            posted = self._marked(company, voucher.on, mark, gently=True) or {
                "id": str(counted(root, "LASTVCHID") or "")
            }
        result = {
            "company": company,
            "type": voucher.kind,
            "date": voucher.on.isoformat(),
            "number": posted.get("number") or "",
            "id": posted.get("id") or "",
            "amount": f"{voucher.total:.2f}",
            "already": already,
            "warning": None,
        }
        if "lines" in posted and len(posted["lines"]) < len(voucher.lines):
            result["warning"] = (
                f"Tally shows {len(posted['lines'])} of the voucher's {len(voucher.lines)} lines. Open the voucher "
                "in Tally and check it."
            )
        self.store.remember(key, result)
        return result

    def _as_in_tally(self, voucher: Voucher, company: str) -> Voucher:
        """The voucher with every ledger spelled as Tally spells it. A ledger Tally does not have is said
        here, with the names that come close, before anything is posted."""
        known = {ledger["name"].casefold(): ledger["name"] for ledger in self._ledgers(company)}

        def spelled(name: str) -> str:
            found = known.get(name.casefold())
            if found is None:
                close = difflib.get_close_matches(name.casefold(), list(known), n=3, cutoff=0.6)
                hint = f" Close to it: {', '.join(f'“{known[one]}”' for one in close)}." if close else ""
                raise TallyError(
                    f"There is no ledger “{name}” in Tally ({company}).{hint} A ledger is created in Tally, not "
                    "from Opsdesk."
                )
            return found

        lines = tuple(Line(spelled(line.ledger), line.debit) for line in voucher.lines)
        return replace(voucher, lines=lines, party=spelled(voucher.party) if voucher.party else "")

    def find_posted(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Whether the voucher of this key (``first``) is in Tally on this day (``date``): asked when an answer
        got lost."""
        when, first = day(str(payload.get("date") or "")), str(payload.get("first") or "")
        if when is None or not first:
            raise TallyError("The request does not say which voucher is meant.")
        return {"found": self._marked(self._company(), when, mark_of(first)) is not None}

    # Correcting and cancelling what was posted

    def correct_voucher(self, payload: dict[str, Any], key: str) -> dict[str, Any]:
        """Write a corrected voucher over one that Opsdesk posted. ``first``: the key it was posted with;
        ``was``: what Opsdesk last wrote there; ``now``: what it should be."""
        before, first = self._again(payload, key)
        if before is not None:
            return before
        was, now = voucher_from(_part(payload, "was")), voucher_from(_part(payload, "now"))
        if was.kind != now.kind:
            raise TallyError(
                f"A {was.kind} voucher is not made a {now.kind} voucher. Nothing was changed. The {was.kind} voucher "
                f"has to be cancelled first, and the {now.kind} voucher posted after that."
            )
        company = self._company()
        now = self._as_in_tally(now, company)
        mark = mark_of(first)
        days = (was.on, now.on)
        there = self._ours(company, days, mark)
        already = same(there, now) and not same(there, was)
        if not already:
            self._untouched(there, was)
            root = self._ask(voucher_import(now, company, first, over=there), seconds=WRITE_SECONDS, writing=True)
            refusal = why_not(root, now, company)
            if refusal is not None:
                raise TallyError(refusal)
        wrong = None if already else self._read_back(company, days, mark, now)
        shown = there | {"date": now.on.isoformat(), "number": now.number or there["number"]}
        result = self._result(company, shown, now.total, already=already, wrong=wrong)
        self.store.remember(key, result)
        return result

    def cancel_voucher(self, payload: dict[str, Any], key: str) -> dict[str, Any]:
        """Cancel a voucher that Opsdesk posted: Tally keeps its number and takes its amounts out of the
        books. ``first`` and ``was`` as in ``correct_voucher``; ``reason``: what its narration then says."""
        before, first = self._again(payload, key)
        if before is not None:
            return before
        was = voucher_from(_part(payload, "was"))
        company = self._company()
        mark = mark_of(first)
        there = self._ours(company, (was.on,), mark, cancelled=True)
        already, wrong = bool(there["cancelled"]), None
        if not already:
            self._untouched(there, was)
            reason = words(str(payload.get("reason") or ""))[:200]
            made = known_voucher(there, "Cancel")
            narration = " ".join(
                part for part in (was.narration, f"Cancelled: {reason}" if reason else "", mark) if part
            )
            made.append(element("NARRATION", text=narration))
            root = self._ask(imported(made, company), seconds=WRITE_SECONDS, writing=True)
            refusal = why_not(root, was, company)
            if refusal is not None:
                raise TallyError(refusal)
            wrong = self._cancelled(company, there)
        result = self._result(company, there, was.total, already=already, wrong=wrong)
        self.store.remember(key, result)
        return result

    def _again(self, payload: dict[str, Any], key: str) -> tuple[dict[str, Any] | None, str]:
        first = str(payload.get("first") or "")
        if not key or not first:
            raise TallyError("A voucher is changed only with a key that says which piece of work it belongs to.")
        return self.store.done(key), first

    def _ours(self, company: str, days: tuple[date, ...], mark: str, *, cancelled: bool = False) -> dict[str, Any]:
        """The voucher Opsdesk posted, found by its mark on the day it was posted to. Raises when it is not
        there any more: what happened to it is for a person to say."""
        marked = [
            voucher
            for when in dict.fromkeys(days)
            for voucher in self._vouchers(company, when, when)
            if mark in voucher["narration"]
        ]
        standing = [voucher for voucher in marked if not voucher["cancelled"]]
        if len(standing) > 1:
            raise TallyError(
                f"Tally has {len(standing)} vouchers with Opsdesk's mark {mark}: "
                f"{', '.join(called(one) for one in standing)}. Nothing was changed. A person has to look at them."
            )
        if standing or (cancelled and marked):
            there = (standing or marked)[0]
            if not there["master"]:
                raise TallyError(f"Tally does not say the id of the {called(there)}. Nothing was changed.")
            return there
        if marked:
            raise TallyError(f"The {called(marked[0])} is cancelled in Tally. Nothing was changed.")
        raise TallyError(
            f"The voucher Opsdesk posted is not in Tally on {days[0].isoformat()} any more: someone deleted it, or "
            "gave it another date or narration. Nothing was changed."
        )

    @staticmethod
    def _untouched(there: dict[str, Any], was: Voucher) -> None:
        if not same(there, was):
            raise TallyError(
                f"The {called(there)} is not as Opsdesk posted it: someone changed it in Tally since. Nothing was "
                "changed. A person has to correct it in Tally."
            )

    def _read_back(self, company: str, days: tuple[date, ...], mark: str, now: Voucher) -> str | None:
        """What is wrong in Tally after a correction, as a sentence. None: it holds the corrected voucher, once."""
        try:
            standing = [
                voucher
                for when in dict.fromkeys(days)
                for voucher in self._vouchers(company, when, when)
                if mark in voucher["narration"] and not voucher["cancelled"]
            ]
        except TallyError:
            return "Tally took the correction, and could not be asked afterwards how the voucher is now."
        if len(standing) == 1 and same(standing[0], now):
            return None
        if len(standing) > 1:
            return (
                f"Tally added a voucher in place of correcting the first. It has {len(standing)} now: "
                f"{', '.join(called(one) for one in standing)}."
            )
        return "Tally took the correction, and the voucher is not as it should be."

    def _cancelled(self, company: str, there: dict[str, Any]) -> str | None:
        when = date.fromisoformat(there["date"])
        try:
            now = [one for one in self._vouchers(company, when, when) if one["master"] == there["master"]]
        except TallyError:
            return "Tally took the cancellation, and could not be asked afterwards how the voucher is now."
        if all(one["cancelled"] for one in now):
            return None
        return "Tally took the cancellation, and the voucher is still not cancelled."

    @staticmethod
    def _result(
        company: str, there: dict[str, Any], total: Decimal, *, already: bool, wrong: str | None
    ) -> dict[str, Any]:
        return {
            "company": company,
            "type": there["type"],
            "date": there["date"],
            "number": there["number"],
            "id": there["id"],
            "amount": f"{total:.2f}",
            "already": already,
            # Not None: a person has to open the voucher in Tally.
            "wrong": f"{wrong} Open the voucher in Tally and check it." if wrong else None,
        }

    def _marked(self, company: str, when: date, mark: str, *, gently: bool = False) -> dict[str, Any] | None:
        """The voucher of that day whose narration carries the mark. ``gently``: the voucher is posted, so a
        look that fails is no reason to say that posting did."""
        try:
            vouchers = self._vouchers(company, when, when)
        except TallyError:
            if gently:
                return None
            raise
        return next(
            (voucher for voucher in vouchers if mark in voucher["narration"] and not voucher["cancelled"]), None
        )


def _part(payload: dict[str, Any], name: str) -> dict[str, Any]:
    found = payload.get(name)
    if not isinstance(found, dict):
        raise TallyError("The request does not say which voucher is meant.")
    return found


def matches(asked: str, *texts: str) -> bool:
    """Every word that was asked for is in one of the texts. Nothing asked: everything matches."""
    where = " ".join(texts).casefold()
    return all(word in where for word in asked.casefold().split())


def page(found: list[dict[str, Any]], payload: dict[str, Any], what: str, asked: str = "") -> dict[str, Any]:
    try:
        limit = min(max(int(payload.get("limit") or 30), 1), 100)
    except (TypeError, ValueError):
        limit = 30
    if asked:
        # The name that is exactly what was asked comes first, then those that begin with it.
        exact, begins = asked.casefold().strip(), asked.casefold().strip()
        found.sort(key=lambda one: (one["name"].casefold() != exact, not one["name"].casefold().startswith(begins)))
    return {what: found[:limit], "more": max(len(found) - limit, 0)}
