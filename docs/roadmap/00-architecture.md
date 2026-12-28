# Phase 00: Architecture overview and decisions

> Status: **Proposed**. This document is the map for every other phase. Read it first.

## 1. Goal

Turn the Opsdesk frontend prototype into a production system where AI agents really run business workflows (accounts, sales, support, inventory) for Indian SMBs, with people approving risky actions. Each phase below is small, independently testable and shippable.

## 2. Where we start

| Area | Today |
| --- | --- |
| Frontend | React 19, TypeScript (strict), Vite 8, Tailwind 4, Zustand (persisted to `localStorage`), React Flow builder, dnd-kit, hash router |
| Screens | Chat, Board, Agents, Agent Builder, Settings |
| Data | Seed files in `src/data/*`. Agents never run; approvals and integrations are local flags |
| Contract | `src/types.ts` (Company, Agent, Workflow, Task, Approval, Integration, Chat, Settings, UsageRecord) |
| Seam | `src/store/useStore.ts`: every action maps to one future endpoint |
| Quality | No tests, no lint, no CI. README partly stale |

## 3. Target architecture

```
          Browser / Tauri desktop shell
                      |
           React frontend (apps/web)
     TanStack Query  ·  SSE live channel
                      |  HTTPS (JWT)
              FastAPI API (apps/api) ─────── OIDC provider (Auth0 / Clerk)
         /        |          |        \
  PostgreSQL   Redis     Object store   Temporal server
  (RLS per    (cache,    (S3 / R2,       |
   tenant,    limits;    local disk     Temporal worker (apps/api, own process)
   events)    not yet)   in dev)         |  activities
                                         ├─ Agent runtime (own loop) ── Claude / OpenAI / Gemini
                                         ├─ Cloud connectors (Gmail, Sheets, Excel, CRM)
                                         └─ Connector gateway ⇄ Local connector (apps/connector)
                                                                   on customer LAN: Tally, folders, ERP
```

## 4. Key decisions (ADR summary)

| # | Decision | Choice | Why | Alternatives rejected |
| --- | --- | --- | --- | --- |
| D1 | Backend language | **Python 3.12+** | Best ecosystem for LLM agents, document parsing, Temporal Python SDK | TypeScript/NestJS (shared types, weaker AI tooling) |
| D2 | API framework | **FastAPI** + Pydantic v2 | Async, OpenAPI generated for free, most adopted modern Python API framework | Django REST (heavier), Litestar (smaller community) |
| D3 | Database | **PostgreSQL 15+** (15 installed locally; managed 16/17 in prod is compatible) | JSONB for workflow graphs, row-level security for tenants, LISTEN/NOTIFY | MySQL, MongoDB |
| D4 | ORM / migrations | **SQLAlchemy 2.0 (async)** + **Alembic** | Industry standard, typed, mature | SQLModel (thin layer, less control), Tortoise |
| D5 | Durable execution | **Temporal** | Retries, timers, human-in-the-loop waits, pause/resume as signals. Matches the task model exactly | Celery (no durable state), Prefect/Airflow (batch-oriented), Inngest (hosted-first) |
| D6 | Agent reasoning | The providers' **official SDKs** behind one interface of ours, and our own loop, inside Temporal activities (changed in Phase 09, D1; was LangGraph) | A step is one question with a few lookups. The providers differ where a wrapper hides it: thinking, refusals, caching, guaranteed shapes | LangGraph and LangChain clients (a framework for a loop of 30 lines), LiteLLM, CrewAI |
| D7 | Frontend server state | **TanStack Query** + generated client (`openapi-typescript` + `openapi-fetch`) | Caching, optimistic updates, retries; types cannot drift from backend | RTK Query, SWR |
| D8 | Client state | **Zustand** kept for UI-only state | Already in place | — |
| D9 | Live updates | **Server-Sent Events**, fanned out between API processes by PostgreSQL `LISTEN/NOTIFY` (Phase 07, D1) | One-way server→client is all we need; works through proxies; simple; no extra service | WebSockets (bidirectional not needed yet), Redis Pub/Sub (one more service to run) |
| D10 | Auth | **Managed OIDC** (Auth0 or Clerk), backend validates JWT via JWKS | No password handling, SSO later, zero RAM locally | Keycloak (heavy to self-host on 8 GB), hand-rolled auth |
| D11 | Tenancy | Shared DB, `company_id` on every row + **Postgres RLS** | Cheapest to run, strong isolation | DB-per-tenant (ops heavy early) |
| D12 | Monorepo | **pnpm workspaces** (JS) + **uv workspace** (Python), **just** as task runner | Fast, disk-efficient, de-facto standard | Nx (heavy), separate repos (contract drift) |
| D13 | Hosting region | India (AWS `ap-south-1` / GCP `asia-south1`) | Customers are Indian; DPDP Act 2023 data expectations; latency | — |

