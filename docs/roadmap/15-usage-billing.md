# Phase 15: Usage metering and billing

> Status: **Done** (10 December 2026; nothing is charged yet: payments, prices and invoices were left for later on the owner's decision) · Depends on: 09 · Estimated effort: 1 week

## 1. Goal

Accurately meter what agents do, show it to customers, enforce plan limits, and charge for it in both billing modes (platform-managed keys and BYOK).

## 2. Requirements

**Functional**
- Meter per company / agent / task / step: actions, LLM tokens in/out, model, cost, connector calls.
- Usage screen: current period, per-agent breakdown, limit progress (UI already shows `UsageRecord`).
- Plans: free trial, monthly tiers with included actions, overage pricing.
- Managed mode: bill actions + model cost margin. BYOK mode: platform fee only; LLM cost shown for visibility.
- Soft limit warnings (80%, 100%); hard stop or pay-as-you-go by plan.
- Invoices with GST for Indian customers.

**Non-functional**
- Metering never blocks task execution (async, at-least-once with dedupe).
- Reconcilable: usage totals match provider invoices within tolerance.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Raw meter | `usage_records` table (append-only), written by activities with idempotency key |
| Aggregation | Daily rollups (materialized view or scheduled job) |
| Billing provider | **Stripe Billing** (usage-based meters, India supported) or **Razorpay Subscriptions** for INR/UPI-first customers. Decide with business; both can be abstracted behind `BillingProvider` |
| Pricing table | `model_prices` (per model, per 1M tokens, effective dates) |
| Optional metering platform | Lago / OpenMeter (open source) if pricing becomes complex |

## 4. Architecture

```
LLM call / connector call → UsageMeter.record(event, idempotency_key) → usage_records
Nightly + on-demand rollup → usage_daily
Billing sync job → provider meter events (managed/BYOK fee)
Limit check (Redis counter per company per period) → before starting a task / LLM call
Webhooks from provider → subscriptions table → plan + status → feature gating
```

### Decision changes (made while building)

The owner decided two things when the phase began (10 December 2026): **payments are left for later**, and **who may create a company stays open**. Everything about charging follows from the first.

| Planned | Built | Why |
| --- | --- | --- |
| Stripe Billing or Razorpay Subscriptions: customers, checkout, portal, webhooks, a `subscriptions` table, feature gating | Not built | The owner's decision. Stripe has taken new Indian accounts by invitation only since May 2024, so the likely choice is Razorpay; it is built when the owner has an account |
| Plans: free trial, monthly tiers with included actions, overage pricing | A plan per company: a name, the actions a month includes (or no limit), and whether agents stop or go on when they are used up. Three columns of `company_settings`, set by Opsdesk with `just plan`. No trial, no tiers, no prices | A table of plans is worth having when plans have prices and customers choose between them. Until then a plan is an agreement between Opsdesk and one company, and the limit is the only part the software must act on |
| Managed mode bills actions and a margin on model cost; BYOK bills a platform fee | Nothing is billed. Both modes count actions against the plan. The cost of the model calls is shown at the providers' list prices, and the part made on the company's own keys is named as paid to the providers directly | No payment provider |
| Invoices with GST | Not built | They belong to the payment provider and need the GST registration |
| `UsageMeter.record(event, idempotency_key)` called for every model call and connector call | One `usage_records` row per doing of a step, written when the step is over (`ModelRouter.settle`): kind of work, agent, task, step, model, whose account, calls, tokens, cost, and how often each connection was used. Every single model call was already a `model_calls` row since Phase 09 | An action is a step, not a call: a step that needs four calls is one action. The row per call exists already, with the tokens as the provider bills them |
| Idempotency key on the raw meter | The engine names each doing of a step (the workflow run and the activity). A step it begins again after a crash has the same name: its row counts no second action, and carries what the second try used. The table is still only added to | The tokens of a try that was lost were bought all the same. Counting them and not a second action keeps both numbers true, and nothing in the table is ever rewritten |
| Daily rollups (`usage_daily`, a materialized view or a nightly job) | None. A month is summed from `usage_records` through its index on company and time | A company makes thousands of rows a month, not millions. A second table could disagree with the first; section 8 says when it is needed |
| `model_prices` table with effective dates | Prices stay in `runtime/registry.py`, where the model ids are. A price that changes from a day on is an entry in `LATER`, and a call is priced by the day it was made | The prices are read on every call and change a few times a year, with the code that names the models. A table would need a screen or a migration for each change |
| Limit check with a Redis counter per company and period | The count is the same sum as the usage screen's, read before a step asks for its key | One query on an index per step, next to a model call that takes seconds. No Redis to run, and the limit cannot disagree with what the company is shown |
| The limit is checked before a task starts | It is checked before each step and each chat answer | A task that started under the limit could otherwise run for hours above it; a task that stops at a step says why and is retried where it stopped |
| Warnings through notifications | A line in the activity feed at 80% and at 100%, once each a month, a notice on the usage screen, and a notice on every page when agents are stopped | Email and WhatsApp are Phase 16 |
| Billing sync job, provider meter events | Not built | No payment provider |
| Reconciliation report | `GET /usage/export`: the month's model calls as CSV, per day, model and account, with the four token counts the providers bill by and the cost in dollars | It is laid beside the provider's own usage export by hand. Nothing compares the two automatically yet |
| (not in the plan) | One company gets at most two of a worker's four model calls at a time; at most eight chat answers are written for a company at once (429) | Both were left open by Phases 09 and 10 for this phase: one busy company held up the rest, and nothing limited answers that each cost a model call |
| Decide who may create a company | Unchanged: anyone who signs in can, and the company starts with no limit | The owner's decision. Needed before a public launch |

## 5. Implementation steps

1. Metering helper used by agent runtime and connectors; model price table.
2. Rollups and `/usage` API replacing the seed `UsageRecord`.
3. Plans/subscriptions tables; feature gating dependency.
4. Billing provider integration: customer creation, checkout, customer portal, webhooks (signature verified, idempotent).
5. Limits: Redis counters, warnings via notifications (Phase 16), enforcement.
6. Settings → Billing UI: plan, payment method (provider-hosted), invoices, mode switch (BYOK/managed).

## 6. Testing and definition of done

- Unit: cost calculations, idempotent metering, limit thresholds.
- Provider test mode end-to-end: subscribe, use, see meter events, invoice preview.
- Reconciliation report comparing metered tokens vs provider usage export.

## 7. Dependencies and prerequisites

- Phase 09 (LLM usage), Phase 16 (warnings).
- Stripe/Razorpay account, GST registration details for invoices.

## 8. Scalability and extensions

- Move raw events to ClickHouse/BigQuery when volume is high.
- Per-department budgets and chargeback reports.
- Annual contracts, credits, reseller/partner billing.

## 9. Outcome (as delivered)

### What exists

- **Counting** (`usage_records`, migration `0016`): one row per doing of a step that called a model and per chat answer, written when it is over: the kind of work, agent, task, step, model, whose account (Opsdesk's or the company's own key), how many calls it took, tokens in and out, the cost in paise at the provider's list price, and how often the step used each connection (`{"gmail": 3}`). A step that needed four calls is one action. The engine names each doing of a step; one it begins again after a crash gets a second row that counts no action and carries what the new try used. The application can add rows, not change them. A failure to write the row is logged and never fails the step.
- **Prices by date** (`runtime/registry.py`): a price that changes from a day on is an entry in `LATER`; a call is priced by the day it was made.
- **Plans:** `company_settings` holds the plan's name, the actions a month includes (or none: no limit) and whether agents stop or go on when they are used up. `just plan` lists every company with its plan and this month's use; `just plan northstar --actions 2000 --at-limit stop --name Starter` sets one, and the company reads "Opsdesk changed the company's plan to …" in its activity feed and audit log. No endpoint changes a plan. A new company is on "Pilot" with no limit; the demo company is on "Growth" with 10,000 actions and goes on above them.
- **Limits** (`modules/usage/limits.py`): the month is the calendar month in the company's time zone. Before a step or a chat answer asks for its provider key, the month's actions are summed; when the plan stops and they are used up, the task fails at that step with "This month's 2,000 agent actions are used up. Agents work again from 1 January, or when Opsdesk raises the plan. Then retry the task.", and a chat answer fails with the same reason. Retried after the plan is raised or the month has turned, the task goes on where it stopped.
- **Warnings:** once at 80% and once at 100% of a month, a warning line in the activity feed, written in the transaction of the record that passed the mark (`usage_notices` makes it once, however many steps end together). The topic `usage.noticed` makes every open window read its usage again.
- **Fair shares:** one company gets at most two of a worker's four model calls at a time (`OPSDESK_AI_COMPANY_CONCURRENT`); at most eight chat answers are written for a company at once, and more are refused with 429 and "Your agents are writing 8 answers right now. Wait until one is finished, then send again." (`OPSDESK_CHAT_ANSWERS_AT_ONCE`).
- **API:** `GET /usage?month=2026-12` gives the plan, actions used and included, whether agents are stopped, tokens, cost, the part of the cost on the company's own keys, the months that have usage, and the month by agent, by day, by model (from `model_calls`, with failed tries) and by connection. `GET /usage/export?month=…` (permission `billing.manage`: owners) is the month's model calls as CSV, a line per day, model and account, with input, cache-read, cache-write and output tokens and the cost in dollars.
- **Settings → Usage and billing:** a month picker; actions used against the plan with a bar that turns amber from 80%; the plan in a sentence; the cost of the AI models, and how much of it was on the company's own keys; actions per day as a column chart that is read with the pointer or the arrow keys, with a table of the same numbers; tables by agent, by AI model and by connection; the download for owners. The running month is read again every 30 seconds while it is on screen. The billing-mode choice is below it, unchanged.
- **A notice on every page** while the plan has stopped the agents, with the day they work again and a link to the usage screen.
- **Demo data:** the demo company's sample month is spread over the days of the month so far and marked as a summary (`kind = summary`): it has agents and costs but no model calls behind it.
- **Tests:** 1,108 pytest tests of the API (98% coverage), 62 of the connector, 311 Vitest tests, 25 Playwright tests. `just ci` passes locally. The usage tests (`tests/test_usage.py`) cover the cost of a call before and after a price change, a step done twice counted once, the thresholds and that each is told once when several steps end together, a task that fails at the limit and finishes after the plan is raised, a chat answer at the limit, both caps, the month read by name across a time-zone boundary, the export's lines and the plan command. The end-to-end test puts the demo company on a used-up plan with the real command, sees the notice arrive without a reload and a task fail with the reason, raises the plan, retries the task and finds its actions in the month.

### What changed for people who used the app before

- **The usage screen shows the server's own count**, read when it is opened. Before, it showed the number the page was loaded with.
- **"Platform-managed" no longer says that usage is "billed per action".** Nothing is billed.
- **A company's monthly limit can now stop its agents**, but only when Opsdesk sets its plan to stop. The demo company and every existing company go on above their limit, as before.
- **More than eight chat answers at once for one company are refused.** A message to nine agents at once is not sent; the person is told to wait.
- **A fault found on the way:** the plan command, started as a program of its own, could not write its line to the feed. The end-to-end test found it before anyone used it.

### Not verified

- **Against a real provider's bill.** The cost is the token counts the provider's SDK reports times the list prices in the registry. Nobody has laid a month's export beside Anthropic's, OpenAI's or Google's own usage page. Discounts, batch prices and a provider's rounding are not modelled.
- **A real model at the limit.** The tests script the model; the stop happens before the model is asked, so it does not depend on it.
- **Load.** The limit is a sum over the month's rows before every step. It runs on an index and was tried with the few hundred rows of the tests and the demo company, not with a large table.
- **A month's turn on a running system.** The boundary is tested with dates in the tests; nobody has watched agents start again at midnight on the 1st.

### Known limits

- **Nothing is charged.** No payment provider, no prices for plans, no trial that ends, no overage, no invoices or GST. A plan is changed by hand with a command.
- **The rupee cost is an estimate:** one fixed rate (`OPSDESK_AI_USD_INR`, 90) for every day, and list prices. It is shown as an estimate.
- **The limit is checked when a step begins.** Steps that are under way when the last action is used finish, so a month can end a few actions above its limit. Two steps that end at the same moment just below a mark are told at the next step.
- **Usage of a step whose worker stops before the step ends is not in the month's actions.** Its calls are in `model_calls`, and so in the model table and the export.
- **Only work with a model is an action.** A step that calls no model (a connection that is not set up, a notification step that says "Not run") counts nothing; reads and writes through a connection are counted per step but have no limit of their own.
- **Limits are per company only:** none per agent, department or person, and no storage quota.
- **The share of model calls is per worker process.** With several workers a company gets two calls in each.
- **The warnings are on screen only** (activity feed, usage screen, the notice). Email and WhatsApp are Phase 16.
- **The notice follows events.** A window left open over the turn of the month shows the stop until it is reloaded or the company is told something about its usage.
- **Past months show today's plan.** The plan a company was on in an earlier month is not kept; the audit log has each change.
- **Who may create a company is still open:** anyone who signs in can, and the new company has no limit.

