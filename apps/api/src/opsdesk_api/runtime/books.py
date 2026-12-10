"""An agent's tools for the company's books in Tally.

Three tools read (ledgers, stock items, the vouchers of a period) and one posts a voucher. Posting changes
the company's books (``changes_things``): the toolbox runs it only for an agent that works on its own, or
at a step a person has approved, and it is offered in tasks only.

Tally runs on the company's office computer, which does the work (``modules.devices``; the connector's
``tally.py`` knows Tally's own language). A voucher is posted once: this step's earlier posting is
remembered here (``outside_writes``), the command carries a key the computer answers from its record, and
the connector marks the voucher in Tally.
"""

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import Field

from opsdesk_api.core.money import rupees as money
from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.devices.service import Office

from .grids import added_before, digest_of, note
from .mail import short
from .office import through_office
from .tools import Args, Reach, Tool

# Posting asks Tally five things in a row, and Tally takes its time with a full Day Book.
POST_SECONDS = 150.0
WORDS = "Words of the name to look for. Empty: everything, in the order of the alphabet."
DAY = "written as 2026-04-30"


class FindLedgers(Args):
    words: str = Field(description=f"{WORDS} A GSTIN finds the ledger that has it.")
    group: str = Field(description="Only ledgers of this group, such as Sundry Creditors. Empty: every group.")


class FindStockItems(Args):
    words: str = Field(description=WORDS)


class FindVouchers(Args):
    from_date: str = Field(description=f"The first day of the period, {DAY}. Empty: thirty days before the last.")
    to_date: str = Field(description=f"The last day of the period, {DAY}. Empty: today. At most a year.")
    type: str = Field(description="Only vouchers of this type, such as Purchase or Payment. Empty: every type.")
    party: str = Field(description="Only vouchers with this ledger in them: words of its name. Empty: all.")
    words: str = Field(description="Words to look for in the narration, the reference and the number. Empty: all.")


class VoucherLine(Args):
    ledger: str = Field(description="The ledger's name, exactly as find_ledgers gives it.")
    debit: str = Field(description="The amount when the ledger is debited, like 12400.50. Empty when credited.")
    credit: str = Field(description="The amount when the ledger is credited, like 12400.50. Empty when debited.")


class PostVoucher(Args):
    type: Literal["Purchase", "Sales", "Payment", "Receipt", "Journal"] = Field(description="The voucher's type.")
    date: str = Field(description=f"The voucher's date, {DAY}.")
    party: str = Field(
        description="The supplier's, customer's or other party's ledger, exactly as find_ledgers gives it. Empty "
        "for a journal without one."
    )
    reference: str = Field(description="The supplier's invoice number, or your own invoice's number. Empty: none.")
    reference_date: str = Field(description=f"The date on that invoice, {DAY}. Empty: the voucher's date.")
    bill: str = Field(
        description="For a payment or a receipt: the number of the bill it settles. Empty: on account. A purchase "
        "or a sale opens its bill under its reference by itself."
    )
    number: str = Field(
        description="The voucher's number, only where the company numbers this type by hand. Empty: Tally numbers it."
    )
    narration: str = Field(description="One line that says what the voucher is for.")
    lines: list[VoucherLine] = Field(
        description="Every ledger the voucher touches, with its debit or its credit. Tax is a line of its own for "
        "each tax ledger. Debits and credits add up to the same amount."
    )


def rupees(amount: object) -> str:
    return f"₹{amount}" if amount else ""


def paise(text: str) -> int:
    """An amount as the model wrote it ("11,800.00"), in paise. 0 when it is not an amount."""
    try:
        amount = Decimal(text.replace(",", "").replace("₹", "").strip() or "0")
    except InvalidOperation:
        return 0
    return int((amount * 100).to_integral_value(ROUND_HALF_UP)) if amount.is_finite() and amount > 0 else 0


def voucher_risk(args: PostVoucher) -> Risk:
    """What posting this voucher is, for the approval rules. The amount is the larger of what its lines
    debit and what they credit: a voucher whose two sides differ is refused by Tally, and until then the
    larger side is the careful reading."""
    amount = max(sum(paise(line.debit) for line in args.lines), sum(paise(line.credit) for line in args.lines))
    party = " ".join(args.party.split())
    kind = ActionKind.PAYMENT if args.type == "Payment" else ActionKind.POSTING
    summary = f"Post a {args.type} voucher of {money(amount)}" + (f" for {party}" if party else "") + " in Tally"
    return Risk(kind, summary, amount or None, (party,) if party else ())


def table(rows: Sequence[Sequence[object]]) -> list[str]:
    return [" | ".join(short(str(cell), 200) if cell else "-" for cell in row) for row in rows]


def more(found: dict[str, Any], what: str) -> list[str]:
    left = int(found.get("more") or 0)
    return [f"[{left} more {what} are not listed. Ask with more words to narrow it down.]"] if left > 0 else []


def rows_of(found: dict[str, Any], key: str) -> list[dict[str, Any]]:
    return [row for row in found.get(key) or [] if isinstance(row, dict)]


