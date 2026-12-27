"""An agent's tools for the company's books in Tally.

Three tools read (ledgers, stock items, the vouchers of a period) and one posts a voucher, or corrects one
the task posted before. That changes the company's books (``changes_things``): the toolbox runs it only for
an agent that works on its own, or at a step a person has approved, and it is offered in tasks only.

Tally runs on the company's office computer, which does the work (``modules.devices``; the connector's
``tally.py`` knows Tally's own language). A voucher is posted once: what the task posted is remembered here
(``outside.py``), the command carries a key the computer answers from its record, and the connector marks
the voucher in Tally. A voucher that was wrong is corrected in Tally, under its number, and one that should
not be there is cancelled, which keeps its number: neither ever leaves a second voucher behind.
"""

from collections.abc import Awaitable, Callable, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import Field

from opsdesk_api.core.money import rupees as money
from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.devices.service import Office, OfficeError, UnansweredError
from opsdesk_api.modules.integrations.enums import WriteKind
from opsdesk_api.modules.tasks.enums import EventTone

from .grids import did_it
from .mail import short
from .office import maybe_done, through_office
from .outside import (
    REPLACES,
    Place,
    Put,
    Undo,
    begin,
    digest_of,
    gone,
    placing,
    settle,
    times_used,
    undone,
)
from .tools import Args, Plan, Reach, Tool, planned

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
    replaces: str = Field("", description=REPLACES)


def _say(text: str) -> Callable[[], Awaitable[str]]:
    async def say() -> str:
        return text

    return say


def rupees(amount: object) -> str:
    return f"₹{amount}" if amount else ""


def paise(text: str) -> int:
    """An amount as the model wrote it ("11,800.00"), in paise. 0 when it is not an amount."""
    try:
        amount = Decimal(text.replace(",", "").replace("₹", "").strip() or "0")
    except InvalidOperation:
        return 0
    return int((amount * 100).to_integral_value(ROUND_HALF_UP)) if amount.is_finite() and amount > 0 else 0


def amount_of(args: PostVoucher) -> int:
    """The larger of what the voucher's lines debit and what they credit: one whose two sides differ is
    refused by Tally, and until then the larger side is the careful reading."""
    return max(sum(paise(line.debit) for line in args.lines), sum(paise(line.credit) for line in args.lines))


def voucher_risk(args: PostVoucher, *, further: bool = False) -> Risk:
    """What posting this voucher is, for the approval rules. ``further``: beside one like it."""
    amount, party = amount_of(args), " ".join(args.party.split())
    kind = ActionKind.PAYMENT if args.type == "Payment" else ActionKind.POSTING
    summary = (
        f"Post {'another' if further else 'a'} {args.type} voucher of {money(amount)}"
        + (f" for {party}" if party else "")
        + " in Tally"
    )
    return Risk(kind, summary, amount or None, (party,) if party else (), exact=further)


def correction_risk(args: PostVoucher, put: Put) -> Risk:
    """What correcting a voucher is. It is weighed as the larger of the two amounts, and for both parties:
    taking a large voucher out of the books by making it small is no small change."""
    amount, party = amount_of(args), " ".join(args.party.split())
    was = int(put.place.get("amount_minor") or 0)
    parties = dict.fromkeys([*(str(one) for one in put.place.get("parties") or ()), *([party] if party else [])])
    summary = f"Correct in Tally: {put.summary}. It becomes {money(amount)}" + (f" for {party}" if party else "")
    kind = ActionKind.PAYMENT if args.type == "Payment" else ActionKind.POSTING
    return Risk(kind, summary, max(amount, was) or None, tuple(parties))


def voucher_lines(voucher: Place) -> list[str]:
    """A voucher in a few lines: what a person and the agent know it by."""
    head = [str(voucher.get("date") or "")]
    head += [f"{word} {voucher[name]}" for name, word in (("party", "for"), ("reference", "ref.")) if voucher.get(name)]
    lines = [
        f"{one.get('ledger')} {one.get('debit') or one.get('credit')} {'Dr' if one.get('debit') else 'Cr'}"
        for one in voucher.get("lines") or []
    ]
    told = [", ".join(head), "; ".join(short(line, 120) for line in lines[:12]), short(str(voucher["narration"]), 200)]
    return [line for line in told if line]


