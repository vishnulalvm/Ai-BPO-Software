"""Where an agent's action meets the company's approval rules.

A tool that changes something outside Opsdesk says what it is about to do (``Risk``). The gate answers
whether that may happen now. It may when the agent works on its own, when a person has already said yes to
it at this step, or when neither the agent's setting nor a rule asks for a person. Otherwise the action is
held: the tool does not run, the step ends, and the workflow makes an approval request that names the
action and the reasons. When the request is approved the step runs again, and this time the gate finds the
action covered.

The decision itself is ``rules.evaluate``, which is pure. The gate only reads what it needs for it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from opsdesk_api.core.db import Database
from opsdesk_api.engine.executors import Job
from opsdesk_api.modules.agents.enums import ApprovalPolicy
from opsdesk_api.modules.approvals.repository import ApprovalRepository
from opsdesk_api.modules.approvals.rules import WHO, Risk, Verdict, covers, evaluate


@dataclass(frozen=True)
class Hold:
    """An action that waits for a person."""

    risk: Risk
    verdict: Verdict

    def as_dict(self) -> dict[str, Any]:
        """For the approval request (``Outcome.gate``): plain values that the workflow's history can hold."""
        return {
            "kind": self.risk.kind.value,
            "amount_minor": self.risk.amount_minor,
            "counterparty": self.risk.counterparty,
            "reasons": list(self.verdict.reasons),
            "approver": self.verdict.approver.value,
            "needed": self.verdict.needed,
        } | ({"call": dict(self.risk.call)} if self.risk.call is not None else {})

    @property
    def told(self) -> str:
        """What the model reads in place of the tool's result."""
        people = "Two people" if self.verdict.needed == 2 else "A person"
        return (
            f"Not done yet. {people} must approve this first: {' '.join(self.verdict.reasons)} Opsdesk asks "
            f"{WHO[self.verdict.approver]} now. Do nothing more in this step: end it with done set to false, "
            "and say in the summary what waits for approval. When it is approved this step runs again, and "
            "you do it then."
        )


@dataclass
class Gate:
    db: Database
    job: Job
    currency: str = "INR"
    # What was held in this step, in the order it was tried. The first becomes the approval request.
    held: list[Hold] = field(default_factory=list)

    async def judge(self, risk: Risk) -> Verdict:
        """What the agent's setting and the company's rules say about this action, whatever was approved."""
        company_id = self.job.task.company_id
        async with self.db.acting_for(company_id) as session:
            approvals = ApprovalRepository(session)
            rules = await approvals.rules(company_id)
            new = await approvals.new_parties(company_id, risk.parties)
        return evaluate(
            self.job.agent.approval_policy, rules, risk, agent=self.job.agent.name, new=new, currency=self.currency
        )

    async def hold(self, risk: Risk, because: Sequence[str] = (), also: Sequence[str] = ()) -> Hold | None:
        """None: the action may happen now. Otherwise it waits, and this says for what.

        ``because``: reasons to ask that hold whatever the agent's setting and the rules say. ``also``: what
        the person who is asked reads besides the reasons."""
        alone = self.job.agent.approval_policy is ApprovalPolicy.AUTONOMOUS and not because
        if alone or covers(self.job.covered, risk):
            return None
        verdict = await self.judge(risk)
        for reason in reversed(because):
            verdict = verdict.with_reason(reason)
        if not verdict.required:
            return None
        hold = Hold(risk, verdict.told_also(also))
        self.held.append(hold)
        return hold

    async def done(self, risk: Risk) -> None:
        """The action happened. Its parties are not new any more."""
        if risk.parties:
            company_id = self.job.task.company_id
            async with self.db.acting_for(company_id) as session:
                await ApprovalRepository(session).remember_parties(company_id, risk.parties)
