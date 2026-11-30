# Future implementation

This document describes how the prototype is expected to grow into a production system. Nothing here is built yet. The frontend was structured so each mock piece has one obvious place where a real service plugs in.

## Target architecture

```
Desktop shell (Tauri)            Browser
        \                          /
         React frontend (this repo)
                  |
          HTTPS + WebSocket / SSE
                  |
            FastAPI gateway  ------------  Auth provider (OIDC)
            /      |       \
   PostgreSQL   Temporal    Local Python runtime (on-premise connector)
                   |                |
            LangGraph agents   Tally, local folders, ERP on the LAN
                   |
        Model providers (Claude, OpenAI, Gemini)
        Cloud connectors (Gmail, Sheets, Excel, CRM)
```

| Layer | Responsibility |
| --- | --- |
| React frontend | Everything in this repo. Renders state and sends commands. Holds no business rules beyond display logic |
| FastAPI gateway | REST API, auth, tenant isolation, approval decisions, audit log, usage metering |
| PostgreSQL | Companies, departments, agents, tasks, steps, events, approvals, integrations, usage |
| Temporal | Durable task workflows: retries, timers, pause and resume, waiting on human approval |
| LangGraph | The reasoning inside one workflow step: extraction, validation, drafting |
| Local Python runtime | Runs next to the customer's Tally and file shares, since those are not reachable from the cloud |
| Cloud sync | Keeps the local runtime and the cloud database in step when the connection drops |

## Where the frontend connects

The store in `src/store/useStore.ts` is the only seam. Each action maps to one endpoint, and each slice of state maps to one query.

| Today (local) | Production |
| --- | --- |
| Seed arrays in `src/data/*` | `GET /companies/{id}`, `/agents`, `/tasks`, `/approvals`, `/activity`, `/integrations`, `/usage` |
| `decideApproval(id, decision, comment)` | `POST /approvals/{id}/decision`. The API signals the waiting Temporal workflow |
| `runTaskAction(id, pause / resume / retry / cancel)` | `POST /tasks/{id}/actions`. Maps to Temporal signals and cancellation |
| `addTask(...)` | `POST /tasks`. Starts a workflow |
| `addAgent`, `updateAgent`, `moveAgent` | `POST /agents`, `PATCH /agents/{id}`, `PUT /agents/order` |
| `setIntegration(...)` | OAuth redirect or connector pairing, then `GET /integrations/{id}` |
| `updateSettings`, department actions | `PATCH /companies/{id}/settings` and `/departments` |
| `localStorage` persistence | Server state. Keep only UI preferences (sidebar, filters) in the browser |
| Timestamps relative to page load | Server timestamps in UTC, formatted in the company's time zone |

Suggested migration order:

1. Add a thin API client and a server-state library (TanStack Query). Move reads first: replace each seed import with a query and leave actions local.
2. Move actions one at a time. Keep the optimistic update the store already performs and roll back when a request fails.
3. Add a live channel (SSE or WebSocket) that pushes task, step and approval events. The drawer and the board already re-render from store changes, so the channel only needs to write into the cache.
4. Remove `persist` for domain data.

The types in `src/types.ts` are the proposed API contract. Generate them from the FastAPI OpenAPI schema once it exists so the two cannot drift.

## Backend notes

### Tasks as workflows

- One Temporal workflow per task. `Task.steps` mirrors workflow activities, and `Task.log` is the workflow's event history trimmed for people.
- "Waiting for approval" is a workflow blocked on a signal. A decision in the UI sends that signal with the approver's id and comment.
- Pause, resume and cancel are signals. Retry starts from the failed activity.
- Progress and remaining-time estimates should come from the workflow, not be computed in the browser.

### Agents

- An agent is configuration: department, model provider, approval policy, permitted tools, prompt and graph version. The board builds columns from this list, as it does now.
- Agent status stays derived. Compute it on the server from open workflows so every client agrees.
- Model provider choice becomes a routing decision in the runtime. Keys live in a secrets manager and are never sent to the browser.

### Approvals

- Evaluate approval rules on the server, before the action runs. The frontend only displays the reason.
- Record every decision in an append-only audit table with the approver, time, comment and a snapshot of the data that was shown.
- Add role checks, amount limits per role and a second approver for high values.

### Integrations

- Gmail, Google Sheets, Excel and most CRMs: OAuth in the cloud, tokens stored encrypted, refresh handled by the gateway.
- Tally, local folders and on-premise ERP: through the local Python runtime, paired with the cloud by a one-time code.
- Surface connector health as events. The "needs attention" state and the task failure that follows from it are already modelled.

### Billing and usage

- Meter actions per agent per workflow step. `UsageRecord` is the display shape.
- Platform-managed mode bills from the meter. BYOK mode records usage for visibility and bills only the platform fee.

## Desktop shell

The UI runs unchanged inside Tauri: it uses hash routing, no server rendering and no absolute asset paths. For the desktop build:

- Use Tauri commands for folder pickers and for pairing with the local runtime.
- Move saved preferences from `localStorage` to the Tauri store plugin.
- Show native notifications for approval requests and failures, using the settings already in the Notifications section.

## Before production

- Authentication, roles and per-company data isolation.
- Loading and error states for every network request. The prototype has empty states and an app-level error screen, but it never waits on a network.
- Pagination or virtual scrolling for tasks and activity.
- Automated tests: unit tests for the store actions and selectors, and an end-to-end test for the approval journey.
- An accessibility audit with a screen reader, in addition to the keyboard and contrast work already done.
- Locale, currency and time zone taken from the company profile instead of fixed to `en-IN` and INR.
- Drag and drop for reordering agents and moving tasks, with the current buttons kept as the keyboard path.
