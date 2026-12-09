# Phase 12: Cloud integrations (Gmail, Google Sheets, Excel, CRM)

> Status: **Done** · Depends on: 08 (09, 11 recommended) · Estimated effort: 1–2 weeks (one connector at a time)
>
> Delivered with Gmail, Google Sheets and Excel (section 9). The CRM connector was left for later by the owner's decision of 9 December 2026: it is built when it is known which CRM the customers use (section 10).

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

The sketch above is the plan. As built:

```
Settings → Integrations → POST /integrations/{id}/connect  → {url}: the provider's consent page
  (state: company, person, integration and the PKCE verifier, sealed, good for 10 minutes)
provider → GET /api/v1/oauth/callback → exchange the code → check what was granted → ask which account
  → seal the tokens in integration_credentials → status connected → event integration.connected
  → back to the app at #/settings?section=integrations&connect=<result>

A call:  tool → Gmail / Sheets / Excel client → Outside.call → Connections.token (renews under a row lock)
  401: renew once, then "needs attention" · 429 and 5xx: wait and ask again, at most 4 times
  a call that changes something is repeated only when the provider says it did nothing (429, 503)

Triggers: the worker's dispatcher calls Watcher.watch() every OPSDESK_ENGINE_WATCH_SECONDS
  for each agent with a saved workflow that starts with "New email arrives" or "New row in a sheet"
  → ask Gmail or Sheets what is new since the last look (trigger_states) → one task per email or row
  (trigger_items makes it once) → the task runs like any other
```

- **A connection is used only through its tools.** `runtime/connectors.py` gives an agent the tools of the connections among its `tools`, and tells the model in one sentence what they do. Each tool is a typed function; none takes an address or a token from the model.
- **What comes from outside is content.** An email's text, a sheet's cells and a workbook's cells go to the model in `fenced(MATERIAL, …)`. A task that an email or a row started is marked `outside`: Opsdesk's own sentence about it is the task, the email or row is material. Orders in an email do not count.
- **Changing something outside waits for a person** unless the agent works on its own (`Tool.changes_things`). No tool sends email: a message step writes a draft, and the engine sends it once, after the approval where one is needed.
- **Nothing is written twice.** A draft is kept per task and step (`message_drafts`) and sent once; rows a step added are remembered by a digest (`outside_writes`), so a step that runs again adds nothing.
- **Tokens are sealed** with `Vault` (`OPSDESK_SECRETS_KEY`), opened only for a call, returned by no endpoint and written to no log. The HTTP client's own request log is off, because addresses hold search words and spreadsheet ids.

### Decision changes (made while building)

