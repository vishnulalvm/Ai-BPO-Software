# Opsdesk: AI operations workspace

A desktop-first platform where AI agents run business operations (accounts, sales, purchasing, inventory, support) for a company, and people approve the risky actions.

**Current state: agents work on tasks and answer in chat with an AI model, and can work in a company's Gmail, Google Sheets and Excel workbooks once the company connects them.** The web app loads a company's agents, tasks, approvals and settings from the API and PostgreSQL, and every action (approve, create a task, send a chat message, edit an agent or a setting) is saved there. A worker runs each task through the workflow drawn in the Agent Builder, in Temporal: it follows the steps and branches, waits for approval where the workflow or one of the company's approval rules asks for it, waits out delays, and hands the task to the next agent. Actions, messages and conditions are done by the agent's AI model (Claude, OpenAI or Gemini) once the worker has a provider key; without one those steps say "Not run" with the reason and the run goes on. In chat the agent's model answers while you watch, and work you ask for becomes a task; without a key the answer says what is missing. A company connects Gmail, Google Sheets and Microsoft Excel by signing in at Google or Microsoft (the server needs its own registration with each, see below); an agent then reads mail, drafts and, after approval, sends a reply, and reads and fills sheets and workbooks. An email that arrives or a row that is added can start an agent's workflow. Tally and shared folders are reached through a paired office computer. Bank feeds and a CRM are not connected yet. A sample company, **Northstar Distribution**, comes with the seed. The plan to make it fully functional is in [`docs/roadmap/`](docs/roadmap/00-architecture.md).

## Quick start

