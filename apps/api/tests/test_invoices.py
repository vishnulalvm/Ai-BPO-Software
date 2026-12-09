"""The arithmetic of an Indian tax invoice: GSTINs, the tax split, totals and the amount in words."""

from decimal import Decimal
from typing import Any

import pytest

from opsdesk_api.runtime.chat import ToolCall
from opsdesk_api.runtime.invoices import (
    CHECKS,
    CheckInvoice,
    amount_from_words,
    check_digit,
    check_invoice,
    gstin_problem,
    hsn_problem,
)
from opsdesk_api.runtime.tools import Reach, Toolbox

MAHARASHTRA = "27AAPFU0939F1ZV"
KARNATAKA = "29AAGCB7383J1Z4"


def test_a_gstins_last_character_follows_from_the_others() -> None:
    assert (check_digit(MAHARASHTRA[:14]), check_digit(KARNATAKA[:14])) == ("V", "4")
    assert gstin_problem(MAHARASHTRA) is None
    assert gstin_problem(" 27aapfu 0939f1zv ") is None  # as it is typed or read off a scan


@pytest.mark.parametrize(
    ("gstin", "problem"),
    [
        ("27AAPFU0939F1ZX", "its check digit does not fit: the last character should be V."),
        ("27AAPFU0989F1ZV", "its check digit does not fit"),  # one digit misread
        ("27AAPFU0939F1Z", "it has 14 characters, and a GSTIN has 15"),
        ("27AAPFU0939F1!V", "it does not have the form of a GSTIN"),
        ("AAAPFU0939F1ZVV", "it does not have the form of a GSTIN"),
        ("50AAPFU0939F1Z1", "it begins with 50, which is no state's code"),
    ],
)
def test_what_is_wrong_with_a_gstin_is_said(gstin: str, problem: str) -> None:
    assert (gstin_problem(gstin) or "").startswith(problem)


@pytest.mark.parametrize(
    ("words", "amount"),
    [
        ("Rupees One Lakh Eighteen Thousand Only", "118000"),
        (
            "INR Twelve Crore Thirty Four Lakh Fifty Six Thousand Seven Hundred Eighty Nine and Fifty Paise Only",
            "123456789.50",
        ),
        ("Eighteen Thousand Four Hundred and Fifty Paise Only", "18400.50"),
        ("One Thousand Two Hundred Rupees and Paise Five", "1200.05"),
        ("One Thousand Two Hundred Rupees Fifty Paise", "1200.50"),
        ("Rupees One Thousand Fifty Paise", "1000.50"),
        ("Rupees One Hundred and One and Five Paise Only", "101.05"),
        ("Rupees Ninety-Nine and Fifty Paise", "99.50"),
        ("Five Lakhs Only", "500000"),
        ("Rupees Fourty Two Only", "42"),  # as invoices spell it
        ("Fifty Paise", "0.50"),
        ("Rs. Two Thousand Five Hundred", "2500"),
    ],
)
def test_an_amount_in_words_is_read_the_indian_way(words: str, amount: str) -> None:
    assert amount_from_words(words) == Decimal(amount)


@pytest.mark.parametrize("words", ["", "Rupees Only", "As per the invoice", "Rupees Ninety Nine Fifty Paise", "Paise"])
def test_words_that_are_no_amount_are_not_guessed(words: str) -> None:
    assert amount_from_words(words) is None


def test_an_hsn_code_has_four_six_or_eight_digits() -> None:
    assert [hsn_problem(code) for code in ("4819", "481910", "4819 1010", "9983")] == [None] * 4
    assert hsn_problem("48191") == "it has 5 digits, and an HSN or SAC code has 4, 6 or 8"
    assert hsn_problem("48A9") == "it is not made of digits only"


def invoice(**values: Any) -> CheckInvoice:
    given: dict[str, Any] = {
        "supplier_gstin": MAHARASHTRA,
        "buyer_gstin": MAHARASHTRA,
        "taxable_value": 100000,
        "cgst": 9000,
        "sgst": 9000,
        "igst": 0,
        "other_charges": 0,
        "total": 118000,
        "amount_in_words": "Rupees One Lakh Eighteen Thousand Only",
        "hsn_codes": ["4819", "48191010"],
    }
    return CheckInvoice(**(given | values))


def test_an_invoice_whose_numbers_agree_has_no_problem() -> None:
    assert check_invoice(invoice()).split("\n") == [
        "Supplier GSTIN 27AAPFU0939F1ZV: the check digit is right. State: Maharashtra (27).",
        "Buyer GSTIN 27AAPFU0939F1ZV: the check digit is right. State: Maharashtra (27).",
        "Tax split: both parties are in Maharashtra, and the invoice charges CGST and SGST.",
        "Total: the amounts add up to 118000.00, which matches the total of 118000.00.",
        "Amount in words: it says 118000, which matches the total.",
        "HSN/SAC codes: each has a length such a code can have. Whether they fit the goods was not checked.",
        "No problem found in what was given.",
        "This compares the invoice's numbers with each other. It does not show that the invoice is genuine.",
    ]


