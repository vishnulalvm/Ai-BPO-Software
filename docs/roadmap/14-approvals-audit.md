# Phase 14: Approvals engine and audit log

> Status: **Done** (approve and reject links by email or WhatsApp, and telling people that a request waits, are left to Phase 16; sign-ins are not in the audit log yet: see section 9) · Depends on: 08 · Estimated effort: 4–5 days

## 1. Goal

Approval rules from Settings are evaluated on the server before any risky action; every decision and sensitive change is recorded in a tamper-evident audit log.

## 2. Requirements

**Functional**
- Rules: amount thresholds, action types (payment, posting, sending external email), vendor/customer lists, agent policy (`always | selected | autonomous`).
- Approver routing: role-based (Operations manager, Finance head, Department lead), per-role amount limits, two approvers above a high threshold.
- Timeouts: remind, escalate, auto-reject (from approval node config).
- Approve/reject with comment, from web, email link or notification.
- Audit view: who did what, when, with the data snapshot that was shown.

**Non-functional**
- Rule evaluation deterministic and explainable (the UI shows *why* approval is needed).
- Audit log append-only; cannot be edited or deleted by app roles.
- Exportable for compliance (CSV/JSON).

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Rule expression | **JSONLogic** stored in `approval_rules.expression` (UI builds it); evaluated in Python |
| Policy engine (later) | **Cerbos** or **OPA** if rules become complex |
| Audit storage | `audit_log` table, insert-only (DB role has only INSERT/SELECT), hash chain (`prev_hash`, `hash`) for tamper evidence |
| Signed email actions | One-time signed tokens (itsdangerous / JWT) with short expiry |

## 4. Architecture

```
Workflow reaches side-effect step
  → evaluate_approval activity(context: agent, action, amount, counterparty)
     → RuleEngine → {required: bool, reasons[], approvers: [role], quorum}
  → if required: create approval(s) → notify → wait signal(s) until quorum or timeout
  → decision → audit_log entry {actor, action, before/after snapshot, ip, user_agent, hash}
```

### Decision changes (made while building)

| Planned | Built | Why |
| --- | --- | --- |
| Rules as JSONLogic in `approval_rules.expression`, built by the UI | Rules are typed columns: the kinds of action, an amount the action must be above, and who is on the other side (anyone, someone new, on a list, not on a list). `modules/approvals/rules.py` evaluates them and writes one sentence per rule that matched | Every rule the requirements name fits these three questions. A typed rule can be shown in a form, checked when it is saved and explained in a sentence; an expression language would need its own editor and its own explanations. A richer language can replace the evaluator later without changing what calls it |
| The workflow evaluates the rules when it reaches a side-effect step (`evaluate_approval` activity) | The rules are evaluated at the action itself: when a tool that changes something outside is about to run (`runtime/gate.py`), and when a message step is about to send. The step stops, the workflow makes the request, and the same step runs again once it is approved | Only at the action are the amount and the party known: the model decides them while the step runs. A check before the step could only guess, and an agent could do more in a step than the check saw |
| The standard workflow has a "matches a rule?" condition and an approval step | The standard workflow is start, work, save, report for every agent. An agent's setting decides when it stops: "Ask before every change", "Ask when a rule matches", "Work on its own" | The condition was a model's guess about the rules. Now the rules themselves decide, and an agent that changes nothing outside is not stopped at all |
| Approvers by job title (Operations manager, Finance head, Department lead), with per-role amount limits | A request names the least role that may decide: manager, admin or owner. A rule names it, and an approval step can. A rule with an amount and a higher approver is the per-role limit ("above ₹5,00,000 the owner decides") | The company's roles are the only thing Opsdesk knows about a person. Job titles would be a second, unchecked list |
| Quorum: wait for signals until enough people said yes | Each person's decision is a row (`approval_decisions`). A request needs one or two approvals; the first of two leaves it waiting; one rejection rejects, also from someone who approved earlier | The database stays the truth, as everywhere in the engine: the workflow reads the request again and follows |
| A yes approves the step | A yes covers the same kind of action for the same party up to the approved amount, at that step. A larger amount, another party or another action asks again | Otherwise an approved ₹10,000 voucher would let a ₹10,00,000 one through when the step runs again |
| Escalation | "Pass it up after 1 day": the request moves one role up (manager to admin, admin to owner), once | Enough for a small company. Whom to tell is Phase 16 |
| Audit entries are written by a helper that services call | `Journal.record`, which every saved action already calls, writes the entry in the same transaction. The database numbers and seals the entries when the transaction commits (a deferred trigger), so two actions at once cannot fork the chain | No service can forget it, and the chain does not depend on application code getting the order right |
| Signed approve and reject links for email and WhatsApp | Not built | They need the notifications of Phase 16 to carry them |
| Cerbos or OPA later | Unchanged: not needed yet | |

## 5. Implementation steps

1. Rule model and evaluator with explanation output; migrate existing `ApprovalRule` settings to expressions.
2. Settings UI: rule editor (threshold, action types, approver role, second approver).
3. Approver routing + quorum logic in workflow (Phase 08 approval node).
4. Reminders/escalation timers.
5. Audit log table, DB permissions, hash chain, write helper used by all services.
6. Audit screen (filter by actor, entity, date) and export.
7. Signed approve/reject links for email/WhatsApp (Phase 16).

## 6. Testing and definition of done

- Table-driven rule tests; explanation text snapshot tests.
- Workflow tests: dual approval, one rejects, timeout escalation.
- Audit chain verification test (tampering detected).

## 7. Dependencies and prerequisites

- Phase 08 approval node; Phase 04 roles.

