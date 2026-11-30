# Opsdesk: AI operations workspace (frontend prototype)

A frontend-only prototype of a desktop-first AI business operations platform. It shows how an operations manager would monitor AI agents, inspect tasks, approve or reject actions and configure the workspace.

The sample company is **Northstar Distribution**. Everything you see is local mock data. No agents run, no AI provider is called and nothing connects to Gmail, Tally or any other system.

## Run it

Requires Node 20 or newer.

```bash
npm install
npm run dev        # http://localhost:5173
```

Other commands:

```bash
npm run build      # type-check, then build to dist/
npm run preview    # serve the production build
```

## Stack

- React 19, TypeScript (strict), Vite
- Tailwind CSS v4, design tokens in `src/index.css`
- Zustand for state, persisted to `localStorage`
- Lucide icons, Geist and Geist Mono (self-hosted through Fontsource)

No router, chart or component library is installed. Routing is a small hash router (`src/lib/route.ts`), charts are plain CSS bars and the UI primitives live in `src/components/ui`.

## Screens

| Screen | Route | What it shows |
| --- | --- | --- |
| Overview | `#/overview` | Clickable metrics, tasks that need you, agent health, recent activity, usage |
| Agents workspace | `#/agents` | One column per agent with status, a one-line queue summary and task cards. Filters, search, sort, add and configure agents |
| Task detail drawer | opens over any screen | Header, approval request, progress, execution steps, input and output, execution log, actions |
| Agent details | `#/agents/:id` | Purpose, stats, recent tasks, activity history, configuration, tools. Edit agent dialog |
| Tasks | `#/tasks` | Every task in a table with status, agent and sort filters |
| Approvals | `#/approvals` | Pending requests with amount, reason and Approve or Reject. Decided requests in a second tab |
| Activity | `#/activity` | Searchable, filterable log across agents and tasks |
| Integrations | `#/integrations` | Gmail, Google Sheets, Excel, Tally, ERP, CRM and local folders with a mock setup dialog |
| Reports | `#/reports` | Tasks per agent, status breakdown, usage per agent, CSV export of the demo tasks |
| Settings | `#/settings` | Company, departments, agents, status labels, approval rules, notifications, providers, billing mode, reset |

## Demo journey

1. Open **Overview**. Click the "Waiting for approval" metric or go to **Agents**.
2. In the Accounts Agent column, click "Post invoice from Shree Balaji Packaging".
3. Read the drawer: the approval request, execution steps, extracted invoice data and log.
4. Approve or reject. The card, the column counts, the sidebar badge and the Approvals inbox all update, and a toast confirms it.
5. Open the agent from its column header and choose **Edit agent**.
6. Go to **Integrations** and reconnect the CRM. Then open the failed Customer Support task and retry it.
7. Go to **Settings, Demo data** and reset.

## Project layout

```
src/
  types.ts              Domain types: Company, Agent, Task, TaskStep, TaskEvent, Approval, Integration, UsageRecord
  data/                 Typed mock data, one file per entity. Timestamps are relative to page load
  store/useStore.ts     Single source of truth and every action (approve, pause, add agent, reset)
  lib/                  Formatting, hash router, derived selectors and labels
  components/ui/        Button, Modal, Menu, form fields, toasts
  components/           AgentSection, TaskCard, TaskDetailDrawer, ApprovalActions, AgentConfigModal and others
  pages/                One file per screen
```

### How the data stays consistent

- All screens read from one Zustand store. Approving a task updates the approval, the task's steps and status, the activity feed and the agent's counters in one action.
- Agent status (working, online, idle, paused, needs attention) is derived from the agent's tasks in `src/lib/selectors.ts`. It is never stored, so it cannot disagree with the board.
- The workspace builds its columns from the `agents` array. Add, rename, reorder or disable agents in the UI or in `src/data/agents.ts` and the layout follows.
- Task status labels come from Settings, so a business can use its own wording.

### Replacing the demo company

Edit the files in `src/data`. Keep the ids consistent: every pending approval must point at a task whose status is `waiting_approval`, and each agent's `tools` must be integration ids. Then choose **Reset demo data** in the app so the browser drops its saved copy.

## What is mocked

- **Agents and tasks.** Tasks never progress on their own. Progress, steps and estimates are fixed demo values that change only when you act on them.
- **Approvals.** Approve and Reject change local state only. Nothing is posted, paid or sent.
- **Integrations.** Connecting waits a moment and flips a status. No sign-in window opens and no credentials are requested or stored.
- **AI providers.** The provider selector is a label. No API keys are asked for anywhere.
- **Usage and billing.** Fixed sample figures.
- **Search, filters, sort, CSV export.** These are real and run in the browser.

## Limitations

- No backend, authentication, database or real-time updates.
- State lives in this browser's `localStorage` under the key `opsdesk-demo-v1`. Clearing site data or using **Reset demo data** restores the seed.
- Desktop first. The layout works down to 320px, with the sidebar as a drawer and tables scrolling inside their frames, but the board is most comfortable at 1280px and wider.
- Single company and single user. The company switcher is illustrative.
- Currency is fixed to Indian rupees and dates use the `en-IN` locale.
- No automated tests. The main journey was checked by hand and with a scripted headless browser run.

See `FUTURE_IMPLEMENTATION.md` for how this would connect to a real backend.
