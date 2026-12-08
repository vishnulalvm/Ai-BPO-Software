# Phase 17: Observability and security hardening

> Status: **Proposed** · Depends on: 02 (continuous from then on) · Estimated effort: 1 week dedicated + ongoing

## 1. Goal

We can see what the system is doing, find and fix problems fast, and the platform meets the security baseline expected of software that touches customers' finances and email.

## 2. Requirements

**Observability**
- Structured logs with request id, company id, task id, trace id.
- Distributed tracing across browser → API → Temporal → activities → LLM/connectors.
- Metrics: request latency/error rate, workflow durations, queue backlog, LLM latency/cost, connector failures.
- Error tracking with alerts, frontend and backend.

**Security**
- OWASP ASVS Level 2 as target; OWASP Top 10 for LLM applications for agent features.
- Rate limiting, input validation, secure headers, CSP.
- Secrets management, encryption at rest and in transit, key rotation.
- Dependency and container vulnerability scanning; SAST in CI.
- Backups and tested restore; incident response runbook.
- Privacy: India **DPDP Act 2023** obligations (consent, purpose limitation, data principal rights, breach notification); data processing agreement template.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Instrumentation | **OpenTelemetry** (FastAPI, SQLAlchemy, httpx, Temporal interceptors, browser SDK) |
| Backend for traces/metrics/logs | **Grafana Cloud** (free tier; Tempo, Loki, Prometheus) or Honeycomb/Datadog |
| Errors | **Sentry** (React + Python) |
| LLM tracing | The `model_calls` table (Phase 09, D2: prompts stay in the company's own rows). An export to Langfuse or OpenTelemetry is optional |
| Uptime | Better Stack / UptimeRobot |
| Rate limiting | Redis-based limiter (`limits` / `slowapi`) per user, company, IP |
| Scanning | GitHub Dependabot, **CodeQL**, `pip-audit`, `pnpm audit`, **Trivy** for images, **gitleaks** for secrets |
| Headers | CSP, HSTS, `X-Content-Type-Options`, frame-ancestors via middleware / CDN |

## 4. Architecture

```
apps/* ──OTLP──▶ OpenTelemetry Collector ──▶ Grafana Cloud (traces, metrics, logs)
apps/* ──▶ Sentry (errors, releases, source maps)
Worker LLM calls ──▶ model_calls (PostgreSQL)
Alerts: SLO burn rate (API 99.9% availability, p95 < 500 ms), workflow failure spikes, DLQ size
```

## 5. Implementation steps

1. OTel SDK in API and worker; propagate trace context into Temporal workflows and activities.
2. Browser tracing + Sentry with source maps uploaded in CI.
3. Dashboards: API, workflows, LLM, connectors, tenants.
4. Alerts and on-call channel.
5. Security middleware: headers, CSP (tested with report-only first), rate limits, request size limits.
6. CI security jobs: CodeQL, gitleaks, pip-audit, pnpm audit, Trivy.
7. Threat model document for agents (prompt injection, data exfiltration via tools, over-permissioned connectors) and mitigations.
8. Backup policy (PITR on managed Postgres), quarterly restore drill.
9. Privacy: data inventory, retention settings, export/delete user data endpoints.
10. External penetration test before first paying customer.

## 6. Testing and definition of done

- A single request is visible end-to-end in one trace.
- Deliberate error appears in Sentry with release and user context (no PII beyond ids).
- Security CI jobs required on PRs.
- Restore drill documented with timing.

## 7. Dependencies and prerequisites

- Accounts: Sentry, Grafana Cloud.

## 8. Scalability and extensions

- SOC 2 / ISO 27001 programme (Vanta, Drata) when selling to larger companies.
- Customer-facing status page and audit log export (Phase 14).
- Per-tenant SLO dashboards for enterprise customers.