def test_tax_between_two_states_is_igst() -> None:
    between = check_invoice(invoice(buyer_gstin=KARNATAKA, cgst=0, sgst=0, igst=18000))
    assert "Tax split: the parties are in different states, and the invoice charges IGST." in between
    assert "No problem found" in between

    wrong = check_invoice(invoice(buyer_gstin=KARNATAKA))
    assert (
        "PROBLEM: The supplier is in Maharashtra and the buyer in Karnataka, which calls for IGST, but the invoice "
        "charges CGST or SGST. (It can still be right when the goods were supplied in the supplier's state: look at "
        "the place of supply.)"
    ) in wrong
    assert "1 problem found." in wrong

    inside = check_invoice(invoice(cgst=0, sgst=0, igst=18000))
    assert (
        "PROBLEM: Both GSTINs are in Maharashtra, which calls for CGST and SGST, but the invoice charges IGST."
        in inside
    )


def test_every_number_that_does_not_fit_is_a_problem() -> None:
    found = check_invoice(
        invoice(
            supplier_gstin="27AAPFU0939F1ZX",
            cgst=9000,
            sgst=8000,
            total=118000,
            amount_in_words="Rupees One Lakh Eighty Thousand Only",
            hsn_codes=["48191"],
        )
    )

    assert "PROBLEM: Supplier GSTIN 27AAPFU0939F1ZX is not valid: its check digit does not fit" in found
    assert "Tax split: not checked. It needs both GSTINs and the three tax amounts." in found
    assert "PROBLEM: CGST (9000.00) and SGST (8000.00) differ. They are always the same amount." in found
    assert (
        "PROBLEM: The amounts do not add up: 100000.00 + 9000.00 + 8000.00 + 0.00 = 117000.00, but the total is "
        "118000.00. The difference is 1000.00."
    ) in found
    assert "PROBLEM: The amount in words says 180000, but the total in figures is 118000.00." in found
    assert "PROBLEM: HSN/SAC code '48191' cannot be right: it has 5 digits" in found
    assert "5 problems found." in found


def test_rounding_and_other_charges_are_part_of_the_sum() -> None:
    rounded = check_invoice(invoice(taxable_value=99999.6, total=118000, other_charges=0.4))
    assert "Total: the amounts add up to 118000.00" in rounded
    # A rupee of rounding either way is not a problem, and the words may leave the paise out.
    near = check_invoice(invoice(total=118000.4, amount_in_words="Rupees One Lakh Eighteen Thousand Only"))
    assert "No problem found" in near
    freight = check_invoice(invoice(other_charges=500, total=118000))
    assert "+ 500.00 = 118500.00, but the total is 118000.00. The difference is -500.00." in freight


def test_what_is_not_given_is_not_checked() -> None:
    bare = check_invoice(
        CheckInvoice(
            supplier_gstin=None,
            buyer_gstin="  ",
            taxable_value=None,
            cgst=None,
            sgst=None,
            igst=None,
            other_charges=None,
            total=None,
            amount_in_words="Rupees Five Hundred Only",
            hsn_codes=[],
        )
    )

    assert bare.split("\n") == [
        "Supplier GSTIN: none was given, so it was not checked.",
        "Buyer GSTIN: none was given, so it was not checked.",
        "Tax split: not checked. It needs both GSTINs and the three tax amounts.",
        "Total: not checked. It needs the taxable value, the three tax amounts and the total.",
        "Amount in words: it says 500. No total was given to compare it with.",
        "No problem found in what was given.",
        "This compares the invoice's numbers with each other. It does not show that the invoice is genuine.",
    ]
    unread = check_invoice(invoice(amount_in_words="As per the invoice"))
    assert "Amount in words: it could not be read as a number here. Compare it with the total yourself." in unread


async def test_the_check_is_a_tool_every_agent_has() -> None:
    nowhere: Any = None  # the check reads nothing
    box = Toolbox(CHECKS, Reach(nowhere, nowhere), may_change_things=False)
    args = invoice().model_dump()

    result = await box.call(ToolCall("call-1", "check_invoice", args))
    missing = await box.call(ToolCall("call-2", "check_invoice", {"total": 5}))

    assert (result.failed, "No problem found in what was given." in result.text) == (False, True)
    assert (missing.failed, "supplier_gstin: Field required" in missing.text) == (True, True)
    assert box.specs[0].schema["required"] == list(args)  # every value is asked for, null where the invoice has none