Every phase doc can amend these with a short "Decision change" note.

## 5. Repository layout (after Phase 01)

```
/
├─ apps/
│  ├─ web/          React frontend (current src/ moves here)
│  ├─ api/          FastAPI service, and the Temporal worker (`opsdesk_api.engine`, a second process: Phase 08, D1)
│  └─ connector/    Local connector for Tally / folders (Phase 13)
├─ packages/
│  └─ contracts/    Generated TypeScript API types (from OpenAPI)
├─ docs/roadmap/    These documents
├─ infra/           deploy manifests (Dockerfiles added in Phase 18)
├─ justfile         Cross-language commands (just dev, just test, just lint)
└─ .github/workflows/
```

## 6. Development environment budget (8 GB RAM, M2)

Measured on 2026-12-05: 49 GB disk free, 8 GB RAM, ~3 GB swap in use. Disk is fine; RAM is the constraint. **Do not move the project to an external drive.**

| Process | Approx. RAM | How to run lean |
| --- | --- | --- |
| Vite dev server | 200–400 MB | — |
| FastAPI (uvicorn --reload) | 150 MB | — |
| Temporal worker | 200 MB | — |
| PostgreSQL | 100–200 MB | Homebrew `postgresql@15` (already installed), not Docker |
| Redis | 20 MB | Homebrew. Not installed yet: nothing uses it (the plan limits of Phase 15 are a sum in PostgreSQL); the rate limits of Phase 17 may |
| Temporal dev server | 150 MB | `temporal server start-dev` (single binary, SQLite) |
| Browser + IDE | 2–3 GB | Close unused tabs |
| **Total** | ~4 GB | Leaves headroom |

LLMs are called via API; no local models.

**No Docker on the development machine.** Every service runs natively (Homebrew / single binaries). Docker Desktop would cost ~2 GB RAM and 10–60 GB disk. Container images are built in GitHub Actions (CI already has Docker), including testcontainers-based tests. If local containers are ever needed, use OrbStack (lighter than Docker Desktop).

Disk budget for Phases 01–17 without Docker: ~3–4 GB (web deps ~400 MB, Playwright Chromium ~300 MB, Python deps ~1 GB, Temporal CLI ~150 MB, caches ~1 GB). Phase 19 adds Rust (2–5 GB).

## 7. Phase index and order