def book_tools(office: Office, *, account: str | None, agent: str, in_task: bool) -> Sequence[Tool]:
    """The Tally tools of one agent. ``in_task``: a voucher is posted in a task only."""
    where = f"the company's books in Tally ({account})" if account else "the company's books in Tally"

    async def find_ledgers(reach: Reach, args: FindLedgers) -> str:
        found = await office.ask(reach.company_id, "tally", "find_ledgers", {"words": args.words, "group": args.group})
        ledgers = rows_of(found, "ledgers")
        if not ledgers:
            return f"No ledger in Tally ({found.get('company')}) matches. Try fewer words."
        listed = table([(one.get("name"), one.get("group"), one.get("gstin"), one.get("closing")) for one in ledgers])
        head = f"Ledgers in Tally ({found.get('company')}), each as “name | group | GSTIN | balance”:"
        return "\n".join([head, *listed, *more(found, "ledgers")])

    async def find_stock_items(reach: Reach, args: FindStockItems) -> str:
        found = await office.ask(reach.company_id, "tally", "find_stock_items", {"words": args.words})
        items = rows_of(found, "items")
        if not items:
            return f"No stock item in Tally ({found.get('company')}) matches. Try fewer words."
        listed = table(
            [
                (one.get("name"), one.get("group"), one.get("quantity"), one.get("rate"), rupees(one.get("value")))
                for one in items
            ]
        )
        head = f"Stock items in Tally ({found.get('company')}), each as “name | group | in stock | rate | value”:"
        return "\n".join([head, *listed, *more(found, "stock items")])

    async def find_vouchers(reach: Reach, args: FindVouchers) -> str:
        asked = {
            "from": args.from_date,
            "to": args.to_date,
            "type": args.type,
            "party": args.party,
            "words": args.words,
        }
        found = await office.ask(reach.company_id, "tally", "find_vouchers", asked)
        vouchers = rows_of(found, "vouchers")
        period = f"{found.get('from')} to {found.get('to')}"
        if not vouchers:
            return f"No voucher in Tally ({found.get('company')}) from {period} matches."
        out = [
            f"Vouchers in Tally ({found.get('company')}) from {period}, newest first, each as “date | type and "
            "number | party | amount | reference | narration”, with its lines under it:"
        ]
        for one in vouchers:
            kind = f"{one.get('type')} {one.get('number')}".strip() + (" (cancelled)" if one.get("cancelled") else "")
            out += table(
                [
                    (
                        one.get("date"),
                        kind,
                        one.get("party"),
                        rupees(one.get("amount")),
                        one.get("reference"),
                        one.get("narration"),
                    )
                ]
            )
            lines = [line for line in one.get("lines") or [] if isinstance(line, dict)]
            out.append(
                "    " + "; ".join(f"{short(str(line.get('ledger')), 120)} {line.get('amount')}" for line in lines)
            )
        return "\n".join([*out, *more(found, "vouchers")])

    async def post_voucher(reach: Reach, args: PostVoucher) -> str:
        assert reach.task_id is not None  # offered in tasks only
        voucher = args.model_dump()
        # The same voucher from the same step of the same task is posted once, however often the step runs.
        digest = digest_of("tally.post", voucher)
        before = await added_before(reach, digest)
        if before is not None:
            return f"Already posted: {before}. This step posted it when it ran before; nothing was posted again."
        posted = await office.ask(
            reach.company_id,
            "tally",
            "post_voucher",
            voucher,
            key=f"{reach.task_id}:{reach.step or ''}:{digest[:32]}",
            seconds=POST_SECONDS,
        )
        number = f" {posted.get('number')}" if posted.get("number") else ""
        summary = short(
            f"{posted.get('type')} voucher{number} of {posted.get('date')} for {rupees(posted.get('amount'))} in "
            f"Tally ({posted.get('company')})",
            300,
        )
        await note(reach, f"{agent} posted {summary}", added=(digest, summary))
        warning = f" {short(str(posted.get('warning')), 300)}" if posted.get("warning") else ""
        return f"Posted: {summary}.{warning}"

    tools = [
        Tool(
            "find_ledgers",
            f"Find ledgers in {where} by words of their name or by GSTIN: name, group, GSTIN and balance (Dr or Cr).",
            FindLedgers,
            through_office(find_ledgers),
        ),
        Tool(
            "find_stock_items",
            f"Find stock items in {where} by words of their name: group, quantity in stock, rate and value.",
            FindStockItems,
            through_office(find_stock_items),
        ),
        Tool(
            "find_vouchers",
            f"List the vouchers of a period in {where}, with their ledger lines. Use it to see whether something "
            "is posted already.",
            FindVouchers,
            through_office(find_vouchers),
        ),
    ]
    if in_task:
        tools.append(
            Tool(
                "post_voucher",
                f"Post one voucher in {where}: a purchase, a sale, a payment, a receipt or a journal, as ledger "
                "lines whose debits and credits are equal. Look up every ledger's exact name with find_ledgers "
                "first. This changes the company's books; a posted voucher is not changed or deleted from here.",
                PostVoucher,
                through_office(post_voucher),
                changes_things=True,
                risk=voucher_risk,
                did=lambda said: said.startswith(("Posted:", "Already posted:")),
            )
        )
    return tools
