"""Checks on an Indian tax invoice that are arithmetic, not judgment.

A model reads an invoice well and adds up badly, and it cannot work out a check digit at all. So what can
be computed is computed here, and offered to every agent as the tool ``check_invoice``:

- a GSTIN's check digit, and the state its first two digits name;
- whether the tax is split the way the two states call for (CGST and SGST inside one state, IGST between two);
- whether the amounts add up to the total;
- whether the amount in words says the same as the total;
- whether the HSN or SAC codes have a length such a code can have.

It checks the numbers against each other. It cannot tell whether an invoice is genuine, and says so.
"""

import re
from decimal import Decimal, InvalidOperation

from pydantic import Field

from .tools import Args, Reach, Tool

GSTIN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3}$")
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

STATES = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "25": "Daman and Diu",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "28": "Andhra Pradesh (before 2014)",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
    "99": "Centre Jurisdiction",
}


def tidy_gstin(text: str) -> str:
    return "".join(text.split()).upper()


def check_digit(first_fourteen: str) -> str:
    """The fifteenth character of a GSTIN, from the fourteen before it."""
    total = 0
    for index, char in enumerate(first_fourteen):
        product = ALPHABET.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return ALPHABET[(36 - total % 36) % 36]


def gstin_problem(gstin: str) -> str | None:
    """What is wrong with the GSTIN. None: its form and its check digit are right."""
    gstin = tidy_gstin(gstin)
    if len(gstin) != 15:
        return f"it has {len(gstin)} characters, and a GSTIN has 15"
    if not GSTIN.fullmatch(gstin):
        return "it does not have the form of a GSTIN (2 digits for the state, the 10 characters of a PAN, then 3 more)"
    if gstin[:2] not in STATES:
        return f"it begins with {gstin[:2]}, which is no state's code"
    expected = check_digit(gstin[:14])
    if gstin[14] != expected:
        return (
            f"its check digit does not fit: the last character should be {expected}. "
            "One of its characters was probably misread or mistyped"
        )
    return None


# Amounts in words, the Indian way: crore, lakh, thousand, hundred.

SMALL = {
    word: number
    for number, word in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ]
    )
}
TENS = {
    word: (index + 2) * 10
    for index, word in enumerate(["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"])
}
TENS["fourty"] = 40  # a common misspelling on invoices
SCALES = {"thousand": 1_000, "lakh": 100_000, "lac": 100_000, "crore": 10_000_000}
RUPEE_WORDS = frozenset({"rupees", "rupee", "inr", "rs"})
PAISE_WORDS = frozenset({"paise", "paisa"})
NOISE = frozenset({"only", "indian"})
PLURAL = frozenset({*SCALES, "hundred"})


def _number(words: list[str]) -> int | None:
    total = current = 0
    for word in words:
        if word.endswith("s") and word[:-1] in PLURAL:
            word = word[:-1]  # "five lakhs"
        if word in SMALL:
            current += SMALL[word]
        elif word in TENS:
            current += TENS[word]
        elif word == "hundred":
            current = (current or 1) * 100
        elif word in SCALES:
            total += (current or 1) * SCALES[word]
            current = 0
        else:
            return None
    return total + current


def _last(words: list[str], wanted: frozenset[str]) -> int:
    """The place after the last of the wanted words. 0: there is none."""
    return max(
        (index + 1 for index, word in enumerate(words) if word.rstrip("s") in wanted or word in wanted), default=0
    )


def _figures(words: list[str]) -> list[str]:
    return [word for word in words if word not in RUPEE_WORDS and word != "and"]


def amount_from_words(text: str) -> Decimal | None:
    """The amount a phrase such as "Rupees One Lakh Twenty Thousand and Fifty Paise Only" says. None when
    it cannot be read as an amount."""
    words = [word for word in re.sub(r"[^a-z]+", " ", text.lower()).split() if word not in NOISE]
    marker = next((index for index, word in enumerate(words) if word in PAISE_WORDS), None)
    if marker is None:
        splits: list[tuple[list[str], list[str]]] = [(words, [])]
    elif _figures(words[marker + 1 :]):  # "… and Paise Fifty"
        splits = [(words[:marker], words[marker + 1 :])]
    else:
        # "… and Fifty Paise": the paise are the number right before the word. It begins after the last
        # "and", or after the word for rupees, or, where neither says so, after the last word such as "hundred".
        before = words[:marker]
        cuts = [_last(before, frozenset({"and"})) or _last(before, RUPEE_WORDS), _last(before, PLURAL)]
        splits = [(before[:cut], before[cut:]) for cut in cuts]
    for rupees, paise in splits:
        whole, part = _number(_figures(rupees)), _number(_figures(paise))
        if whole is None or part is None or part > 99 or not (_figures(rupees) or _figures(paise)):
            continue
        return Decimal(whole) + Decimal(part) / 100
    return None


def money(value: float | None) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def hsn_problem(code: str) -> str | None:
    digits = "".join(code.split())
    if not digits.isdigit():
        return "it is not made of digits only"
    if len(digits) not in (4, 6, 8):
        return f"it has {len(digits)} digits, and an HSN or SAC code has 4, 6 or 8"
    return None


