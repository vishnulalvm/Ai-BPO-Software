"""A pretend Tally: it takes the XML requests the connector sends and answers the way Tally's own
documentation and captured answers show.

It is strict where Tally is strict (a body in UTF-16 must say so, an unescaped "&" spoils the request,
vouchers must balance, ledgers must exist) and odd where Tally is odd: answers in UTF-16 without a mark
at the start, "&#4;" in front of "Not Applicable", numbers with a space before them, nothing at all for
a company that is not open, and a voucher id of its own in place of the one it was given.
"""

import json
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape, quoteattr

UNKNOWN = b"<RESPONSE>Unknown Request, cannot be processed</RESPONSE>"
FAILED = "<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER><BODY><DATA>{}</DATA></BODY></ENVELOPE>"
COMPANY_GUID = "61c6de69-1748-461c-ad3f-162cb949df9f"


def serve(answer: Any, *, port: int = 0, get: Any = None) -> tuple[ThreadingHTTPServer, str]:
    """A real HTTP server on this computer that answers every POST with ``answer(path, query, headers, body)``:
    a status and a JSON body, or bytes as they are. ``get(path)`` answers a GET the same way."""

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

        def do_GET(self) -> None:
            status, said = get(urlsplit(self.path).path) if get is not None else (404, b"")
            data = said if isinstance(said, bytes) else json.dumps(said).encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/xml" if isinstance(said, bytes) else "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def two(number: Decimal) -> str:
    return f"{number:.2f}"