| Phase | Document | Depends on | Delivers | Status |
| --- | --- | --- | --- | --- |
| 01 | [Repo foundation](01-repo-foundation.md) | — | Monorepo, lint, tests, CI | ✅ Done |
| 02 | [Backend skeleton](02-backend-skeleton.md) | 01 | Running FastAPI with health checks | ✅ Done |
| 03 | [Database and data model](03-database.md) | 02 | Schema + migrations + seed | ✅ Done |
| 04 | [Auth and tenancy](04-auth-tenancy.md) | 03 | Login, roles, RLS | In progress |
| 05 | [API contract and reads](05-api-contract-reads.md) | 04 | Frontend reads from API | ✅ Done |
| 06 | [Mutations](06-mutations.md) | 05 | All actions persist server-side | ✅ Done |
| 07 | [Real-time updates](07-realtime.md) | 06 | Live board/drawer via SSE | ✅ Done |
| 08 | [Workflow engine](08-workflow-engine.md) | 06, 07 | Builder graphs run in Temporal | Done |
| 09 | [Agent runtime](09-agent-runtime.md) | 08 | LLM-powered steps | Done |
| 10 | [Chat](10-chat.md) | 09 | Real agent conversations | Done |
| 11 | [Files and documents](11-files-documents.md) | 06 | Uploads, extraction | Done |
| 12 | [Cloud integrations](12-cloud-integrations.md) | 08 | Gmail, Sheets, Excel (the CRM is left for later) | Done |
| 13 | [Local connector](13-local-connector.md) | 08 | Tally, local folders | Done (no ERP adapter, Windows service, signing or updates; not tried with a real Tally) |
| 14 | [Approvals and audit](14-approvals-audit.md) | 08 | Rule engine, audit log | Done (no approve or reject links by email or WhatsApp; sign-ins are not in the log) |
| 15 | [Usage and billing](15-usage-billing.md) | 09 | Metering, plans and limits | Done (nothing is charged: no payment provider, prices or invoices yet) |
| 16 | [Notifications](16-notifications.md) | 07 | In-app, email (WhatsApp is left for later) | Done |
| 17 | [Observability and security](17-observability-security.md) | 02+ (continuous) | Tracing, errors, hardening | Proposed |
| 18 | [Deployment](18-deployment.md) | 04+ | Staging and production | Proposed |
| 19 | [Desktop shell](19-desktop-shell.md) | 05+ | Tauri app (optional) | In progress |
| 20 | [Context and knowledge](../next-implementation-docs/20-context-management-and-knowledge-graph.md) | 09, 10, 15 | Notes the company's people write or approve, given to its agents | Done (plain notes: no knowledge graph, embeddings or Graphify; not tried with a real model) |
| 21 | [Agent factory](../next-implementation-docs/21-conversational-agent-factory.md) | 20 | A team designer in chat proposes agents; a person changes and creates them | Done (no dry-run, no operating-model tables; not tried with a real model) |
| 22 | [Agent actions and chat drawer](../next-implementation-docs/22-agent-task-actions-and-chat-drawer.md) | 10 | "Chat with agent" in the agents' menus and on a task, and a chat beside the work that can be about that task | Done (no agent-scoped chats; not looked at on a phone; not tried with a real model) |
| 23 | [Agent feedback](../next-implementation-docs/23-agent-feedback-and-controlled-product-evolution.md) | 14, 17, 18, 20 | Agents report what should change, and a person accepts or rejects it; accepting can change an agent's description | Done (the company's own path, and `just feedback` for whoever builds Opsdesk: no coding agent, no releases; not tried with a real model) |
| 24 | [MCP for each agent](../next-implementation-docs/24-agent-specific-mcp-servers.md) | 04, 09, 14, 17 | Other AI programs call an agent | Proposed |
| 25 | [Mobile app](../next-implementation-docs/25-mobile-monitoring-app.md) | 04, 07, 14, 16 | Watching and approving on a phone | Proposed |
| 26 | [Voice and WhatsApp](../next-implementation-docs/26-voice-and-whatsapp-escalation.md) | 14, 16 | Calls and WhatsApp for approvals | Proposed |
| 27 | [Agent hierarchy](../next-implementation-docs/27-agent-hierarchy.md) | 08, 09, 14, 15 | Optional levels for agents: a lead or manager splits a task among the agents below it, says who waits for whom, and checks their reports | In progress |
| 28 | [Files that agents create](../next-implementation-docs/28-agent-documents.md) | 09, 10, 11, 12, 14, 27 | Agents create Excel, PDF, Word and text files, people open every file in a viewer, and an email can carry a created file | In progress |
| 29 | [Software projects](../next-implementation-docs/29-software-projects.md) | 08, 09, 11, 13, 14, 15, 27, 28 | Agents design, write, test and review software with Claude Code on the company's own computer, and leave a Git branch for a person to merge | Proposed |
| 30 | [Flows](../next-implementation-docs/30-flows.md) | 08, 09, 14, 27 | A named order of stages across agents, seen on one screen; work can go back; a step that could not be done stops the task | In progress, and hidden on the owner's decision of 27 December 2026: agents work together through the hierarchy, Phase 27 (all 4 parts are built: steps must be done, 3 corrections at most, what was put outside is corrected; flows with a person who looks between stages and an agent that checks the work and sends it back; a flow starts by itself or repeats; not tried yet with a real model or a real mailbox) |
| 31 | [Any app, and the internet](../next-implementation-docs/30-any-company-plan.md) | 09, 12, 14, 15 | Agents use any MCP server, tool by tool, wait for long results, and search the internet | In progress (MCP servers, skills, and files that stay with an agent are built, with the agent settings dialog; no waiting for long results, no internet search) |
| 32 | [Files and folders](../next-implementation-docs/30-any-company-plan.md) | 11, 13, 28 | Video, audio and zip files; subfolders and changes; folders for each agent; more than one computer | Proposed |
| 33 | [Not only back office](../next-implementation-docs/30-any-company-plan.md) | 21, 30 | Neutral words, the company's currency, more kinds of approval, ready-made teams | Proposed |