class CheckInvoice(Args):
    supplier_gstin: str | None = Field(description="The seller's GSTIN as printed. null if the invoice shows none.")
    buyer_gstin: str | None = Field(description="The buyer's GSTIN as printed. null if the invoice shows none.")
    taxable_value: float | None = Field(description="The total before tax, in rupees. null if not shown.")
    cgst: float | None = Field(description="The CGST amount in rupees. 0 if the invoice charges none, null if unclear.")
    sgst: float | None = Field(description="The SGST or UTGST amount in rupees. 0 if none, null if unclear.")
    igst: float | None = Field(description="The IGST amount in rupees. 0 if none, null if unclear.")
    other_charges: float | None = Field(
        description="Everything else between the taxable value and the total, added up: cess, freight charged "
        "after tax, TCS, rounding off. Negative when it lowers the total. 0 if there is nothing."
    )
    total: float | None = Field(description="The invoice total in rupees, as printed. null if not shown.")
    amount_in_words: str | None = Field(description="The total in words, as printed. null if not shown.")
    hsn_codes: list[str] = Field(description="The HSN or SAC codes of the lines. Empty if the invoice shows none.")


ROUNDING = Decimal("1.00")


def check_invoice(args: CheckInvoice) -> str:
    found: list[str] = []
    problems = 0

    def problem(line: str) -> None:
        nonlocal problems
        problems += 1
        found.append(f"PROBLEM: {line}")

    states: dict[str, str | None] = {}
    for who, gstin in (("Supplier", args.supplier_gstin), ("Buyer", args.buyer_gstin)):
        states[who] = None
        if not gstin or not gstin.strip():
            found.append(f"{who} GSTIN: none was given, so it was not checked.")
            continue
        gstin = tidy_gstin(gstin)
        wrong = gstin_problem(gstin)
        if wrong:
            problem(f"{who} GSTIN {gstin} is not valid: {wrong}.")
        else:
            states[who] = gstin[:2]
            found.append(f"{who} GSTIN {gstin}: the check digit is right. State: {STATES[gstin[:2]]} ({gstin[:2]}).")

    taxable, total = money(args.taxable_value), money(args.total)
    cgst, sgst, igst = money(args.cgst), money(args.sgst), money(args.igst)
    other = money(args.other_charges) or Decimal(0)

    supplier, buyer = states["Supplier"], states["Buyer"]
    if supplier and buyer and cgst is not None and sgst is not None and igst is not None:
        if supplier == buyer:
            if igst > 0:
                problem(
                    f"Both GSTINs are in {STATES[supplier]}, which calls for CGST and SGST, "
                    "but the invoice charges IGST."
                )
            else:
                found.append(
                    f"Tax split: both parties are in {STATES[supplier]}, and the invoice charges CGST and SGST."
                )
        elif cgst > 0 or sgst > 0:
            problem(
                f"The supplier is in {STATES[supplier]} and the buyer in {STATES[buyer]}, which calls for IGST, "
                "but the invoice charges CGST or SGST. (It can still be right when the goods were supplied in "
                "the supplier's state: look at the place of supply.)"
            )
        else:
            found.append("Tax split: the parties are in different states, and the invoice charges IGST.")
    else:
        found.append("Tax split: not checked. It needs both GSTINs and the three tax amounts.")
    if cgst is not None and sgst is not None and abs(cgst - sgst) > Decimal("0.01"):
        problem(f"CGST ({cgst}) and SGST ({sgst}) differ. They are always the same amount.")

    taxes = None if cgst is None or sgst is None or igst is None else (cgst, sgst, igst)
    if taxable is not None and total is not None and taxes is not None:
        added = taxable + sum(taxes) + other
        if abs(added - total) > ROUNDING:
            problem(
                f"The amounts do not add up: {taxable} + {taxes[0]} + {taxes[1]} + {taxes[2]}"
                + (f" + {other}" if other else "")
                + f" = {added}, but the total is {total}. The difference is {total - added}."
            )
        else:
            found.append(f"Total: the amounts add up to {added}, which matches the total of {total}.")
    else:
        found.append("Total: not checked. It needs the taxable value, the three tax amounts and the total.")

    if args.amount_in_words and args.amount_in_words.strip():
        said = amount_from_words(args.amount_in_words)
        if said is None:
            found.append("Amount in words: it could not be read as a number here. Compare it with the total yourself.")
        elif total is None:
            found.append(f"Amount in words: it says {said}. No total was given to compare it with.")
        elif said != total and said != total.quantize(Decimal(1)):
            problem(f"The amount in words says {said}, but the total in figures is {total}.")
        else:
            found.append(f"Amount in words: it says {said}, which matches the total.")

    for code in args.hsn_codes:
        wrong = hsn_problem(code)
        if wrong:
            problem(f"HSN/SAC code {code!r} cannot be right: {wrong}.")
    if args.hsn_codes and not any(hsn_problem(code) for code in args.hsn_codes):
        found.append(
            "HSN/SAC codes: each has a length such a code can have. Whether they fit the goods was not checked."
        )

    found.append(
        f"{problems} problem{'' if problems == 1 else 's'} found."
        if problems
        else "No problem found in what was given."
    )
    found.append("This compares the invoice's numbers with each other. It does not show that the invoice is genuine.")
    return "\n".join(found)


async def _run(reach: Reach, args: CheckInvoice) -> str:
    return check_invoice(args)


# Every agent has it. It reads nothing and changes nothing.
CHECKS = (
    Tool(
        "check_invoice",
        "Check the numbers of an Indian tax invoice you have read: the check digits of the GSTINs and their "
        "states, whether CGST/SGST or IGST is the right tax for the two states, whether the amounts add up to "
        "the total, whether the amount in words matches it, and the form of the HSN codes. Use it whenever you "
        "read or validate a GST invoice, with the values exactly as printed: do not do this arithmetic yourself.",
        CheckInvoice,
        _run,
        doing=lambda _: "Checking the invoice's numbers",
    ),
)
