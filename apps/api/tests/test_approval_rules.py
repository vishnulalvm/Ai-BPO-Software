"""The approval rules as a pure function: the same rules and the same action give the same answer, and
every yes says why in a sentence a person can check."""

import pytest

from opsdesk_api.modules.agents.enums import ApprovalPolicy
from opsdesk_api.modules.approvals.enums import ActionKind, Approver, PartyMatch
from opsdesk_api.modules.approvals.rules import (
    Covered,
    Risk,
    Rule,
    above,
    approver_named,
    covers,
    evaluate,
    on_list,
    party_key,
    why,
)

LAKH = 1_00_000_00  # one lakh rupees, in paise

AMOUNT = Rule(
    "amount", "Entries and payments above an amount", actions=frozenset({"posting", "payment"}), threshold_minor=LAKH
)
NEW = Rule("new-vendor", "First time with a vendor or customer", parties=PartyMatch.NEW)
EMAIL = Rule("external-email", "Emails that are sent", actions=frozenset({"email"}))
SHEET = Rule("sheet", "Changes to a spreadsheet", enabled=False, actions=frozenset({"sheet"}))
RULES = (AMOUNT, NEW, EMAIL, SHEET)


def voucher(rupees: int, party: str = "Sharma Traders", kind: ActionKind = ActionKind.POSTING) -> Risk:
    return Risk(kind, f"Post a voucher for {party}", rupees * 100, (party,))


def mail(*to: str, files: tuple[str, ...] = ()) -> Risk:
    return Risk(ActionKind.EMAIL, f"Send “Reply” to {', '.join(to)}", parties=to, files=files)


QUOTE = mail("a@customer.example", files=("quote.pdf",))
PRICES = mail("a@customer.example", files=("quote.pdf", "prices.xlsx"))
ROWS = Risk(ActionKind.SHEET, "Add 2 rows to the tab “Orders” in Google Sheets")
FURTHER = Risk(ActionKind.POSTING, "Post another voucher for Sharma Traders", 50_000, ("Sharma Traders",), exact=True)