Phases 20 to 26 were proposed on 11 December 2026 by someone who did not have the code. Their documents are in `docs/next-implementation-docs/`. Each is read against the code before it is built, and its "Decision changes" section says what was built differently and why. The owner decided to build 20 to 22 first, before 17 and 18.

Phases 11–17 can be reordered by business priority once 08 is done. Phase 17 practices (logging, error handling) apply from Phase 02 onward.

### Pending work (12 December 2026)

Work that finished phases left open, and who it waits for. Each phase doc has the detail in its Outcome section. Update this list when an item closes.

**Waiting for the owner**

| What | Why it is blocked | Where |
| --- | --- | --- |
| Create the Clerk application, add its keys, add the three session-token claims | Needs a Clerk account. Until then sign-in has never run against Clerk, and Phase 04 stays In progress | [04](04-auth-tenancy.md), section 9 |
| Look at the first run of the CI workflow on GitHub (the repository's Actions tab), and say what failed | `main` was moved up to `company-deletion` and pushed on 12 December 2026, on the owner's decision: a fast-forward over every phase branch, with no pull requests. `main` and `company-deletion` are on GitHub; of the phase branches only `phase-01-repo-foundation` is, the others are on the development computer (`phase-19-desktop-shell` is on `phase-16-notifications`, then `phase-20-context-memory` to `phase-23-agent-feedback`: Phases 17 and 18 come later). The CI workflow runs on a push to `main` and had never run before; its result cannot be read from the development computer, where `gh` is not signed in. The repository was public when this was last checked (11 December 2026) | `CLAUDE.md`, Current |
| Run the "Desktop app" workflow on GitHub (the code is there since 12 December 2026; the workflow starts by hand or on a `desktop-v*` tag), and install what it builds on a Mac and on Windows 11. Before the first installer goes to anyone, confirm the app's identifier (`com.opsdesk.desktop`) | The Mac app was built on the development computer on 26 December 2026 and starts; the Windows app has never been built. Phase 19 stays In progress until section 9's list is checked on both systems | [19](19-desktop-shell.md), section 9 |
| An Apple Developer ID and a Windows code-signing certificate, when the desktop app goes to customers | Without them macOS and Windows warn before they run it, and it cannot update itself safely. Left out of Phase 19 on the owner's decision | [19](19-desktop-shell.md), decision changes |
| Provide a Windows computer (or virtual machine) with Tally Prime; the educational version is free | The pilot of Phase 13 needs it: build the connector with the "Connector for Windows" workflow, pair it, and post an approved invoice once. Tally does not run on the development machine | [13](13-local-connector.md), sections 6 and 9 |
| Buy a code-signing certificate for Windows | Without one Windows warns before it runs the connector, and an installer and updates cannot be trusted | [13](13-local-connector.md), section 7 |
| Choose the CRM (Zoho or HubSpot) when it is known which one the customers use | The CRM connector was left out of Phase 12 on the owner's decision; it is built once the CRM is named | [12](12-cloud-integrations.md), section 10 |
| Create a Google Cloud OAuth client and a Microsoft app registration, add their ids and secrets to `apps/api/.env`, then connect a real mailbox, a spreadsheet and a workbook | Without them the Integrations screen says the server is not registered. Start Google's review for the Gmail scopes as soon as the project exists: it takes weeks | [12](12-cloud-integrations.md), Not verified; `apps/api/.env.example` |
| Run a task and a chat with the real model: `just up`, create your company and an agent, then try both, with and without a file. Then write two or three notes under Settings → Knowledge, give an agent a task they matter for, and tell an agent in chat to remember something. Then ask the team designer for a team (Agents → Design a team): describe work your company repeats, answer its questions, and read what it proposes before creating anything. Then open a task, choose "Chat about this task" and ask the agent why it stands where it stands. Then look under Settings → Improvements now and then: see whether what the agents report there is worth reading, and accept one that suggests a new description. Then write in the chat without choosing an agent: ask the Opsdesk assistant how the company stands, have it propose a change (an agent's job, a step, the company profile), read the card and confirm it. The working database has held no demo company since 11 December 2026, and all of this was tried from an empty company against the stand-in model | A key for Claude is in `apps/api/.env` since Phase 11 and the evals pass with it, but nobody has used the app itself with a real model yet | [09](09-agent-runtime.md), [10](10-chat.md) and [11](11-files-documents.md), Not verified |
| Name a bucket for files (`OPSDESK_FILES_BUCKET`) with a CORS rule for the web app's origin (`PUT`, and `GET` since Phase 28), before staging | Files are kept in a folder on the development machine; staging and production refuse to start without a bucket | [11](11-files-documents.md), Not verified |
| Decide who may create a company | Today anyone who can sign in can, and the company starts with no limit on actions. Left open in Phase 15 on the owner's decision. Needed before a public launch | [15](15-usage-billing.md), decision changes |
| Open an account with an email provider that speaks SMTP (Amazon SES in `ap-south-1`, Resend or another), verify a sending domain with SPF, DKIM and DMARC, and add the host, username, password and sender to `apps/api/.env` | Until then no email is sent: people are told in Opsdesk only, and Settings → Notifications says so | [16](16-notifications.md), Not verified; `apps/api/.env.example` |
| Start Meta's business verification and have message templates approved, if people should be told by WhatsApp | WhatsApp was left out of Phase 16 on the owner's decision; both take Meta days to weeks | [16](16-notifications.md), decision changes |
| Choose the payment provider and open the account (Razorpay is the likely one: Stripe has taken new Indian accounts by invitation only since May 2024), decide the plans and their prices, and have the GST registration details at hand | Payments were left out of Phase 15 on the owner's decision. Until then usage is counted and limits are enforced, but nobody is charged and there are no invoices | [15](15-usage-billing.md), sections 4 and 9 |

**Not verified yet**

| What | Checked how, so far | Closes when |
| --- | --- | --- |
| The real Clerk token against `core/auth.py`, Clerk's sign-in screens in the app, the invitation email call | Tests with locally signed tokens and the documented claims | The owner's Clerk keys exist: sign in, invite a second address, then add a Playwright sign-in test with `@clerk/testing` and set Phase 04 to Done |
| The CI workflow on GitHub: the API job's database (Phases 03 and 04), the web job's PostgreSQL service, uv, role password and contract check (Phase 05), the end-to-end tests that load the demo company before each run (Phase 06), and the Temporal CLI that the web job installs and the SDK's test server that the API job downloads (Phase 08) | `just ci` runs the same steps locally and passes. `main` was pushed on 12 December 2026, which started the workflow for the first time; nobody has looked at the run | The owner reads the first run under Actions, and what it shows is fixed |
| A real AI provider in the app: Claude through the worker and the API; OpenAI and Gemini at all (Phase 09) | `just evals` ran against Claude on 9 December 2026 and all 18 cases pass, three of them with a file (Phase 11). OpenAI and Gemini: each adapter against the provider's documented wire format only. The whole path, worker included, against a local stand-in for the Messages API | A task is run in the app with the real model; keys for the other two providers exist |
| Files in a real bucket, a real ClamAV daemon, a HEIC photo from a phone (Phase 11) | `S3Storage` against `moto`; the scanner client against a stand-in that speaks clamd's protocol; a generated HEIC file | A staging bucket exists (Phase 18): upload from the browser, which also proves the bucket's CORS rule |
| A real model in chat: how soon its first words arrive (the target is 2 seconds), and whether it keeps to the chat's rules, such as creating a task only for work (Phase 10) | The adapters' streaming against the documented wire formats; browser, API and SDK against the stand-in, which streams the way the Messages API does | The owner's provider key exists: chat with an agent, then write evals for chat |
| Google's and Microsoft's real services: the consent pages, Gmail, Sheets, Graph's Excel calls (Phase 12) | Stand-ins written from the providers' documentation, in pytest and as a process behind the real API and worker in Playwright | The owner's registrations exist: connect each, let an email start a task, approve and send the reply, add and change rows |
| A real Tally, and the connector on Windows (Phase 13) | The adapter against a stand-in written from Tally's documentation and published captures; the real connector process against the real API and that stand-in in Playwright; the packaging command on macOS | The Windows computer with Tally exists: read ledgers, post a voucher, post it again and see one, try a GST invoice and look at Tally's GST report |
| A real model stopped by an approval rule in the middle of a step, and two people approving one request in two browsers (Phase 14) | The rule engine and the gate with scripted models; two approvers through the API and in the browser's store; one rule-driven approval end to end with the stand-in model | The owner runs a task with the real model (above) on an agent set to "Ask when a rule matches" |
| Opsdesk's count of tokens and cost against a provider's own usage export and bill (Phase 15) | Cost arithmetic against the list prices in unit tests; the export's lines against rows written in tests; the usage of real runs against the stand-in model end to end | The owner has run tasks with the real model for some days: download the month under Settings → Usage and billing and lay it beside the provider's console |
| Email through a real mail server: that it is taken (STARTTLS and the password), that it arrives and not as spam, and how it looks in Gmail, Outlook and on a phone; an email's link through a real sign-in (Phase 16) | The SMTP client against a mail server of the tests' own, without encryption; the emails' HTML in Chromium; the link end to end with the development sign-in | The owner's email account and sending domain exist: let an agent ask for approval and read the email on a phone. The link through sign-in: when the Clerk keys exist |
| Temporal Cloud, and a worker restarted by hand in the middle of a run (Phase 08) | Tests against Temporal's test server and the local dev server; a terminated execution is picked up again | A staging environment exists (Phase 18) |
| Live updates behind a corporate proxy and in the desktop app's web view (Phase 07) | The stream is plain HTTP with a ping every 15 seconds; tested in Chromium against the real API, also from another site as the desktop app reaches it | A customer network exists; the desktop app is built (below) |
| The desktop app itself: that it compiles for Windows, that the installers work, and what the window does on a real computer (tray, notifications and the click on one, start at sign-in, a hidden window that stays connected) (Phase 19). On macOS it compiles, starts, loads the company and opens an `opsdesk://` link | The window's side in TypeScript against Tauri's types and a pretend computer; the configuration against Tauri's schema; each capability against the crates' permission lists; the web app under the app's content security policy with the API on another site, in Chromium (`just e2e-desktop`) | The workflow has run and the app is installed on macOS and Windows 11: the list in section 9 of the phase document |

**Carried into later phases**

| What | Phase |
| --- | --- |
| Agents reach Gmail, Google Sheets, Excel, and Tally and shared folders through a paired office computer. No CRM, no other accounting program, no on-premise ERP | The CRM when it is chosen; other books and ERP when a customer names one |
| The connector is one program started by hand: no Windows service, no installer, not signed, no updates by itself. One office computer per company, one company in Tally | Open (needs the Windows computer and the certificate above) |
| Vouchers are ledger entries only: no stock lines, cost centres or foreign currency, and no ledger is created. Folders: no subfolders, and agents save text files only | Open |
| New email and rows are seen by asking once a minute, not pushed; Excel has no trigger; a company created before Phase 12 has no Excel entry; no eval uses a connection | Open (push: when a minute is too slow) |
| A quiet office computer tells nobody (admins and owners are told when a cloud connection needs attention, once a day). A notification step cannot send WhatsApp, and a loop step does nothing: a task stops at either (Phase 30), and since 11 December 2026 the builder offers neither | Open |
| People are told in Opsdesk and by email only: no WhatsApp and no push. The computer's own notifications come from the desktop app, while it runs. No bounce handling, no quiet hours, English only, and notifications are kept for good | WhatsApp when Meta's verification exists; retention in 17 |
| The desktop app is not signed, does not update itself, talks to the one API it was built for, and signs in only without Clerk. No Intel Mac, no Linux | Signing and updates in 18; sign-in through the browser when the Clerk keys exist (04) |
| The record of model calls (`model_calls`) has no screen and no retention rule | 17 |
| No limit on model calls or actions per agent (per company there is one since Phase 15); the share of model calls is per worker process, not across workers; no storage quota per company | Open |
| The usage export is laid beside a provider's bill by hand; the dollar rate is one fixed setting; usage of a step whose worker stops before the step ends is in `model_calls` but not in the month's actions | Open (17 for the screen of model calls) |
| The key that encrypts companies' provider keys is an environment variable, not in a KMS | 18 |
| A provider key is not tried when it is saved; a wrong one shows on the first task | Open |
| The trigger for a schedule's own sources. Since 11 December 2026 the builder does not offer it: work at fixed times is a repeating task | Open |
| Long-waiting runs need continue-as-new, and changes to the workflow code need replay tests, before real customers have runs that last months | 18 |
| Finished tasks load a page at a time and long lists are not virtualised | When lists grow |
| Files cannot be searched; a scan longer than 10 pages with no text in it cannot be read; `.xls`, `.doc` and `.msg` are refused; no preview inside the app | Open |
| Chat has no evals, no `search_activity` tool and no summary of a chat that outgrows what the agent is shown (the newest 40 messages) | Open |
| An API process that stops loses the chat answers it was writing (they say so and can be asked for again) | A queue for answers if deploys make it hurt |
| An owner deletes their company under Settings → Company profile (since 11 December 2026; not part of a phase, branch `company-deletion`). It goes at once and for good: no waiting period in which it can be restored, no export of its data first, and its other members are not told (their window moves to their other company within a few minutes). A person's sign-in is not deleted. What the company's rows said in Temporal's own history of finished runs stays there until Temporal's retention removes it | 18 (waiting period, export, retention); the sign-in when Clerk's webhooks exist (04) |
| Agents cannot be deleted, only switched off. Sign-ins are in neither the activity feed nor the audit log (role changes, removals and invitations are in both) | When Clerk's webhooks exist (04) |
| Nothing is decided from an email: its link opens the request in Opsdesk (the owner's decision in Phase 16) | Open |
| The audit log's newest seal is not anchored outside the database: cutting off the newest entries is not detected, and an owner of the database could rebuild the chain. No delegation when an approver is away | 18 (anchoring); delegation is open |
| A spreadsheet change or a saved file waits for approval by its sentence only: the approver does not see the rows. "New" party means new to Opsdesk, not new in the books | Open |
| Invitation emails come from Clerk and do not name the company or the inviter | When the Clerk keys exist (04): Clerk's own template |
| The relay's and the worker's `LISTEN` need a direct database connection, not a transaction-mode pooler | 18 |
| Composite foreign keys so a row cannot point at another company's row (row-level security and repository filters cover it today) | Open; decide in 17 |

## 8. Cross-cutting conventions

- **Contract first:** backend Pydantic schemas are the source of truth; the frontend consumes generated types. `src/types.ts` seeds the first schema.
- **IDs:** UUIDv7 (time-sortable) generated server-side.
- **Time:** store UTC (`timestamptz`), format in the company's time zone on the client.
- **Money:** integer minor units (paise) + currency code. Never floats.
- **Errors:** RFC 9457 Problem Details JSON from the API.
- **Versioning:** URL prefix `/api/v1`.
- **Secrets:** never in git, never in the browser. `.env` locally, secrets manager in cloud.
- **Definition of done (every phase):** code + tests green in CI + docs updated + demoable.

## 9. Workflow for each phase

1. Re-read the phase doc; update it if decisions changed.
2. Get approval to start.
3. Implement on a branch `phase-NN-<name>`, small commits.
4. Tests and CI green; manual demo.
5. Review, merge, mark the doc **Done**.
