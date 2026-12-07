# Phase 15: Usage metering and billing

> Status: **Proposed** · Depends on: 09 · Estimated effort: 1 week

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