@pytest.mark.parametrize(
    ("rule", "risk", "new", "said"),
    [
        # An amount: only above it, and only for the kinds the rule names.
        (
            AMOUNT,
            voucher(1_50_000),
            (),
            "Rule “Entries and payments above an amount”: the amount, ₹1,50,000, is above ₹1,00,000.",
        ),
        (AMOUNT, voucher(1_00_000), (), None),
        (AMOUNT, voucher(99_999), (), None),
        (
            AMOUNT,
            voucher(2_00_000, kind=ActionKind.PAYMENT),
            (),
            "Rule “Entries and payments above an amount”: the amount, ₹2,00,000, is above ₹1,00,000.",
        ),
        (AMOUNT, mail("a@customer.example"), (), None),
        # An action whose amount is not known does not match a rule that asks for one.
        (AMOUNT, Risk(ActionKind.POSTING, "Post a voucher"), (), None),
        # A new party: by Opsdesk's own record, whatever the capitals.
        (
            NEW,
            voucher(500, "Sharma  Traders"),
            ("sharma traders",),
            "Rule “First time with a vendor or customer”: Opsdesk has done nothing with “Sharma Traders” before.",
        ),
        (NEW, voucher(500), (), None),
        (NEW, ROWS, (), None),
        # No condition at all: every action of the kind.
        (EMAIL, mail("a@customer.example"), (), "Rule “Emails that are sent”: it applies to every email that is sent."),
        (EMAIL, voucher(500), (), None),
        # A rule that is switched off says nothing.
        (SHEET, ROWS, (), None),
        (
            Rule("sheet", "Changes to a spreadsheet", actions=frozenset({"sheet"})),
            ROWS,
            (),
            "Rule “Changes to a spreadsheet”: it applies to every change to a spreadsheet.",
        ),
        # Lists of names.
        (
            Rule("watch", "Vendors we watch", parties=PartyMatch.LISTED, party_names=frozenset({"sharma traders"})),
            voucher(500),
            (),
            "Rule “Vendors we watch”: “Sharma Traders” is on the rule's list.",
        ),
        (
            Rule("watch", "Vendors we watch", parties=PartyMatch.LISTED, party_names=frozenset({"gupta steel"})),
            voucher(500),
            (),
            None,
        ),
        (
            Rule(
                "known",
                "Outside our customers",
                parties=PartyMatch.UNLISTED,
                party_names=frozenset({"customer.example"}),
            ),
            mail("a@customer.example", "b@elsewhere.example"),
            (),
            "Rule “Outside our customers”: “b@elsewhere.example” is not on the rule's list.",
        ),
        (
            Rule(
                "known",
                "Outside our customers",
                parties=PartyMatch.UNLISTED,
                party_names=frozenset({"customer.example"}),
            ),
            mail("a@customer.example"),
            (),
            None,
        ),
        # Two conditions: both must hold, and both are named.
        (
            Rule("big-new", "Large first entries", threshold_minor=LAKH // 2, parties=PartyMatch.NEW),
            voucher(75_000),
            ("sharma traders",),
            "Rule “Large first entries”: the amount, ₹75,000, is above ₹50,000 and Opsdesk has done nothing "
            "with “Sharma Traders” before.",
        ),
        (
            Rule("big-new", "Large first entries", threshold_minor=LAKH // 2, parties=PartyMatch.NEW),
            voucher(75_000),
            (),
            None,
        ),
    ],
)
def test_why_a_rule_stops_an_action(rule: Rule, risk: Risk, new: tuple[str, ...], said: str | None) -> None:
    assert why(rule, risk, new=new) == said


@pytest.mark.parametrize(
    ("policy", "risk", "new", "required", "reasons"),
    [
        # An agent that works on its own is not stopped by the rules.
        (ApprovalPolicy.AUTONOMOUS, voucher(9_00_000), ("sharma traders",), False, 0),
        # One that always asks is stopped for everything, with the rules that match named as well.
        (ApprovalPolicy.ALWAYS, voucher(500), (), True, 1),
        (ApprovalPolicy.ALWAYS, voucher(9_00_000), ("sharma traders",), True, 3),
        (ApprovalPolicy.ALWAYS, ROWS, (), True, 1),
        # One that asks when a rule matches.
        (ApprovalPolicy.SELECTED, voucher(500), (), False, 0),
        (ApprovalPolicy.SELECTED, voucher(9_00_000), (), True, 1),
        (ApprovalPolicy.SELECTED, voucher(9_00_000), ("sharma traders",), True, 2),
        (ApprovalPolicy.SELECTED, mail("a@customer.example"), (), True, 1),
        (ApprovalPolicy.SELECTED, ROWS, (), False, 0),
    ],
)
def test_who_is_stopped(policy: ApprovalPolicy, risk: Risk, new: tuple[str, ...], required: bool, reasons: int) -> None:
    verdict = evaluate(policy, RULES, risk, agent="Accounts Agent", new=new)
    assert verdict.required is required
    assert len(verdict.reasons) == reasons
    # The same question has the same answer.
    assert evaluate(policy, RULES, risk, agent="Accounts Agent", new=new) == verdict


def test_an_agent_that_always_asks_says_so_first() -> None:
    verdict = evaluate(ApprovalPolicy.ALWAYS, RULES, voucher(9_00_000), agent="Accounts Agent")
    assert verdict.reasons == (
        "Accounts Agent asks a person before every change outside Opsdesk (its approval setting).",
        "Rule “Entries and payments above an amount”: the amount, ₹9,00,000, is above ₹1,00,000.",
    )
    assert verdict.rules == ("amount",)


def test_the_highest_approver_and_the_most_approvals_of_the_matching_rules_count() -> None:
    rules = (
        AMOUNT,
        Rule(
            "large",
            "Large payments",
            actions=frozenset({"payment"}),
            threshold_minor=10 * LAKH,
            approver=Approver.ADMIN,
            needed=2,
        ),
        Rule("huge", "Very large payments", threshold_minor=50 * LAKH, approver=Approver.OWNER),
    )

    def asked(rupees: int) -> tuple[Approver, int, tuple[str, ...]]:
        verdict = evaluate(ApprovalPolicy.SELECTED, rules, voucher(rupees, kind=ActionKind.PAYMENT), agent="A")
        return verdict.approver, verdict.needed, verdict.rules

    assert asked(2_00_000) == (Approver.MANAGER, 1, ("amount",))
    assert asked(20_00_000) == (Approver.ADMIN, 2, ("amount", "large"))
    assert asked(60_00_000) == (Approver.OWNER, 2, ("amount", "large", "huge"))
    # A yes without a rule (the agent's own setting) is anyone's who may approve.
    alone = evaluate(ApprovalPolicy.ALWAYS, (), voucher(100), agent="A")
    assert (alone.approver, alone.needed) == (Approver.MANAGER, 1)


def test_a_reason_can_be_put_first() -> None:
    nothing = evaluate(ApprovalPolicy.AUTONOMOUS, RULES, mail("a@customer.example"), agent="A")
    asked = nothing.with_reason("This step of the workflow sends its message only after approval.")
    assert asked.required
    assert asked.reasons == ("This step of the workflow sends its message only after approval.",)


@pytest.mark.parametrize(
    ("approved", "risk", "covered"),
    [
        ((), voucher(500), False),
        # A yes to the whole step (an approval step right before).
        ((Covered(None, None, None),), voucher(9_00_000), True),
        # The same entry, or a smaller one for the same party.
        ((Covered(ActionKind.POSTING, 50_000_00, "Sharma Traders"),), voucher(50_000), True),
        ((Covered(ActionKind.POSTING, 50_000_00, "sharma  traders"),), voucher(40_000), True),
        # Not more money, not another party, not another kind of thing.
        ((Covered(ActionKind.POSTING, 50_000_00, "Sharma Traders"),), voucher(5_00_000), False),
        ((Covered(ActionKind.POSTING, 50_000_00, "Sharma Traders"),), voucher(50_000, "Gupta Steel"), False),
        ((Covered(ActionKind.POSTING, 50_000_00, "Sharma Traders"),), voucher(50_000, kind=ActionKind.PAYMENT), False),
        ((Covered(ActionKind.POSTING, None, "Sharma Traders"),), voucher(50_000), False),
        # One of several is enough.
        (
            (
                Covered(ActionKind.EMAIL, None, "a@customer.example"),
                Covered(ActionKind.POSTING, 50_000_00, "Sharma Traders"),
            ),
            voucher(50_000),
            True,
        ),
        # An email to the same people.
        ((Covered(ActionKind.EMAIL, None, "a@customer.example"),), mail("a@customer.example"), True),
        ((Covered(ActionKind.EMAIL, None, "a@customer.example"),), mail("b@elsewhere.example"), False),
        # With no amount and no party, the words tell actions apart.
        # A yes to an email is a yes to it with the files it named: not with others, more or none.
        ((Covered(ActionKind.EMAIL, None, "a@customer.example", QUOTE.summary),), QUOTE, True),
        ((Covered(ActionKind.EMAIL, None, "a@customer.example", QUOTE.summary),), PRICES, False),
        ((Covered(ActionKind.EMAIL, None, "a@customer.example", QUOTE.summary),), mail("a@customer.example"), False),
        (
            (Covered(ActionKind.EMAIL, None, "a@customer.example", mail("a@customer.example").summary),),
            QUOTE,
            False,
        ),
        ((Covered(ActionKind.SHEET, None, None, ROWS.summary),), ROWS, True),
        (
            (Covered(ActionKind.SHEET, None, None, ROWS.summary),),
            Risk(ActionKind.SHEET, "Change the cells Prices!A1:C40 in Google Sheets"),
            False,
        ),
        # A further voucher beside the one from last time: only a yes to exactly that, not one to the first
        # voucher, nor to the step as a whole.
        ((Covered(ActionKind.POSTING, 50_000_00, "Sharma Traders", "Post a voucher"),), FURTHER, False),
        ((Covered(None, None, None),), FURTHER, False),
        ((Covered(ActionKind.POSTING, 50_000_00, "Sharma Traders", FURTHER.summary),), FURTHER, True),
    ],
)
def test_what_a_yes_covers(approved: tuple[Covered, ...], risk: Risk, covered: bool) -> None:
    assert covers(approved, risk) is covered


def test_names_are_compared_without_capitals_and_spaces() -> None:
    assert party_key("  Sharma   TRADERS ") == "sharma traders"
    assert on_list("a@customer.example", {"customer.example"})
    assert on_list("a@customer.example", {"@customer.example"})
    assert on_list("a@customer.example", {"a@customer.example"})
    assert not on_list("a@customer.example", {"example"})
    assert not on_list("sharma traders", {"traders"})


def test_an_action_is_one_readable_line() -> None:
    risk = Risk(ActionKind.FILE, "Save “a\n b”   in the folder " + "x" * 400, parties=(" Sharma   Traders ", " "))
    assert "\n" not in risk.summary
    assert len(risk.summary) == 200
    assert risk.summary.endswith("…")
    assert risk.parties == ("Sharma Traders",)
    assert risk.counterparty == "Sharma Traders"
    assert Risk(ActionKind.SHEET, "Add rows").counterparty is None


def test_the_files_of_an_email_are_always_named_in_full() -> None:
    assert QUOTE.summary == "Send “Reply” to a@customer.example, with “quote.pdf”"
    assert PRICES.summary.endswith(", with “quote.pdf” and “prices.xlsx”")
    # However many addresses it goes to, what leaves with it is not what gets cut.
    many = mail(*(f"person{n}@customer.example" for n in range(30)), files=("quote.pdf",))
    assert many.summary.endswith("…, with “quote.pdf”")


def test_who_is_above_whom_and_what_the_builder_calls_them() -> None:
    assert [above(one) for one in Approver] == [Approver.ADMIN, Approver.OWNER, Approver.OWNER]
    assert approver_named("An admin or the owner") is Approver.ADMIN
    assert approver_named("The owner") is Approver.OWNER
    # What older workflows say, and anything else: whoever may approve.
    assert approver_named("Operations manager") is Approver.MANAGER
    assert approver_named("") is Approver.MANAGER
