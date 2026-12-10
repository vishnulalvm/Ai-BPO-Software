"""The approval rules a company starts with. A company changes, switches off or adds to them in Settings."""

from dataclasses import dataclass

from .enums import ActionKind, PartyMatch

PAISE = 100


@dataclass(frozen=True)
class DefaultRule:
    key: str
    label: str
    detail: str
    actions: tuple[ActionKind, ...]
    enabled: bool = True
    threshold_minor: int | None = None
    parties: PartyMatch = PartyMatch.ANY


DEFAULT_RULES: tuple[DefaultRule, ...] = (
    DefaultRule(
        "amount",
        "Entries and payments above an amount",
        "An entry in the books or a payment above this amount waits for a person.",
        (ActionKind.POSTING, ActionKind.PAYMENT),
        threshold_minor=100_000 * PAISE,
    ),
    DefaultRule(
        "new-vendor",
        "First time with a vendor or customer",
        "An entry or payment for a party that Opsdesk has done nothing with before.",
        (ActionKind.POSTING, ActionKind.PAYMENT),
        parties=PartyMatch.NEW,
    ),
    DefaultRule(
        "external-email",
        "Emails that are sent",
        "The agent writes the email. A person reads it before it goes out.",
        (ActionKind.EMAIL,),
    ),
    DefaultRule(
        "sheet",
        "Changes to a spreadsheet",
        "Rows an agent adds and cells it changes in Google Sheets or Excel.",
        (ActionKind.SHEET,),
        enabled=False,
    ),
)