def undo_voucher(office: Office, agent: str) -> Undo:
    """A voucher is taken back by cancelling it: Tally keeps its number, and its amounts leave the books."""

    async def cancel(reach: Reach, put: Put, reason: str) -> str:
        done = await office.ask(
            reach.company_id,
            "tally",
            "cancel_voucher",
            {"first": put.place["first"], "was": put.place["was"], "reason": reason},
            key=f"{put.place['first']}:cancel",
            seconds=POST_SECONDS,
        )
        if done.get("wrong"):
            return f"Not known: {short(str(done['wrong']), 300)} Say in your answer that a person has to look at it."
        await gone(reach, put, f"{agent} cancelled {put.summary}")
        return f"Taken back: {put.summary} is cancelled ({put.name}). Its number stays in Tally."

    async def undo(reach: Reach, put: Put, reason: str) -> str:
        async def cancelled(reach: Reach, reason: str) -> str:
            return await cancel(reach, put, reason)

        return await through_office(cancelled)(reach, reason)

    return undo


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

    def holding(voucher: dict[str, Any], args: PostVoucher, first: str, fixes: int = 0) -> dict[str, Any]:
        """What is kept about a voucher: enough to find it in Tally by its first key, and to know it again."""
        kind = ActionKind.PAYMENT if args.type == "Payment" else ActionKind.POSTING
        return {
            "app": "Tally",
            "action": kind.value,
            "first": first,
            "was": voucher,
            "fixes": fixes,
            "amount_minor": amount_of(args),
            "parties": [args.party] if args.party else [],
            "lines": voucher_lines(voucher),
        }

    def in_words(posted: dict[str, Any]) -> str:
        number = f" {posted.get('number')}" if posted.get("number") else ""
        return short(
            f"{posted.get('type')} voucher{number} of {posted.get('date')} for {rupees(posted.get('amount'))} in "
            f"Tally ({posted.get('company')})",
            300,
        )

    async def post_voucher(reach: Reach, args: PostVoucher) -> Plan | str:
        assert reach.task_id is not None  # offered in tasks only
        voucher = args.model_dump(exclude={"replaces"})
        # The same voucher from the same step of the same task is posted once, however often the step runs.
        digest = digest_of("tally.post", voucher)

        async def look(put: Put) -> Place | None:
            asked = {"first": put.place["first"], "date": put.place["was"]["date"]}
            found = await office.ask(reach.company_id, "tally", "find_posted", asked)
            return put.place if found.get("found") else None

        def alike(put: Put) -> bool:
            was = put.place.get("was") or {}
            same_party = str(was.get("party") or "").casefold() == args.party.casefold()
            return bool(
                same_party and was.get("type") == args.type and put.place.get("amount_minor") == amount_of(args)
            )

        found = await placing(reach, WriteKind.VOUCHER, digest, args.replaces, look=look, alike=alike, repeats=True)
        if isinstance(found, str):
            return found
        put = found.put
        if found.how == "there" and put is not None:
            told = f"Already posted: {put.summary}. This task posted it before; nothing was posted again.{found.still}"
            return Plan(_say(told), None)
        if found.how == "correct" and put is not None:
            if put.place["was"].get("type") != args.type:
                return (
                    f"Not done. {put.name} is a {put.place['was'].get('type')} voucher, and Tally does not make it a "
                    f"{args.type} voucher. Take it back with take_back, and post this one after that."
                )
            return Plan(
                lambda: correct(reach, args, voucher, digest, put),
                correction_risk(args, put),
                also=(
                    f"In Tally now: {' / '.join(put.place.get('lines') or [])}",
                    f"It becomes: {' / '.join(voucher_lines(voucher))}",
                ),
            )
        further = found.how == "further"
        tried = put if found.how == "again" else None
        return Plan(
            lambda: post(reach, args, voucher, digest, tried),
            voucher_risk(args, further=further),
            because=found.because,
        )

    async def post(reach: Reach, args: PostVoucher, voucher: dict[str, Any], digest: str, tried: Put | None) -> str:
        base = f"{reach.task_id}:{reach.step or ''}:{digest[:32]}"
        if tried is None:
            # The office computer does the work of one key once: posted anew after it was corrected or taken
            # back, the same voucher is new work.
            used = await times_used(reach, base)
            first = f"{base}:{used}" if used else base
            what = f"{args.type} voucher of {args.date} for {money(amount_of(args))} in Tally"
            tried = await begin(reach, WriteKind.VOUCHER, digest, what, holding(voucher, args, first))
        try:
            posted = await office.ask(
                reach.company_id, "tally", "post_voucher", voucher, key=tried.place["first"], seconds=POST_SECONDS
            )
        except UnansweredError:
            raise
        except OfficeError as error:
            if not maybe_done(error):
                await undone(reach, tried)
            raise
        summary = in_words(posted)
        await settle(reach, tried, summary=summary, place=tried.place, line=f"{agent} posted {summary}")
        warning = f" {short(str(posted.get('warning')), 300)}" if posted.get("warning") else ""
        return f"Posted: {summary}. Its name is {tried.name}.{warning}"

    async def correct(reach: Reach, args: PostVoucher, voucher: dict[str, Any], digest: str, put: Put) -> str:
        first, fixes = str(put.place["first"]), int(put.place.get("fixes") or 0) + 1
        done = await office.ask(
            reach.company_id,
            "tally",
            "correct_voucher",
            {"first": first, "was": put.place["was"], "now": voucher},
            key=f"{first}:{fixes}:{digest[:16]}",
            seconds=POST_SECONDS,
        )
        summary, wrong = in_words(done), short(str(done.get("wrong") or ""), 400)
        await settle(
            reach,
            put,
            key=digest,
            summary=summary,
            place=holding(voucher, args, first, fixes),
            line=f"{agent} corrected {put.summary}: it is a {summary} now" + (f". {wrong}" if wrong else ""),
            tone=EventTone.WARNING if wrong else EventTone.INFO,
        )
        if wrong:
            return (
                f"Not known whether {put.name} is right now: {wrong} Post nothing more for it. End the step with done "
                "set to false, and say what a person has to look at in Tally."
            )
        return f"Corrected: {put.name} is {summary} now."

    tools = [
        Tool(
            "find_ledgers",
            f"Find ledgers in {where} by words of their name or by GSTIN: name, group, GSTIN and balance (Dr or Cr).",
            FindLedgers,
            through_office(find_ledgers),
            doing=lambda _: "Looking up ledgers in Tally",
        ),
        Tool(
            "find_stock_items",
            f"Find stock items in {where} by words of their name: group, quantity in stock, rate and value.",
            FindStockItems,
            through_office(find_stock_items),
            doing=lambda _: "Looking up stock in Tally",
        ),
        Tool(
            "find_vouchers",
            f"List the vouchers of a period in {where}, with their ledger lines. Use it to see whether something "
            "is posted already.",
            FindVouchers,
            through_office(find_vouchers),
            doing=lambda _: "Looking through the vouchers in Tally",
        ),
    ]
    if in_task:
        tools.append(
            Tool(
                "post_voucher",
                f"Post one voucher in {where}: a purchase, a sale, a payment, a receipt or a journal, as ledger "
                "lines whose debits and credits are equal. Look up every ledger's exact name with find_ledgers "
                "first. A voucher this task posted before is corrected the same way, whole and under its number, "
                "when replaces names it. This changes the company's books.",
                PostVoucher,
                plan=planned(through_office, post_voucher),
                changes_things=True,
                did=did_it,
                doing=lambda args: f"Posting a {args.type} voucher in Tally",
            )
        )
    return tools