class FakeTally:
    def __init__(self) -> None:
        self.companies = ["Northstar Distribution"]
        # name -> group, gstin, where the gstin is kept ("party" or "registration"), opening, closing
        self.ledgers: dict[str, dict[str, Any]] = {}
        self.items: list[dict[str, str]] = []
        self.vouchers: list[dict[str, Any]] = []
        self.requests: list[ET.Element] = []
        self.headers: list[dict[str, str]] = []
        # What to answer in place of the usual, once each: bytes, or seconds to stay silent first.
        self.instead: list[bytes | float] = []
        # Educational mode: only the 1st, 2nd and 31st are taken, and a period is answered with everything.
        self.educational = False
        self.forgets_narrations = False
        self.numbered_by_hand: set[str] = set()
        # A Tally that takes a voucher that is to be altered for a new one.
        self.adds_when_altering = False
        self.address = ""
        self._master = 100

    def ledger(self, name: str, group: str, gstin: str = "", *, kept: str = "registration", **balances: str) -> None:
        opening, closing = Decimal(balances.get("opening", "0")), Decimal(balances.get("closing", "0"))
        self.ledgers[name] = {"group": group, "gstin": gstin, "kept": kept, "opening": opening, "closing": closing}

    def imports(self) -> list[ET.Element]:
        return [one for one in self.requests if (one.findtext("HEADER/TALLYREQUEST") or "") == "Import"]

    # The door

    def handle(self, path: str, query: dict[str, str], headers: Any, body: bytes) -> tuple[int, bytes]:
        self.headers.append({name.lower(): value for name, value in headers.items()})
        if self.instead:
            first = self.instead.pop(0)
            if isinstance(first, bytes):
                return 200, first
            time.sleep(first)
        if "utf-16" not in (headers.get("Content-Type") or "").lower() or path != "/":
            return 200, UNKNOWN
        try:
            root = ET.fromstring(body.decode("utf-16-le"))  # noqa: S314 (the test's own request)
        except (ET.ParseError, UnicodeDecodeError):
            return 200, UNKNOWN
        self.requests.append(root)
        asked = (root.findtext("HEADER/TALLYREQUEST") or "").lower()
        if asked == "export" and (root.findtext("HEADER/TYPE") or "").lower() == "collection":
            return 200, self._export(root).encode("utf-16-le")
        if asked == "import" and root.findtext("HEADER/ID") == "Vouchers":
            return 200, self._import(root).encode("utf-16-le")
        return 200, UNKNOWN

    def _open(self, root: ET.Element) -> bool:
        named = root.findtext("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY")
        if named is None:
            return bool(self.companies)
        return named.strip().casefold() in {company.casefold() for company in self.companies}

    # Reading

    def _export(self, root: ET.Element) -> str:
        described = root.find("BODY/DESC/TDL/TDLMESSAGE/COLLECTION")
        if described is None or described.get("NAME") != root.findtext("HEADER/ID"):
            return FAILED.format("Could not find Report!")
        kind = (described.findtext("TYPE") or "").lower()
        rows: list[str] = []
        if kind == "company":
            rows = [
                f'<COMPANY NAME={quoteattr(name)} RESERVEDNAME=""><NAME TYPE="String">{escape(name)}</NAME>'
                f'<COMPANYNUMBER TYPE="Number"> {100028 + at}</COMPANYNUMBER></COMPANY>'
                for at, name in enumerate(self.companies)
            ]
        elif not self._open(root):
            rows = []  # a company that is not open reads as an empty one
        elif kind == "ledger":
            rows = [self._ledger_row(name, ledger) for name, ledger in self.ledgers.items()]
        elif kind == "stockitem":
            rows = [self._item_row(item) for item in self.items]
        elif kind == "voucher":
            rows = self._voucher_rows(root, described)
        return (
            "<ENVELOPE>\r\n <HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER>\r\n <BODY>\r\n"
            "  <DESC><CMPINFO><COMPANY>1</COMPANY></CMPINFO></DESC>\r\n  <DATA>\r\n   <COLLECTION>\r\n"
            + "\r\n".join(rows)
            + "\r\n   </COLLECTION>\r\n  </DATA>\r\n </BODY>\r\n</ENVELOPE>\r\n"
        )

    @staticmethod
    def _ledger_row(name: str, ledger: dict[str, Any]) -> str:
        # Tally writes only what is set, and keeps a GSTIN in one of two places.
        parts = [f'<PARENT TYPE="String">{escape(ledger["group"]) or "&#4; Primary"}</PARENT>']
        if ledger["opening"]:
            parts.append(f'<OPENINGBALANCE TYPE="Amount"> {two(ledger["opening"])} </OPENINGBALANCE>')
        if ledger["closing"]:
            parts.append(f'<CLOSINGBALANCE TYPE="Amount">{two(ledger["closing"])}</CLOSINGBALANCE>')
        if ledger["gstin"] and ledger["kept"] == "party":
            parts.append(f'<PARTYGSTIN TYPE="String">{ledger["gstin"]}</PARTYGSTIN>')
            parts.append("<LEDGSTREGDETAILS.LIST>      </LEDGSTREGDETAILS.LIST>")
        elif ledger["gstin"]:
            parts.append(
                '<LEDGSTREGDETAILS.LIST><APPLICABLEFROM TYPE="Date">20240401</APPLICABLEFROM>'
                '<GSTREGISTRATIONTYPE TYPE="String">Regular</GSTREGISTRATIONTYPE>'
                f'<GSTIN TYPE="String">{ledger["gstin"]}</GSTIN></LEDGSTREGDETAILS.LIST>'
            )
        parts.append(
            f'<LANGUAGENAME.LIST><NAME.LIST TYPE="String"><NAME>{escape(name)}</NAME></NAME.LIST>'
            '<LANGUAGEID TYPE="Number"> 1033</LANGUAGEID></LANGUAGENAME.LIST>'
        )
        return f'<LEDGER NAME={quoteattr(name)} RESERVEDNAME="">' + "".join(parts) + "</LEDGER>"

    @staticmethod
    def _item_row(item: dict[str, str]) -> str:
        parts = [f'<PARENT TYPE="String">{escape(item.get("group", "")) or "&#4; Primary"}</PARENT>']
        parts.append(f'<BASEUNITS TYPE="String">{escape(item.get("unit", "")) or "&#4; Not Applicable"}</BASEUNITS>')
        for tag, kind, key in (
            ("CLOSINGBALANCE", "Quantity", "quantity"),
            ("CLOSINGRATE", "Rate", "rate"),
            ("CLOSINGVALUE", "Amount", "value"),
        ):
            if item.get(key):
                parts.append(f'<{tag} TYPE="{kind}"> {escape(item[key])}</{tag}>')
        return f'<STOCKITEM NAME={quoteattr(item["name"])} RESERVEDNAME="">' + "".join(parts) + "</STOCKITEM>"

    def _voucher_rows(self, root: ET.Element, described: ET.Element) -> list[str]:
        variables = root.find("BODY/DESC/STATICVARIABLES")
        assert variables is not None
        first, last = variables.findtext("SVFROMDATE"), variables.findtext("SVTODATE")
        if not first or not last or described.findtext("FILTERS") is None:
            return []  # without the period's dates and a filter Tally answers for the day on its screen
        rows = []
        for voucher in self.vouchers:
            if not self.educational and not first <= voucher["date"] <= last:
                continue
            guid = f"{COMPANY_GUID}-{voucher['master']:08x}"
            lines = "".join(
                f'<ALLLEDGERENTRIES.LIST><LEDGERNAME TYPE="String">{escape(ledger)}</LEDGERNAME>'
                f'<ISDEEMEDPOSITIVE TYPE="Logical">{"Yes" if amount < 0 else "No"}</ISDEEMEDPOSITIVE>'
                f'<AMOUNT TYPE="Amount">{two(amount)}</AMOUNT></ALLLEDGERENTRIES.LIST>'
                for ledger, amount in voucher["lines"]
            )
            narration = "" if self.forgets_narrations else escape(voucher["narration"])
            # The id Tally shows is its own, not the one the voucher came with.
            rows.append(
                f'<VOUCHER REMOTEID="{guid}" VCHKEY="{COMPANY_GUID}-0000b49a:00000008" '
                f'VCHTYPE={quoteattr(voucher["type"])} OBJVIEW="Accounting Voucher View">'
                f'<DATE TYPE="Date">{voucher["date"]}</DATE><GUID>{guid}</GUID>'
                f'<NARRATION TYPE="String">{narration}</NARRATION>'
                f"<VOUCHERTYPENAME>{escape(voucher['type'])}</VOUCHERTYPENAME>"
                f'<PARTYLEDGERNAME TYPE="String">{escape(voucher["party"])}</PARTYLEDGERNAME>'
                f"<VOUCHERNUMBER>{escape(voucher['number'])}</VOUCHERNUMBER>"
                f'<REFERENCE TYPE="String">{escape(voucher["reference"])}</REFERENCE>'
                f'<ISCANCELLED TYPE="Logical">{"Yes" if voucher.get("cancelled") else "No"}</ISCANCELLED>'
                f'<ISOPTIONAL TYPE="Logical">No</ISOPTIONAL><MASTERID TYPE="Number"> {voucher["master"]}</MASTERID>'
                f"{lines}</VOUCHER>"
            )
        return rows

    # Posting

    @staticmethod
    def _refused(why: str, *, errors: int = 0, exceptions: int = 1) -> str:
        return (
            "<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER><BODY><DATA>"
            f"<LINEERROR>{escape(why, {chr(39): '&apos;'})}         </LINEERROR><CREATED>0</CREATED>"
            "<ALTERED>0</ALTERED><DELETED>0</DELETED><LASTVCHID>0</LASTVCHID><LASTMID>0</LASTMID>"
            f"<COMBINED>0</COMBINED><IGNORED>0</IGNORED><ERRORS>{errors}</ERRORS><CANCELLED>0</CANCELLED>"
            f"<EXCEPTIONS>{exceptions}</EXCEPTIONS><DESC></DESC></DATA></BODY></ENVELOPE>"
        )

    def _import(self, root: ET.Element) -> str:
        if root.find("BODY/DESC") is None:
            return FAILED.format("DESC not found ")
        if not self._open(root):
            named = root.findtext("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY")
            why = f"Could not set &apos;SVCurrentCompany&apos; to &apos;{escape(named or '')}&apos;"
            return f"<RESPONSE><LINEERROR>{why}</LINEERROR></RESPONSE>"
        created = altered = cancelled = 0
        for sent in root.iterfind("BODY/DATA/TALLYMESSAGE/VOUCHER"):
            # A voucher that is there is named by its day, its type and one of its own values.
            known: dict[str, Any] | None = None
            if (sent.get("ACTION") or "Create").casefold() in ("alter", "cancel"):
                known = next((one for one in self.vouchers if self._is_meant(one, sent)), None)
                if known is None:
                    return self._refused("", errors=1, exceptions=0)
                last = known["master"]
            if known is not None and (sent.get("ACTION") or "").casefold() == "cancel":
                known["cancelled"] = True
                known["narration"] = sent.findtext("NARRATION") or known["narration"]
                cancelled += 1
                continue
            kind = sent.findtext("VOUCHERTYPENAME") or ""
            date = sent.findtext("DATE") or ""
            number = (sent.findtext("VOUCHERNUMBER") or "").strip()
            if self.educational and date[6:] not in ("01", "02", "31"):
                return self._refused(f"Voucher date is missing for: '{kind}' voucher {number}.")
            if kind in self.numbered_by_hand and not number:
                return self._refused("Voucher Number cannot be left BLANK!")
            # In this view Tally keeps the lines of ALLLEDGERENTRIES.LIST and drops any other list.
            lines = [
                (entry.findtext("LEDGERNAME") or "", Decimal(entry.findtext("AMOUNT") or "0"), entry)
                for entry in sent.iterfind("ALLLEDGERENTRIES.LIST")
            ]
            for ledger, amount, entry in lines:
                if ledger not in self.ledgers:
                    return self._refused(f"Ledger '{ledger}' does not exist!")
                if (entry.findtext("ISDEEMEDPOSITIVE") == "Yes") != (amount < 0):
                    return self._refused("Voucher totals do not match!", errors=1, exceptions=0)
            total = sum((amount for _, amount, _ in lines), Decimal(0))
            if total:
                debits = -sum((amount for _, amount, _ in lines if amount < 0), Decimal(0))
                credited = sum((amount for _, amount, _ in lines if amount > 0), Decimal(0))
                return self._refused(
                    f"Voucher totals do not match! Dr: {debits:,.2f} Dr Cr: {credited:,.2f} Cr Diff: {abs(total):,.2f}",
                    errors=1,
                    exceptions=0,
                )
            bills = [
                (ledger, bill.findtext("NAME"), bill.findtext("BILLTYPE"), bill.findtext("AMOUNT"))
                for ledger, _, entry in lines
                for bill in entry.iterfind("BILLALLOCATIONS.LIST")
            ]
            kept = {
                "remote": sent.get("REMOTEID") or "",
                "type": kind,
                "date": date,
                "party": sent.findtext("PARTYLEDGERNAME") or "",
                "narration": sent.findtext("NARRATION") or "",
                "reference": sent.findtext("REFERENCE") or "",
                "reference_date": sent.findtext("REFERENCEDATE") or "",
                "view": sent.get("OBJVIEW"),
                "lines": [(ledger, amount) for ledger, amount, _ in lines],
                "bills": bills,
            }
            before = next((one for one in self.vouchers if kept["remote"] and one["remote"] == kept["remote"]), None)
            if known is not None and not self.adds_when_altering:
                before = known
                kept |= {"remote": known["remote"], "number": number or known["number"]}
            if before is not None:
                # A voucher with an id Tally knows is written over the one it has.
                before.update(kept)
                altered += 1
                last = before["master"]
                continue
            self._master += 1
            last = self._master
            same = sum(1 for one in self.vouchers if one["type"] == kind)
            self.vouchers.append(kept | {"master": last, "number": number or str(same + 1)})
            created += 1
        return (
            "<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DATA><IMPORTRESULT>"
            f"<CREATED>{created}</CREATED><ALTERED>{altered}</ALTERED><DELETED>0</DELETED>"
            f"<LASTVCHID>{last if created or altered else 0}</LASTVCHID><LASTMID>0</LASTMID><COMBINED>0</COMBINED>"
            f"<IGNORED>0</IGNORED><ERRORS>0</ERRORS><CANCELLED>{cancelled}</CANCELLED><EXCEPTIONS>0</EXCEPTIONS>"
            "</IMPORTRESULT></DATA></BODY></ENVELOPE>"
        )

    @staticmethod
    def _is_meant(voucher: dict[str, Any], sent: ET.Element) -> bool:
        """``<VOUCHER DATE="02-Apr-2008" TAGNAME="Voucher Number" TAGVALUE="3" VCHTYPE="Sales" ACTION="Cancel">``:
        Tally's own sample. A voucher can be named by its master id the same way."""
        tag = {"master id": str(voucher["master"]), "voucher number": voucher["number"]}
        day = datetime.strptime(voucher["date"], "%Y%m%d")
        return (
            tag.get((sent.get("TAGNAME") or "").casefold()) == sent.get("TAGVALUE")
            and sent.get("VCHTYPE") == voucher["type"]
            and sent.get("DATE") == f"{day:%d-%b-%Y}"
        )