## 8. Scalability and extensions

- Delegation (out-of-office approvers), approval from mobile push.
- Ship audit log to immutable storage (S3 Object Lock) for long retention.
- Compliance reports (SOC 2, ISO 27001 evidence).

## 9. Outcome (as delivered)

### What exists

- **Rules** (`approval_rules`, migration `0015`): the kinds of action (entries in the books, payments, emails that are sent, changes to a spreadsheet, files saved in a shared folder), an amount, the other side (anyone, someone Opsdesk has done nothing with before, on the rule's list, not on it), who decides and whether two people must. A new company starts with four: entries and payments above ₹1,00,000, first time with a vendor or customer, emails that are sent, and changes to a spreadsheet (switched off).
- **Evaluation** (`modules/approvals/rules.py`, pure): `evaluate(policy, rules, risk)` gives whether a person is needed, a sentence per reason, the approver and how many. Several rules that match: the highest approver and the larger number win. An agent set to "Ask before every change" stops for every change outside; one set to "Work on its own" is not stopped by the rules.
- **The gate** (`runtime/gate.py`): a tool that changes something outside says what it is about to do (`Tool.risk`: kind, amount, parties, a sentence). The gate holds it when a person is needed and nothing approved covers it. The step ends, the request is made with the reasons, and the step runs again after a yes. Who a voucher was posted for and whom an email went to is remembered (`counterparties`), which is how "new" is known.
- **Requests:** `approvals` carry the reasons, the kind, the amount, the party, the least role that may decide and how many approvals are needed. `approval_decisions` holds each person's answer. `POST /approvals/{id}/decision` answers 403 `approver-required` to a role below the request's.
- **Approval steps** in the builder: "Who decides" (anyone who may approve, an admin or the owner, the owner) and "If nobody answers" (keep waiting, remind after 4 hours, pass it up after 1 day, reject after 1 day).
- **Settings → Approval rules:** switch a rule on and off, edit it in a dialog, add and remove rules (`POST /settings/approval-rules`, `DELETE /settings/approval-rules/{id}`, at most 50). Each rule shows what it asks for in one line.
- **On a task:** the request shows what the agent wants to do, for whom, the amount, why it stopped, who decides, "1 of 2 approvals so far" and who has answered. People whose role cannot decide see who can.
- **Audit log** (`audit_log`): every saved action writes an entry in its own transaction: who (a person, an agent or Opsdesk), what, when, the address and browser it came from, and for some actions what was shown or changed (a decision keeps the request and the task's result as the person saw them; rule, role and agent-policy changes keep before and after). The application's database role can add and read entries, not change or delete them. Each entry is numbered and sealed with the one before it (SHA-256).
- **Settings → Audit log** (permission `audit.read`: admins and owners): entries in the order they were sealed, newest first; filter by person, kind of action, days and words; open an entry; "Check the log" walks the chain and names the first entry that does not fit; export CSV or JSON lines (`GET /audit`, `/audit/actors`, `/audit/check`, `/audit/export`). An export is itself an entry.
- **Tests:** 1,073 pytest tests of the API (98% coverage), 62 of the connector, 296 Vitest tests, 24 Playwright tests. `just ci` passes locally. The rule engine has a table of cases with the sentence each one gives (`tests/test_approval_rules.py`). Through the engine: a voucher above the rule waits and is posted once, a yes does not cover a larger voucher, two approvers, one of two rejects, a request passed up after a day (`tests/test_approval_gate.py`). The audit tests change and delete entries as the database's owner in nine ways and `/audit/check` names the entry each time (`tests/test_audit.py`). End to end: the amount rule is lowered in Settings, the real connector's voucher is stopped by it, and after approval the decision is in the audit log and the log checks out.

### What changed for people who used the app before

- **Agents without a saved workflow no longer stop on every task.** They stop when they are about to change something outside Opsdesk and their setting or a rule asks for a person. A workflow with an approval step still stops there.
- **The rule "Leave and attendance changes" became "Changes to a spreadsheet"** and keeps the switch it had: where it was on, agents set to "Ask when a rule matches" now ask before they write to a sheet. The migration switches the email rule on, because sending always waited for a person before.
- **A notification switch in Settings now sticks in the demo company.** The seed stored the switches under other names than the API wrote, and the old ones won.

### Not verified

- **A real model at the gate.** The tests script the model. Whether a real model ends the step cleanly when a tool answers "Not done yet" is untried; the request is made either way, because the gate does not depend on what the model says next.
- **Two people in two browsers.** Two approvers are tested through the API and in the store, not end to end.
- **Large logs.** "Check the log" reads every entry of the company in one query. It was tried with hundreds of entries, not millions.

### Known limits

- **Cutting off the newest entries is not detected,** and someone who owns the database could rebuild the whole chain. Anchoring the newest seal outside the database (section 8) closes both.
- **Sign-ins are not in the log.** Clerk knows them; they arrive with Clerk's webhooks.
- **Nobody is told that a request waits,** was passed up or needs a second person, beyond the board, the header's count and the activity feed (Phase 16).
- **A change to a spreadsheet or a saved file has no amount and no party.** A yes covers that action's own words only. The approver sees the sentence ("Add 3 rows to Orders"), not the rows.
- **"New" means new to Opsdesk,** not new in the books: a vendor that has years of vouchers in Tally is new until an agent posts for it once.
- **One request per step at a time.** A step that wants to do two things that both need a person asks for the first, and for the second when it runs again.
- **The amounts of a rule are in the company's currency.** A voucher in another currency is not converted.
- **No delegation** when an approver is away, and no approval from a phone.
