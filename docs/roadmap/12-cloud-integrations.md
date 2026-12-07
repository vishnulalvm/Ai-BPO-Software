# Phase 12: Cloud integrations (Gmail, Google Sheets, Excel, CRM)

> Status: **Proposed** · Depends on: 08 (09, 11 recommended) · Estimated effort: 1–2 weeks (one connector at a time)

## 1. Goal

Integrations listed in the UI become real: users connect accounts with OAuth, agents read and write through them, and connector events trigger workflows.

## 2. Requirements

**Functional**
- Connect / reconnect / disconnect with OAuth consent; show account, last sync, health ("needs attention").
- Gmail: trigger on new email (label/filter), read message + attachments, create drafts, send (after approval).
- Google Sheets: trigger on new row, read range, append/update rows.
- Excel (Microsoft 365): read/write workbook tables via Microsoft Graph.
- CRM: start with one (Zoho CRM is common in India; HubSpot as alternative): read/create leads, contacts, deals.

**Non-functional**
- Least-privilege scopes; tokens encrypted at rest; refresh automatically.
- Rate limits respected with backoff; webhooks verified.
- Connector failures surface as integration `attention` status + task failure with reason (already modelled in UI).

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| OAuth client | **Authlib** (httpx integration) |
| Google | Gmail API + Sheets API; push via **Gmail watch → Google Cloud Pub/Sub**; Sheets via polling or Apps Script webhook |
| Microsoft | **Microsoft Graph** (MSAL for Python), change notifications (webhooks) |
| CRM | Vendor REST APIs; consider a unified API (**Nango**, Merge) if many CRMs must be supported |
| Token storage | `integration_credentials` with envelope encryption (Phase 09 KMS setup) |

> Google restricted scopes (Gmail read) require **OAuth app verification and a security assessment (CASA)** before production. Start this process early.

## 4. Architecture

```
UI Connect → GET /integrations/{kind}/authorize → provider consent → /oauth/callback
  → exchange code → encrypt + store tokens → status=connected → SSE update
Connector interface:
  class Connector: kind, scopes, actions: dict[str, Tool], triggers: dict[str, TriggerSpec]
  health_check(), refresh()
Triggers: webhook endpoint /webhooks/{kind} (verify signature) or poller schedule
  → match agents whose trigger node uses this source → start workflow
Actions: exposed as tools to the agent runtime (Phase 09), gated by approval policy
```

## 5. Implementation steps (per connector)

1. Base `Connector` interface, credential store, OAuth flow endpoints, state/PKCE handling.
2. **Gmail** first (highest value for invoice intake): watch, history sync, attachments → Phase 11 pipeline, draft/send tools.
3. **Google Sheets**: read/append/update tools, new-row trigger.
4. **Excel / Microsoft Graph**.
5. **CRM** (choose Zoho or HubSpot with the business).
6. Integrations UI: real connect buttons, permission list from scopes, health status, disconnect (revoke token).
7. Health monitor schedule: refresh tokens, mark `attention`, notify (Phase 16).

## 6. Testing and definition of done

- Unit tests with recorded HTTP (respx / VCR).
- Sandbox accounts for each provider; manual end-to-end checklist.
- E2E (staging): email with invoice → workflow → approval → draft reply.

## 7. Dependencies and prerequisites

- Google Cloud project, Azure app registration, CRM developer account.
- Public HTTPS URL for webhooks in dev (Cloudflare Tunnel or ngrok).

## 8. Scalability and extensions

- Connector SDK so new integrations are a single module.
- Unified API provider to add dozens of SaaS tools quickly.
- WhatsApp Business as an intake channel (also Phase 16).
