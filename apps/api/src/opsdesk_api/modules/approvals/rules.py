"""Whether an action an agent is about to take must wait for a person, who may say yes, and why.

Pure: no database, no clock, no model. The same rules and the same action give the same answer, and every
"yes" comes with the sentences that explain it, which the approval request shows.

An action is described by what it is (``ActionKind``), its amount and the other side. A rule matches when
every condition it has holds; a condition it does not have is not asked. When several rules match, the
request names all of them and takes the highest approver and the larger number of approvals any of them asks.

Some actions the rules cannot weigh: Opsdesk does not know what a tool of an MCP server does, for whom or for
how much. Such an action says so (``Risk.unknown``), and it waits for a person unless the agent works on its own.

The agent's own setting comes first: an agent that works on its own is not stopped by the rules (only by an
approval step in its workflow), and one that always asks is stopped for every change, whatever the rules say.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from opsdesk_api.core.money import rupees
from opsdesk_api.modules.agents.enums import ApprovalPolicy
from opsdesk_api.modules.identity.enums import Role

from .enums import ActionKind, Approver, PartyMatch

SUMMARY_CHARS = 200
RANK = {Approver.MANAGER: 0, Approver.ADMIN: 1, Approver.OWNER: 2}
ROLE_OF = {Approver.MANAGER: Role.MANAGER, Approver.ADMIN: Role.ADMIN, Approver.OWNER: Role.OWNER}
# Who may decide, as a request says it.
WHO = {
    Approver.MANAGER: "a manager, an admin or the owner",
    Approver.ADMIN: "an admin or the owner",
    Approver.OWNER: "the owner",
}
KIND_WORDS = {
    ActionKind.POSTING: "entry in the books",
    ActionKind.PAYMENT: "payment",
    ActionKind.EMAIL: "email that is sent",
    ActionKind.SHEET: "change to a spreadsheet",
    ActionKind.FILE: "file saved outside Opsdesk",
    ActionKind.OTHER: "change outside Opsdesk",
}


def party_key(name: str) -> str:
    """A party's name as it is compared: lower case, single spaces."""
    return " ".join(name.split()).casefold()


def above(approver: Approver) -> Approver:
    """The next level up. The owner has nobody above."""
    return {Approver.MANAGER: Approver.ADMIN, Approver.ADMIN: Approver.OWNER}.get(approver, Approver.OWNER)


def approver_named(text: str) -> Approver:
    """The approver an approval step names in the builder. Anything else, also what older workflows say
    ("Operations manager"): whoever may approve."""
    return {"An admin or the owner": Approver.ADMIN, "The owner": Approver.OWNER}.get(text.strip(), Approver.MANAGER)


@dataclass(frozen=True)
class Risk:
    """Something an agent is about to do outside Opsdesk."""

    kind: ActionKind
    # What a person is asked to approve: "Post a Purchase voucher of ₹11,800.00 for Sharma Traders in Tally".
    summary: str
    amount_minor: int | None = None
    # The other side: the vendor or customer of an entry, the addresses an email goes to.
    parties: tuple[str, ...] = ()
    # The names of the files that go with it. The summary ends with them.
    files: tuple[str, ...] = ()
    # The call itself, where the words cannot say everything it would do: a tool of an MCP server. The person
    # sees it whole, and a yes covers this call and no other.
    call: Mapping[str, Any] | None = field(default=None, hash=False)
    # Why Opsdesk cannot weigh this by the company's rules, as a sentence. An agent that asks "when a rule
    # says so" asks for this too. None: the rules can tell.
    unknown: str | None = None
    # Only a yes to these very words covers it: a further voucher beside one that is there, or taking one
    # back. A yes to the step, or to something like it, does not.
    exact: bool = False

    def __post_init__(self) -> None:
        # One line of a readable length, whatever names the model put in: it is shown to a person, stored
        # with the request, and compared when the step runs again.
        words = " ".join(self.summary.split())
        words = words if len(words) <= SUMMARY_CHARS else f"{words[: SUMMARY_CHARS - 1]}…"
        if self.files:
            # Never cut: a person must see every file that would leave, and ``covers`` compares them.
            words = f"{words}, with {quoted(self.files)}"
        object.__setattr__(self, "summary", words)
        object.__setattr__(self, "parties", tuple(" ".join(name.split()) for name in self.parties if name.strip()))

    @property
    def counterparty(self) -> str | None:
        return ", ".join(self.parties) or None


@dataclass(frozen=True)
class Rule:
    key: str
    label: str
    enabled: bool = True
    actions: frozenset[str] = frozenset()
    threshold_minor: int | None = None
    parties: PartyMatch = PartyMatch.ANY
    party_names: frozenset[str] = frozenset()
    approver: Approver = Approver.MANAGER
    needed: int = 1

    @classmethod
    def of(cls, row: Any) -> "Rule":
        """From a stored rule (``ApprovalRule``)."""
        return cls(
            key=row.key,
            label=row.label,
            enabled=row.enabled,
            actions=frozenset(row.actions or ()),
            threshold_minor=row.threshold_minor,
            parties=PartyMatch(row.parties),
            party_names=frozenset(party_key(name) for name in row.party_names or () if name.strip()),
            approver=Approver(row.approver),
            needed=row.approvals_needed,
        )