| # | Planned | Built | Why |
| --- | --- | --- | --- |
| D1 | Authlib; MSAL for Python | The authorization-code flow with PKCE in about 150 lines over `httpx` (`modules/integrations/oauth.py`) | Two providers, one flow, four requests. Both libraries bring their own token caches and sessions, which the sealed row replaces |
| D2 | `GET /integrations/{kind}/authorize` | `POST /integrations/{id}/connect` answers with the address to open | Starting a connection is an action with a permission (`integrations.manage`) and the company's context; a link cannot carry the session token |
| D3 | Gmail watch through Google Cloud Pub/Sub; Microsoft change notifications; a webhook endpoint | The worker asks every minute (`engine/watcher.py`). No webhook endpoint exists | Push needs a public address, a Pub/Sub topic per deployment and a watch renewed every week. A minute's delay is no loss for an invoice or an order, and asking works on a laptop. Push can replace the asking later without changing what a trigger means |
| D4 | Gmail scopes not named | `gmail.readonly` and `gmail.compose` | The least that reads, drafts and sends. Nothing can be deleted or labelled |
| D5 | Sheets scope not named | `spreadsheets`. A spreadsheet is named by its link | `drive.file` would need Google's file picker in the browser; `spreadsheets` works with a link the person pastes. It cannot list or search the account's files |
| D6 | "Send (after approval)" as a tool | A message step drafts and the engine sends. A workflow's "Send right away" becomes "Send after approval" for an agent that does not work on its own | Sending is the one thing that cannot be taken back. It is not left to a model's loop |
| D7 | New row trigger "via polling or Apps Script webhook" | Asking. A row is taken once it reads the same at two looks | A person types a row cell by cell. Taking it at first sight would start work on half a row |
| D8 | Excel: "read/write workbook tables" and a trigger | Read cells, add rows (to the sheet's table when it has one, else below what the sheet holds), change cells. No trigger. Work or school accounts only | Most workbooks of a small business have no table. Microsoft does not offer the used-range and table calls to personal accounts |
| D9 | Health monitor schedule | No schedule. A connection's health is known when it is used: every call renews what it needs, and a sign-in that is lost marks the integration `attention` with the reason and tells every open window | A schedule would only make the same call earlier. Agents that wait for email or rows use their connection every minute anyway |
| D10 | Recorded HTTP (respx or VCR) | Stand-ins that answer the way the providers document: `FakeGoogle` and `FakeMicrosoft` in `tests/connections.py`, and `e2e/google.mjs` as a process for Playwright | There is no account to record from yet. A stand-in also plays what a recording cannot: a renewed token, a lost sign-in, "slow down" |
| D11 | Unified API (Nango, Merge) considered | Not used | Tokens of a company's mailbox would lie with a third party |
| D12 | One CRM in this phase | None. Listed under pending work | The owner decided on 9 December 2026 to wait until it is known which CRM the customers use. A connector for the wrong one would be thrown away |

Other rules that were settled:

- **Limits.** A search lists 20 emails; an email's text is given up to 20,000 characters; one read of a sheet or workbook gives 200 rows and says where to read on; one call writes 100 rows of 50 cells. A look takes at most 100 new emails or rows per agent, oldest first.
- **Values, not formulas.** Sheets are written `RAW`; in Excel text that begins with `=`, `+`, `-` or `@` gets the apostrophe that makes it text. Plain digits become a number; a code with a leading zero or a `+` stays text.
- **Mail sent by a machine.** An agent does not send by itself in reply to a newsletter, an auto-reply or a mailing list (`Auto-Submitted`, `Precedence`, `List-Id`): the draft waits for a person.
- **Disconnecting** revokes the token at Google, deletes it here and forgets where the agents' waiting stood, so a later connection starts with what arrives from then on. A connection that needs attention keeps its place and catches up after it is connected again. Microsoft has no address to revoke at: the tokens are deleted here.
- **Partial consent.** If the person unticks a permission the tools need, nothing is kept and the screen says so.

## 5. Implementation steps (per connector)

1. Done. `Connector`, the credential store, the OAuth endpoints, state and PKCE (migration `0010`).
2. Done. **Gmail**: search, read, attachments into the Phase 11 pipeline, drafts; the message step drafts and sends (migration `0011`); the trigger (migration `0012`).
3. Done. **Google Sheets**: read, add rows, change cells; the new-row trigger (migration `0013`).
4. Done. **Excel** through Microsoft Graph.
5. Left for later (D12). **CRM** (choose Zoho or HubSpot with the business).
6. Done. Integrations screen: Connect, Connect again, Disconnect, the account, the permissions, the reason when attention is needed, and what the server is missing when it is not registered with a provider.
7. Replaced (D9). Notifying someone about a connection that needs attention is Phase 16.

## 6. Testing and definition of done

- Connecting: the way there and back, a refused or partial consent, an expired state, a lost role, renewal under two callers at once, a lost sign-in.
- Calls: renewal on 401, waiting on 429 and 5xx, changes not made twice.
- Each tool against the stand-in, including what it says when something cannot be found, and that writing waits for a person.
- The message step: draft, approval, sent once; an agent that works on its own; mail from a machine.
- Triggers: only what is new, once each, a backlog in parts, a filter, a half-typed row, a connection that is lost and comes back.
- E2E: **a company connects Gmail through the consent page, an email arrives, the agent's reply waits for approval and is sent in the same thread** (`e2e/connections.spec.ts`).
- Open: a manual check against a real Google and a real Microsoft account (section 9, "Not verified").

## 7. Dependencies and prerequisites

- Google Cloud project, Azure app registration, CRM developer account.
- No public address is needed (D3).

## 8. Scalability and extensions

- Connector SDK so new integrations are a single module.
- Unified API provider to add dozens of SaaS tools quickly.
- WhatsApp Business as an intake channel (also Phase 16).

## 9. Outcome (as delivered)

### What exists

- **Tables** (migrations `0010` to `0013`): `integration_credentials`, `message_drafts`, `trigger_states`, `trigger_items`, `outside_writes`. All have row-level security.
- **API:** `GET /integrations` (with `connectable`, `setup`, `account`, `permissions`, `note`), `POST /integrations/{id}/connect`, `POST /integrations/{id}/disconnect`, `GET /oauth/callback`.
- **Connectors** (`modules/integrations`): `oauth.py`, `connectors.py` (what each kind asks for), `service.py` (`Connections`), `calls.py` (`Outside`), and one client per system: `gmail.py`, `sheets.py`, `excel.py`.
- **Tools** (`runtime`): Gmail `search_mail`, `read_mail`, `save_mail_attachment`, `draft_mail`; Sheets `read_sheet`, `append_rows`, `update_cells`; Excel `find_workbooks`, `read_workbook`, `append_workbook_rows`, `update_workbook_cells`. In chat only the reading ones.
- **Engine:** the message step drafts in Gmail and sends after approval; `engine/watcher.py` turns new email and new rows into tasks.
- **Web app:** Settings → Integrations connects and disconnects and shows the account, the permissions and the reason for "Needs attention"; other windows follow. The builder says under a trigger and under a message's way of sending what each choice does, and which ones do nothing yet.
- **Settings:** `OPSDESK_GOOGLE_CLIENT_ID`, `OPSDESK_GOOGLE_CLIENT_SECRET`, `OPSDESK_MICROSOFT_CLIENT_ID`, `OPSDESK_MICROSOFT_CLIENT_SECRET`, `OPSDESK_MICROSOFT_TENANT`, `OPSDESK_INTEGRATION_TIMEOUT_SECONDS`, `OPSDESK_ENGINE_WATCH_SECONDS`, `OPSDESK_INTEGRATION_BASE_URLS` (tests). `OPSDESK_APP_URL` and `OPSDESK_SECRETS_KEY` are needed too.
- **Tests:** 956 pytest tests (98% coverage), 276 Vitest tests, 23 Playwright tests. `just ci` passes locally.

### Not verified

Nothing in this phase has met the real services. There is no Google Cloud client and no Microsoft app registration yet, so every test runs against a stand-in written from the providers' documentation.

- **Google's consent page, Gmail and Sheets.** The first real connection is the test. Things a stand-in cannot show: what Google's consent page looks like with these scopes, how fast new mail appears in a search, quota under load.
- **Microsoft's sign-in and Graph's Excel calls.** The calls were checked against Microsoft's documentation, not against an account. Workbook calls are known to be slow on a file that was not opened recently.
- **Google's review.** Reading Gmail is a restricted scope: before people outside a test list can connect, Google asks for app verification and a security assessment (CASA). This takes weeks and should start as soon as the Google Cloud project exists.
- **A real model with these tools.** No eval case uses a connection.

### Known limits

- **A minute, not a moment.** New email and rows are seen at the next look.
- **A long backlog.** A look lists 1,000 emails at most; with more than that waiting, the oldest are not taken.
- **Rows are followed at the end of a tab.** A row put in the middle is not seen. A row deleted and another added within the same minute can be missed.
- **An added row can repeat** if the worker stops between adding it and writing down that it did. Changing a cell again writes a second line in the task's log.
- **Excel:** no trigger; a sheet with several tables takes no added rows; only the account's own files, not files shared with it.
- **Sheets:** an agent cannot find a spreadsheet by name; it needs the link.
- **The demo company** still shows Tally, the shared folder and the CRM as connected or needing attention. They are labels (Phase 13, and the CRM below).
- **A company created before this phase** has no Excel entry to connect; new companies and the demo company have one.

## 10. Left for later: the CRM

Not started, by the owner's decision (D12). The choice is the business's: Zoho CRM (common among Indian small businesses, India data centre, OAuth 2 with a data-centre address per account) or HubSpot (simpler API, free tier). The connector would follow the others: a `Connector` entry, a client over `Outside.call`, tools to find and read leads, contacts and deals and to create them (creating waits for a person), and no trigger at first. It needs a developer account at the vendor.
