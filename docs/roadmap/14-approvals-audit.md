# Phase 14: Approvals engine and audit log

> Status: **Proposed** · Depends on: 08 · Estimated effort: 4–5 days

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