@dataclass(frozen=True)
class Verdict:
    required: bool
    # One sentence per cause, in the order of the rules.
    reasons: tuple[str, ...] = ()
    approver: Approver = Approver.MANAGER
    needed: int = 1
    # The keys of the rules that matched.
    rules: tuple[str, ...] = ()

    def with_reason(self, reason: str) -> "Verdict":
        """The same answer, required for one more cause that is named first."""
        return Verdict(True, (reason, *self.reasons), self.approver, self.needed, self.rules)

    def told_also(self, also: Sequence[str]) -> "Verdict":
        """The same answer, with more to read for whoever is asked."""
        return Verdict(self.required, (*self.reasons, *also), self.approver, self.needed, self.rules)


def quoted(names: Iterable[str]) -> str:
    listed = [f"“{name}”" for name in names]
    return listed[0] if len(listed) == 1 else f"{', '.join(listed[:-1])} and {listed[-1]}"


def on_list(key: str, names: Collection[str]) -> bool:
    """Whether a party is among a rule's names. An email address is also there by its domain
    ("customer.example" or "@customer.example")."""
    if key in names:
        return True
    _, at, domain = key.rpartition("@")
    return bool(at) and (domain in names or f"@{domain}" in names)


def why(rule: Rule, risk: Risk, *, new: Collection[str], currency: str = "INR") -> str | None:
    """The sentence that says why this rule stops this action. None: it does not.

    ``new``: the keys of the action's parties that Opsdesk has done nothing with before.
    """
    if not rule.enabled or (rule.actions and risk.kind.value not in rule.actions):
        return None
    causes: list[str] = []
    if rule.threshold_minor is not None:
        if risk.amount_minor is None or risk.amount_minor <= rule.threshold_minor:
            return None
        causes.append(
            f"the amount, {rupees(risk.amount_minor, currency)}, is above {rupees(rule.threshold_minor, currency)}"
        )
    parties = {party_key(name): name for name in risk.parties if name.strip()}
    if rule.parties is PartyMatch.NEW:
        fresh = [name for key, name in parties.items() if key in new]
        if not fresh:
            return None
        causes.append(f"Opsdesk has done nothing with {quoted(fresh)} before")
    elif rule.parties is PartyMatch.LISTED:
        hit = [name for key, name in parties.items() if on_list(key, rule.party_names)]
        if not hit:
            return None
        causes.append(f"{quoted(hit)} {'is' if len(hit) == 1 else 'are'} on the rule's list")
    elif rule.parties is PartyMatch.UNLISTED:
        miss = [name for key, name in parties.items() if not on_list(key, rule.party_names)]
        if not miss:
            return None
        causes.append(f"{quoted(miss)} {'is' if len(miss) == 1 else 'are'} not on the rule's list")
    if not causes:
        causes.append(f"it applies to every {KIND_WORDS[risk.kind]}")
    return f"Rule “{rule.label}”: {' and '.join(causes)}."


def evaluate(
    policy: ApprovalPolicy,
    rules: Sequence[Rule],
    risk: Risk,
    *,
    agent: str,
    new: Collection[str] = (),
    currency: str = "INR",
) -> Verdict:
    """Whether this action of an agent with this approval setting waits for a person."""
    if policy is ApprovalPolicy.AUTONOMOUS:
        return Verdict(False)
    matched = [(rule, said) for rule in rules if (said := why(rule, risk, new=new, currency=currency))]
    reasons = [said for _, said in matched]
    if policy is ApprovalPolicy.ALWAYS:
        reasons.insert(0, f"{agent} asks a person before every change outside Opsdesk (its approval setting).")
    if not reasons and risk.unknown:
        reasons.append(risk.unknown)
    if not reasons:
        return Verdict(False)
    approver = max((rule.approver for rule, _ in matched), key=RANK.__getitem__, default=Approver.MANAGER)
    needed = max((rule.needed for rule, _ in matched), default=1)
    return Verdict(True, tuple(reasons), approver, needed, tuple(rule.key for rule, _ in matched))


@dataclass(frozen=True)
class Covered:
    """What a person said yes to: an approved request at a step."""

    kind: ActionKind | None
    amount_minor: int | None
    counterparty: str | None
    # What the person read: the action in words.
    action: str | None = None
    # The call they read, when it was about one (``Risk.call``).
    call: Mapping[str, Any] | None = field(default=None, hash=False)


def covers(approved: Iterable[Covered], risk: Risk) -> bool:
    """Whether one of the approved requests is about this action: the same kind of thing, for the same
    party, and not for more money. A yes to ₹50,000 is not a yes to ₹5,00,000. An action with no amount and
    no party (rows in a sheet, a file in a folder) is told apart by its words: a yes to adding rows to one
    tab is not a yes to changing cells in another. So is an email, whose words name the files that go with
    it: a yes to sending the quote is not a yes to sending the price list, to the same address or not. A call
    of an MCP server's tool is covered by a yes to that call, with everything it sends, and by nothing else."""
    if risk.exact:
        return any(one.kind is risk.kind and one.action == risk.summary for one in approved)
    for one in approved:
        if one.kind is None:
            return True  # a yes to the step as a whole
        if risk.call is not None or one.call is not None:
            if risk.call is not None and one.call is not None and dict(one.call) == dict(risk.call):
                return True
            continue
        if one.kind is not risk.kind or party_key(one.counterparty or "") != party_key(risk.counterparty or ""):
            continue
        if risk.amount_minor is None:
            by_party = bool(risk.parties) and risk.kind is not ActionKind.EMAIL
            if by_party or one.action is None or one.action == risk.summary:
                return True
        elif one.amount_minor is not None and risk.amount_minor <= one.amount_minor:
            return True
    return False