def main(port: int) -> None:
    """The pretend Tally as a program, for the end-to-end tests: a distributor's books on a port of this
    computer. ``GET /e2e/vouchers`` says what was posted, which a test asks in place of looking at Tally."""
    tally = FakeTally()
    tally.ledger("Sharma Traders", "Sundry Creditors", "27AAACS1234A1Z5")
    tally.ledger("Purchase Account", "Purchase Accounts")
    tally.ledger("Input IGST", "Duties & Taxes")
    tally.ledger("HDFC Bank", "Bank Accounts", opening="-250000.00")

    def get(path: str) -> tuple[int, Any]:
        if path == "/e2e/vouchers":
            kept = ("type", "date", "number", "party", "reference", "narration")
            return 200, [
                {key: one[key] for key in kept}
                | {"cancelled": bool(one.get("cancelled"))}
                | {"lines": [[ledger, two(amount)] for ledger, amount in one["lines"]]}
                for one in tally.vouchers
            ]
        return 200, b"<RESPONSE>TallyPrime Server is Running</RESPONSE>"

    server, address = serve(lambda *request: tally.handle(*request), port=port, get=get)
    print(f"The pretend Tally answers at {address}", flush=True)
    try:
        threading.Event().wait()
    finally:
        server.shutdown()


if __name__ == "__main__":
    import sys

    main(int(sys.argv[1]) if len(sys.argv) > 1 else 9000)