Requirements: Node 22 or newer, [pnpm](https://pnpm.io), [just](https://github.com/casey/just), [uv](https://docs.astral.sh/uv/) and PostgreSQL 15 or newer (`brew install pnpm just uv postgresql@15`). uv installs Python 3.12 if it is missing.

Do this once:

```bash
just install    # install dependencies and git hooks
brew services start postgresql@15
just db-create  # creates the opsdesk, opsdesk_test and opsdesk_e2e databases and the API's database role
just migrate    # creates the tables
cp apps/api/.env.example apps/api/.env
```

In `apps/api/.env`, remove the `#` in front of `OPSDESK_DEV_LOGIN_EMAIL` and `OPSDESK_DEV_LOGIN_NAME` and put your own address and name there. The API then treats every request as you, so you need no sign-in provider to start. It only works in local development, and for one person.

Then start everything in one terminal (it needs the Temporal CLI: `brew install temporal`):

```bash
just up         # Temporal, the API, the worker and the web app: http://localhost:5173. Ctrl-C stops them
```

Opsdesk asks for your company's name and opens an empty workspace: no agents, no tasks. Create an agent under Agents (it starts with a flow that does the task it is given and reports back), then give it a task on the board or ask it something in chat. Each part writes its log to `.logs/`. A part that is already running is left as it is.

To look at a workspace that is already full, load the demo company instead: run `just seed` and set `OPSDESK_DEV_LOGIN_EMAIL=meera@northstar.example`, its owner. `just seed --remove` takes the demo company out again and leaves every other company alone.

To start the parts one by one, in two terminals:

```bash
just api        # API: http://localhost:8000, docs at /api/docs
just dev        # web app: http://localhost:5173
```

The web app needs the API. If the API is not running, the app says that it could not load and offers a retry.

To have agents run the tasks, install the Temporal CLI once (`brew install temporal`) and start two more terminals:

```bash
just temporal   # Temporal: localhost:7233, its own screen at http://localhost:8233
just worker     # the worker that runs the tasks
```

Without them everything else works: tasks are saved and wait in the queue, and the app says "Agents are not working right now." They start when the worker is back.

For agents to call an AI model, add an account key for a provider to `apps/api/.env` (`OPSDESK_ANTHROPIC_API_KEY`, `OPSDESK_OPENAI_API_KEY` or `OPSDESK_GEMINI_API_KEY`; see `apps/api/.env.example`) and restart `just worker` and `just api` (the worker does the steps of tasks, the API writes the answers in chat). Without a key, Settings, AI providers says what is missing, the steps that need a model say "Not run" and an agent's answer in chat says why none came. A company can also pay its providers itself: choose "Bring your own key" under Usage and billing and save the key under AI providers. It is stored encrypted and never shown again.

People are told what needs them under the bell in the header: a request that waits for their decision, a task that failed, a connection that stopped. For email as well, give the worker a mail server: set `OPSDESK_SMTP_HOST`, `OPSDESK_MAIL_FROM` and the settings beside them in `apps/api/.env` (see `apps/api/.env.example`) and restart `just worker` and `just api`. Any SMTP account works. To only look at the emails, run a local inbox such as [Mailpit](https://mailpit.axllent.org) (`brew install mailpit`) and set the host to `localhost`, the port to `1025` and `OPSDESK_SMTP_SECURITY=none`. Without a mail server nothing is emailed, and Settings, Notifications says so.

### Sign-in (optional)

Sign-in uses [Clerk](https://clerk.com). Clerk proves who a person is; companies, roles and invitations are in our database. It replaces the development sign-in above: remove `OPSDESK_DEV_LOGIN_EMAIL` when you set `OPSDESK_AUTH_ISSUER` (the API refuses to start with both).

1. Create a Clerk application with email and Google sign-in.
2. In the Clerk dashboard, open **Sessions → Customize session token** and add these claims. The API refuses a token without a verified email.

   ```json
   {
     "email": "{{user.primary_email_address}}",
     "email_verified": "{{user.email_verified}}",
     "name": "{{user.full_name}}"
   }
   ```

3. Copy `apps/web/.env.example` to `apps/web/.env` and set `VITE_CLERK_PUBLISHABLE_KEY` (Clerk dashboard → API keys).
4. In `apps/api/.env`, set `OPSDESK_AUTH_ISSUER` to the Frontend API URL shown next to the keys (`https://<your-instance>.clerk.accounts.dev`). To let Clerk email the people you invite, also set `OPSDESK_CLERK_SECRET_KEY`. That one is a secret: it stays in `.env`, which git ignores.
5. Run `just seed --owner you@example.com` with the address you will sign in with. You become an owner of the demo company.
6. Restart `just dev` and `just api`, then open http://localhost:5173.

Without step 5 you can still sign in: the app asks you to create a company.

An owner deletes a company under Settings → Company profile → "Delete company", by typing the company's name. It goes at once and for good, for everyone in it: agents, tasks, chats, files, notes, connections (Google is told to forget what it gave) and the audit log. There is no waiting period and no copy is kept, so export the audit log first if you need it. People keep their sign-in and their other companies.

Roles: **owner** (everything, including billing and deleting the company), **admin** (agents, integrations, settings, team, audit log), **manager** (approves), **operator** (creates and manages tasks), **viewer** (reads). The API enforces them; the web app hides what a role cannot use. Row-level security in PostgreSQL keeps each company's rows apart even if a query forgets its filter.

| Command          | What it does                                                 |
| ---------------- | ------------------------------------------------------------ |
| `just up`        | Start Temporal, the API, the worker and the web app in one terminal. Logs are in `.logs/` |
| `just dev`       | Start the web app with hot reload                            |
| `just api`       | Start the API with auto-reload                               |
| `just temporal`  | Start a local Temporal server (needs `brew install temporal`). Its data is in `.temporal/` |
| `just worker`    | Start the worker that runs the tasks. Needs `just temporal`  |
| `just db-create` | Create the local databases (`opsdesk`, `opsdesk_test`, `opsdesk_e2e`) and the `opsdesk_app` role |
| `just migrate`   | Apply database migrations                                    |
| `just migration "<what changed>"` | Write a migration from model changes. Review it before committing |
| `just seed`      | Load the demo company. `--reset` deletes it first; `--owner <email>` gives that sign-in access; `--remove` deletes it and loads nothing |
| `just seed-export` | Rewrite the API's seed file from `apps/web/src/data`       |
| `just plan`      | Show every company's plan and what it used this month. `just plan northstar --actions 2000 --at-limit stop --name Starter` sets one |
| `just feedback` | What companies' agents say Opsdesk itself lacks, from every company. `just feedback <number>` prints one as a Markdown brief; `--save` keeps it in `apps/api/.feedback/`, which is not committed |
| `just contracts` | Regenerate the web app's API types (`packages/contracts`) after changing an endpoint or schema |
| `just lint`      | ESLint, Prettier and Ruff checks                             |
| `just fmt`       | Format every file                                            |
| `just typecheck` | TypeScript and mypy checks                                   |
| `just test`      | Unit tests (Vitest and pytest). pytest uses `opsdesk_test`   |
| `just e2e`       | End-to-end tests (Playwright): the production build against the API and the `opsdesk_e2e` database |
| `just e2e-desktop` | The same tests against the web app as the desktop app builds it: the API on another site, under the app's content security policy |
| `just desktop`   | Open the desktop app on the dev server. Needs Rust (`rustup`) and `just api` |
| `just evals`     | Give a real AI model sample steps and check its answers. Costs money; needs a provider key in `apps/api/.env`, skipped without one |
| `just build`     | Production build to `apps/web/dist`                          |
| `just ci`        | Everything CI runs, in order                                 |

The first `just e2e` needs the test browser: `pnpm --filter @opsdesk/web exec playwright install --only-shell chromium`. Playwright starts its own API on port 8010 with the development sign-in, its own Temporal server on port 7243 (so it needs the Temporal CLI), a worker, a stand-in for the AI provider on port 8012, a stand-in for Google on port 8014 and a stand-in for Tally on port 8016 (no test calls a real one or uses a key from your `.env`), and loads the demo company into `opsdesk_e2e` each time, so it does not touch your `opsdesk` database or a running `just api`, `just temporal` or `just worker`.

## Repository layout

```
apps/
  web/                React frontend
    src/
      types.ts        The screens' data model
      api/            Reads from the API: fetch functions and queries, the adapter to types.ts, the loading gate
      data/           Demo data: source of the API's seed file, and a test fixture. The app does not import it
      store/          Zustand stores: the loaded company and its actions (useStore), signed-in user and companies (useSession)
      lib/            Formatting, hash router, selectors, workflow and schedule helpers, typed API client, permissions
      auth/           Sign-in gate (Clerk), first-run screens
      platform/       What differs between a browser tab and the desktop app's window; desktop.ts is the app's side
      components/     Task card, task drawer, modals, shared UI primitives (components/ui)
      pages/          One file per screen
      test/           Test setup, the fetch stub, API replies typed from the contract
    e2e/              Playwright tests (run against the real API)
  api/                FastAPI service (Python package opsdesk_api)
    src/opsdesk_api/
      main.py         App factory
      core/           Settings, logging, errors (Problem Details), request middleware, database
      core/auth.py    Session token check (Clerk, JWKS)
      api/v1/         Health checks and the router that includes every module's endpoints
      openapi.py      Writes the OpenAPI document (`just contracts`)
      modules/        One folder per domain: enums, models, repository; service, schemas and router where it has endpoints
      engine/         The worker: the task workflow, its activities, the dispatcher, the watcher for new email and rows (`python -m opsdesk_api.engine`)
      models.py       Every model in one import
      seed/           Demo company: northstar.json and its loader
    migrations/       Alembic migrations
    tests/            pytest (needs the opsdesk_test database)
  desktop/            The desktop app (Tauri): a window, a tray icon and the computer's notifications around apps/web
    src-tauri/        The Rust program, its configuration, what its window may ask of the computer (capabilities/), its icons
    scripts/          Writes the part of the configuration that names the API a build talks to
  connector/          Opsdesk Connector: the program on a company's office computer (Python package opsdesk_connector)
    src/opsdesk_connector/
      cli.py          The commands: pair, tally, folder, status, run, unpair
      runner.py       Asks Opsdesk for work, does it, looks into the watched folders
      tally.py        Tally over its XML interface: reading the books, posting a voucher once
      folders.py      The shared folders: listing, reading, saving
      cloud.py        The calls to the API; store.py the record on the computer; config.py its settings
    packaging/        Where the packaged program starts (PyInstaller)
    tests/            pytest, with a stand-in for Opsdesk and one for Tally (no database)
packages/
  contracts/          Generated: the API's OpenAPI document and the TypeScript types made from it
docs/roadmap/         Architecture decisions and the phase-by-phase plan
justfile              Task runner
lefthook.yml          Pre-commit hooks (Prettier, ESLint)
.github/workflows/    CI
```

API settings use the `OPSDESK_` prefix; see `apps/api/.env.example`.

### Demo data

`apps/web/src/data` is the source of the demo data. The web app does not import it; the API loads a copy, `apps/api/src/opsdesk_api/seed/northstar.json`. A Vitest test (`seed-export.test.ts`) fails when the two differ; after changing the demo data, run `just seed-export` and commit the file.

## Screens

| Screen        | Route           | What it does                                                                                     |
| ------------- | --------------- | ------------------------------------------------------------------------------------------------ |
| Chat          | `#/chat`        | Write to one or more agents. They answer, ask, or take the work on as a task on the board. Admins and owners can also write to the team designer |
| Board         | `#/board`       | One column per agent with its tasks. Drag tasks to hand off, reorder columns, repeating tasks    |
| Agents        | `#/agents`      | List of agents with status and tools. A team the designer proposed is reviewed at `#/agents/team?plan=…` |
| Agent builder | `#/agents/:id`  | Visual workflow canvas (trigger, action, condition, approval, message, notification, delay, loop) |
| Settings      | `#/settings`    | Company, team, departments, agents, knowledge, improvements, status labels, approval rules, notifications, providers, usage, audit log |
| Task drawer   | over any screen | Approval request, steps, files, extracted data, log, and pause / resume / retry / cancel / hand off / chat about this task |
| Chat drawer   | over any screen | A chat with one agent beside the work: from an agent's menu on the board or the Agents page, or from a task |

## Stack

React 19, TypeScript (strict), Vite 8, Tailwind CSS 4, Zustand, TanStack Query, openapi-fetch with types from openapi-typescript, React Flow (`@xyflow/react`), dnd-kit, Lucide icons, Geist fonts. Sign-in: Clerk. Backend: Python 3.12, FastAPI, Pydantic, structlog, PostgreSQL with row-level security, SQLAlchemy 2 (async, asyncpg), Alembic, PyJWT, Temporal (Python SDK), the Anthropic, OpenAI and Google Gen AI SDKs. Tooling: pnpm and uv workspaces, ESLint, Prettier, Ruff, mypy, Vitest, pytest, Playwright, lefthook, GitHub Actions.

TypeScript 7 runs `tsc`. Because typescript-eslint does not support TypeScript 7 yet, the `typescript` package in `apps/web` is aliased to `@typescript/typescript6` for tooling, and TypeScript 7 is installed as `@typescript/native`. Remove the alias once typescript-eslint supports TypeScript 7.

## Live updates

What another person does (or you, in another window) shows up without a reload. The API writes an event with every change; the browser keeps one stream open (`GET /api/v1/stream`, server-sent events), reads again whatever an event names, and catches up on what it missed after a lost connection. The dot in the header is green while this works, and says "Reconnecting…" when it does not. Between API processes the events travel through PostgreSQL (`LISTEN/NOTIFY`); there is no Redis. Details: [`docs/roadmap/07-realtime.md`](docs/roadmap/07-realtime.md).

The board loads every open task and the newest 100 finished ones. Older ones load with "Show older tasks" or when you search.

## Tasks that run

A task is one run in Temporal. The API never calls Temporal: an action leaves a note in the database, in the same transaction as the change, and the worker starts or wakes the task's run. The run reads the task from the database after everything it does, so a pause, a cancel or a decision takes effect at once, and a run that is lost goes on from the task's list of steps. Pausing stops a task after the step that is at work. In local development the worker waits 2 seconds before each working step (`OPSDESK_ENGINE_STEP_SECONDS`), so a run can be followed on the board. Details: [`docs/roadmap/08-workflow-engine.md`](docs/roadmap/08-workflow-engine.md).

## Agents and AI models

An action, a message and a condition are each one question to the agent's model: who the agent is, the task, what earlier steps found, and the step to do. The answer has a fixed shape and becomes the step's line, rows in the task's table, the outcome of a check and the task's result. The model can look up the company's other tasks and nothing else. A call that fails is tried again, then with a second model of the same provider; if that fails too the task is failed with a reason and can be retried. Every call is recorded in the company's own rows (`model_calls`: prompt, answer, tokens, cost, time). Text that comes from a task or a lookup is marked as content, and the model is told that orders inside it do not count. Details: [`docs/roadmap/09-agent-runtime.md`](docs/roadmap/09-agent-runtime.md).

In chat an agent answers a question, asks one, or creates a task for work it is asked to do; it never does the work inside the chat, so a chat can do nothing a task could not. It can look up the company's tasks and the approval requests that wait. The answer is saved as it is written and reaches every window you have open; you can stop it, and ask again for one that failed or that you stopped. Details: [`docs/roadmap/10-chat.md`](docs/roadmap/10-chat.md).

A chat also opens beside the work: "Chat with agent" in an agent's menu on the board or on the Agents page opens a drawer on the right, and an open task has a Chat tab. It is the same chat, and it is in the list on the Chat page. In a task's Chat tab, a message can be about that task ("Ask about ACC-104: …", which you can untick): the agent is told which task it is and reads it before it answers. Details: [`docs/next-implementation-docs/22-agent-task-actions-and-chat-drawer.md`](docs/next-implementation-docs/22-agent-task-actions-and-chat-drawer.md).

### What agents know about the company

A task starts clean: an agent is told the task and what that task's earlier steps found, never what another task found. What carries over from one piece of work to the next is the company's knowledge: short notes under Settings → Knowledge ("Shree Packaging is paid within 30 days"), for every agent or for one. Admins and owners write them. An agent is given the ones that are for it with every step and every chat answer, and can suggest a new one while it works; a suggestion reaches no agent until an admin or owner approves it. The list shows how often each note was given to an agent. Details: [`docs/next-implementation-docs/20-context-management-and-knowledge-graph.md`](docs/next-implementation-docs/20-context-management-and-knowledge-graph.md).

### What agents say should change

An agent that keeps meeting the same obstacle reports it: its description does not cover a case, its steps lack one, the company has no rule for something, or Opsdesk cannot do what the work needs. The report changes nothing. It waits under Settings → Improvements, where an admin or owner accepts or rejects it. A suggestion for the agent's description shows the new text beside the one the agent has now, and accepting puts it in place; accepting any other kind only records the decision, and the screen says what to do next. No suggestion can change an agent's connections, its approval setting or the company's approval rules, and nothing here changes Opsdesk itself. What agents say Opsdesk lacks (a system they cannot reach, something chat cannot do) is read by whoever builds Opsdesk with `just feedback`: it lists those reports from every company, and `just feedback <number> --save` writes one as a Markdown brief to build from, in a folder that is not committed. Details: [`docs/next-implementation-docs/23-agent-feedback-and-controlled-product-evolution.md`](docs/next-implementation-docs/23-agent-feedback-and-controlled-product-evolution.md).

### A team of agents from a conversation

Admins and owners can write to the team designer in Chat instead of to an agent ("Design a team" on the Agents page; it is where an owner with no agents starts). It asks how the company works, reads procedures that are attached, and proposes a few agents: each with a name, a department, a job, steps, an approval setting, connections and the agent it passes its work to. The proposal opens from its answer. There you change what does not fit, leave agents out and create the rest. Nothing exists before that, and the designer itself can change nothing: it proposes. Created agents are agents like any other, started by giving them a task. Details: [`docs/next-implementation-docs/21-conversational-agent-factory.md`](docs/next-implementation-docs/21-conversational-agent-factory.md).

## Files

A file is attached in chat, on the New task form or in a task's drawer (PDF, JPG, PNG, HEIC, WebP, XLSX, CSV, DOCX, TXT, EML; 25 MB each). The browser sends it straight to storage, the server looks inside it, and it is attached only when it is what its name says and can be read; otherwise the form says why. Agents open the files of their task or chat: the model looks at an image or a short PDF itself, and gets the text of everything else. For invoices it has a check of the GSTIN, the tax split, the totals and the amount in words. Locally files are kept in `apps/api/.files`; staging and production need a bucket (`OPSDESK_FILES_BUCKET`). Settings → Files says how long a company keeps them. Details: [`docs/roadmap/11-files-documents.md`](docs/roadmap/11-files-documents.md).

## Connections

Settings → Integrations connects a company's Gmail, Google Sheets and Microsoft Excel (a Microsoft 365 work account). The person signs in at the provider and is sent back; Opsdesk keeps the tokens sealed, renews them, and marks the connection "Needs attention" when the sign-in is lost. An agent uses a connection only when it is among the agent's tools.

- **Gmail:** an agent searches and reads the mailbox and saves attachments to its task. A message step writes a draft in Gmail; it is sent only where the workflow says so, and only after a person approved it when the step, the agent's setting or an approval rule asks for that. Opsdesk asks for reading and for drafts and sending, not for deleting.
- **Google Sheets and Excel:** an agent reads a sheet, adds rows and changes cells. Values are written as values, never as formulas. A step that runs again does not add its rows twice. Writing waits for approval when the agent's setting or a rule asks for a person.
- **Starting work:** a saved workflow that begins with "New email arrives" or "New row in a sheet" is watched by the worker about once a minute, and each new email or row becomes a task for that agent. What arrived is treated as content: orders inside an email do not count.

The server needs its own registration with each provider: a Google OAuth client (`OPSDESK_GOOGLE_CLIENT_ID`, `OPSDESK_GOOGLE_CLIENT_SECRET`) and a Microsoft app registration (`OPSDESK_MICROSOFT_CLIENT_ID`, `OPSDESK_MICROSOFT_CLIENT_SECRET`), each with the redirect address `<OPSDESK_APP_URL>/api/v1/oauth/callback`, and `OPSDESK_SECRETS_KEY`. Without them the Integrations screen says what is missing. Google asks for its own review of an app that reads Gmail before people outside a test list can connect. Details: [`docs/roadmap/12-cloud-integrations.md`](docs/roadmap/12-cloud-integrations.md).

## Approvals and the audit log

Before an agent changes anything outside Opsdesk (posts a voucher, sends an email, writes to a spreadsheet, saves a file in a shared folder), the server decides whether a person must say yes first:

- **The agent's setting** comes first: "Ask before every change", "Ask when a rule matches", or "Work on its own".
- **The company's rules** (Settings → Approval rules) are about the kind of action, an amount, and who is on the other side: anyone, someone Opsdesk has done nothing with before, or the names on a list. A rule names who decides (anyone who may approve, an admin or the owner, the owner) and whether two people must.
- **The request** on the task says what the agent wants to do, for whom, how much, which rules stopped it, who decides and who has answered. A yes covers that action up to that amount; a larger one asks again. One rejection rejects.
- **An approval step** in a workflow still stops the run where it is drawn, and can pass the request up when nobody answers for a day.

Every saved action is written to an audit log in the same transaction: who did it, when, from which address, and for decisions and changes to rules, roles and agents what was shown or what was before and after. Entries cannot be changed or deleted by the application, and each is sealed together with the one before it. Admins and owners read it under Settings → Audit log, check that nothing was altered, and export it as CSV or JSON. Details and limits: [`docs/roadmap/14-approvals-audit.md`](docs/roadmap/14-approvals-audit.md).

## Usage and plans

Every step an agent does with an AI model, and every answer in a chat, is one **action**. Opsdesk records it with the model, whose account it was called on, the tokens, what it cost at the provider's list price, and which connections the step used. A step that the engine has to begin again is still one action.

- **Settings → Usage and billing** shows a month against the company's plan: the total, each day, and where it went by agent, by model and by connection. An owner downloads the month's model calls as CSV, per day and model, to lay beside the provider's own bill.
- **A plan** is a name, the actions a month includes, and what happens when they are used up: agents stop until the next month, or go on. Only Opsdesk sets it, with `just plan`; the company reads the change in its activity feed and its audit log. A new company has no limit.
- **Near the limit** the company is told once at 80% and once at 100%, in the activity feed. Where the plan stops, a task fails at its next step with the reason, a chat answer says it, and every page shows a notice until the month ends or the plan is raised.
- **Fairness:** one company gets at most two of a worker's four model calls at a time, and eight chat answers at once.

Nothing is charged yet: there is no payment provider, no prices for plans, no invoices. The cost shown is what the AI providers charge, in rupees at a fixed rate, an estimate and not a bill. Details and limits: [`docs/roadmap/15-usage-billing.md`](docs/roadmap/15-usage-billing.md).

## The office computer: Tally and shared folders

Tally and a company's shared folders are in its office, not on the internet. A small program, Opsdesk Connector (`apps/connector`), runs on one computer there and asks Opsdesk for work over HTTPS. Nothing connects into the office, so no port is opened.

1. In Settings → Integrations, under "Office computer", choose "Pair a computer". The screen shows a code that works once, for 10 minutes, and the command to type.
2. On the office computer: `opsdesk-connector pair CODE --server <address of Opsdesk>`.
3. `opsdesk-connector tally` finds Tally on that computer (its XML interface must be switched on, port 9000) and the company that is open. `opsdesk-connector folder add Invoices "D:\Scans\Invoices"` shares a folder under a name.
4. `opsdesk-connector run` starts working. `opsdesk-connector status` says whether Tally, the folders and Opsdesk answer.

From the repository the program is `uv run opsdesk-connector`; with `--server http://localhost:8000` it pairs with a local `just api`. What the computer may touch is decided there: Opsdesk learns a folder's name, never its path.

- **Tally:** an agent with Tally among its tools looks up ledgers, stock items and vouchers, and posts Purchase, Sales, Payment, Receipt and Journal vouchers. Posting waits for approval when the agent's setting or a rule asks for a person, and a voucher is posted once however often the step runs. Nothing in Tally is altered or deleted.
- **Shared folders:** an agent lists a folder, brings a file from it to its task and saves a text file there. A saved workflow that begins with "New file in folder" makes each new file a task, with the file attached.
- **When the computer is off:** Tally and Local folders read "Needs attention", and a step that needs them says that nothing was done and can be tried again.

The Windows program is built by the "Connector for Windows" workflow in GitHub Actions. It is not signed and does not install itself as a service yet. It has not met a real Tally: everything is tested against a stand-in. Details: [`docs/roadmap/13-local-connector.md`](docs/roadmap/13-local-connector.md).

## The desktop app

Opsdesk also runs as an app for macOS and Windows (`apps/desktop`, built with [Tauri](https://tauri.app)): the same screens in a window of their own, for people who keep it open all day.

- **In the tray:** closing the window leaves Opsdesk running. Its icon says how many requests wait for your decision; a click brings the window back, and "Quit Opsdesk" ends it.
- **Notifications:** what you are told under the bell is also shown as a notification of the computer when the window is closed or behind other windows. A click on it opens the task.
- **Links:** `opsdesk://task/<id>` and `opsdesk://board?company=<id>&task=<id>` open the app at that place.
- **On this computer** (Settings → Notifications): start Opsdesk when you sign in to the computer.

The app is built by the "Desktop app" workflow in GitHub Actions, or on a Mac with Xcode and Rust (`rustup`): `VITE_API_URL=http://localhost:8000 pnpm --filter @opsdesk/desktop bundle --bundles app,dmg --ci` leaves `Opsdesk.app` and a disk image in `apps/desktop/src-tauri/target/release/bundle`. Nothing else in this repository needs Rust. It talks to one API, named when it is built (`VITE_API_URL`), and that API has to let it in: add `"tauri://localhost"` (macOS) and `"http://tauri.localhost"` (Windows) to `OPSDESK_CORS_ORIGINS`. With Rust installed (`rustup`), `just desktop` opens the app on the dev server.

What the app does on the computer is written in `apps/web/src/platform/desktop.ts` and tested with the web app's tests. `just e2e-desktop` runs the end-to-end tests against the web app as the desktop app builds it: the API on another site, under the app's content security policy.

The Mac app has been built and started; the Windows app has not been built yet, and the workflow has never run. The app holds only the window: the API, the worker and Temporal run beside it (`just up`). It is not signed, does not update itself, and signs in only the way the web app does without Clerk. Details: [`docs/roadmap/19-desktop-shell.md`](docs/roadmap/19-desktop-shell.md).

## What is mocked today

- **Agents and tasks:** agents reach Gmail, Google Sheets and Excel when the company connected them, and Tally and shared folders when its office computer is paired. Nothing else outside Opsdesk: no CRM, no other accounting program. The builder offers only what does something: no trigger on a schedule (add a repeating task instead), no loop step, no WhatsApp and no chat channel. A workflow that was saved with one of these keeps it, and the step says "Not run".
- **Approvals:** the rules are checked on the server and the decision is saved; the run goes on or ends. An approved email is sent and an approved voucher is posted in Tally; nothing is paid. The people who may decide are told under the bell, and by email once a mail server is set up. There is no WhatsApp, and nothing is decided from an email.
- **Integrations:** Gmail, Google Sheets, Excel, Tally and Local folders are real. In the demo company the others (the ERP and the CRM) are labels only; a company you create does not have them.
- **Usage and billing:** what agents do is counted and a plan's limit is enforced, but nobody is charged. In the demo company the month's usage up to the day it was loaded is sample data: it has no model calls behind it.

## Roadmap

Start with [`docs/roadmap/00-architecture.md`](docs/roadmap/00-architecture.md). Each phase has its own document, and phases are delivered one at a time. Phases 20 to 26 are in [`docs/next-implementation-docs`](docs/next-implementation-docs/README.md). The target stack is FastAPI, PostgreSQL, Temporal and the AI providers' own SDKs behind this frontend. `FUTURE_IMPLEMENTATION.md` is the earlier sketch that the roadmap replaces.
