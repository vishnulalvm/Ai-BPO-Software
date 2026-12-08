# Phase 05: API contract and server reads

> Status: **Done** · Depends on: 04 · Estimated effort: 3–4 days

## 1. Goal

The frontend loads all domain data from the API instead of seed files, through a generated, type-safe client. Actions still run locally (moved in Phase 06).

## 2. Requirements

**Functional**
- Read endpoints: company + settings, departments, agents (with derived status), workflows, tasks (filter, sort, paginate), task detail (steps, events, attachments), approvals, activity, integrations, usage, chats.
- Loading, empty and error states on every screen.

**Non-functional**
- TypeScript types generated from OpenAPI; CI fails if they are stale.
- Cursor pagination for tasks and activity.
- p95 read latency < 200 ms locally.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Type generation | **openapi-typescript** → `packages/contracts` |
| HTTP client | **openapi-fetch** (tiny, typed by the generated paths) |
| Server state | **TanStack Query v5** (+ Devtools in dev) |
| Mocks for tests | **MSW** handlers built from contract types |
| Routing | Keep hash router; optionally migrate to **TanStack Router** (typed search params) |
| Backend schemas | Pydantic response models with `camelCase` aliases to match existing TS naming |

## 4. Architecture and integration

```
FastAPI (Pydantic models) ──▶ openapi.json ──▶ openapi-typescript ──▶ packages/contracts
                                                                         │
apps/web: api/client.ts (openapi-fetch + auth header + company header)  ◀┘
          api/queries/*.ts  (queryOptions factories per resource)
          components read via useQuery / useSuspenseQuery
          Zustand keeps only UI state: drawerTaskId, toasts, filters, typing
```

- Query keys: `['company', companyId, 'tasks', filters]` so switching company never shows stale data.
- Replace `src/types.ts` domain types with re-exports from `packages/contracts` (keep the file as a facade so imports don't change).
- `lib/selectors.ts` agent status moves to the server; the client keeps display-only helpers.

### Decision changes (made while building)

| # | Planned | Built | Why |
| --- | --- | --- | --- |
| D1 | Components read with `useQuery`; Zustand keeps only UI state | The data is loaded once per company and put in the Zustand store as a working copy. Components still read the store | "Actions still run locally" needs a copy the local actions can change. A query cache that local actions write to would be thrown away in Phase 06. Each screen moves to its own query when its actions move to the server |
| D2 | One query per resource and screen | One query for the whole company (`['company', id, 'workspace']`), built from one fetch function per resource. It never refetches on its own and is dropped when the company changes | A refetch would overwrite the working copy. Phase 06 gives each resource its own key |
| D3 | `src/types.ts` re-exports the contract types | `types.ts` stays the screens' model. `api/adapt.ts` maps contract types to it | The shapes differ on purpose: money is paise on the wire and rupees on screen, the log and messages load later, "no value" is null on the wire. One file holds every difference |
| D4 | Task detail has steps, events, attachments | List items carry steps and hand-offs (the cards show the current step). `GET /tasks/{id}` adds the log, fetched when the drawer opens. Chats work the same way: the list has no messages | The log is the long part. Attachments arrive with Phase 11 (files) |
| D5 | Agent status moves to the server | The API returns `status` and `stats`, computed from tasks in the company's time zone. The web app still derives status from its working copy | A status from the server would not follow a local pause or approval. The client switches in Phase 06 |
| D6 | (not planned) | Development sign-in: with `OPSDESK_DEV_LOGIN_EMAIL` set, a request with no token acts as that person. Refused outside `local` and `test`, and together with `OPSDESK_AUTH_ISSUER` | The app now needs the API, and the API needs a signed-in user. Without this, nobody could run the app or the end-to-end tests without Clerk keys |
| D7 | Demo mode: the app runs with no API | Removed. Without a Clerk key the web app sends no token and relies on D6 | Two data sources for every screen would have to be kept working for no user |
| D8 | MSW handlers | The small `fetch` stub from Phase 04 (`test/api.ts`), with replies typed from the contract (`test/replies.ts`) | It already existed, and typed fixtures fail the type check when the API changes shape. MSW adds a dependency and a service-worker layer for the same result |
| D9 | TanStack Query Devtools, `<QueryState>` component, TanStack Router | Not added | One query and two lazy details do not need them. `WorkspaceGate` and `useTaskLog` / `useChatMessages` hold the loading and error states. Revisit in Phase 06 |
| D10 | Agent numbers from the seed | `completedToday`, `succeeded7d`, `failed7d`, `openTasks` are counted from real tasks | A seeded rollup would never change. The demo company's numbers are small because it has 20 tasks |
| D11 | Workflows inside the agent list | `GET /workflows` returns every active workflow; `GET /agents/{id}/workflow` returns one | The agent list stays small; the builder is the only screen that needs the graph |

## 5. Implementation steps

1. Backend: read routers + services for each module; response schemas; pagination helper (`?cursor=&limit=`).
2. Script `just contracts`: start app in-process, dump `openapi.json`, run `openapi-typescript`. CI step diffs the output.
3. Frontend: install TanStack Query, set up `QueryClientProvider`, API client with interceptors (token, `X-Company-ID`, Problem Details → typed error).
4. Migrate screen by screen: Settings → Agents → Board → Task drawer → Chat history. Each step = one PR.
5. Shared `<QueryState>` component for loading skeleton / error with retry / empty.
6. Remove `persist` for domain slices; keep it for UI preferences only.
7. Remove `src/data/*` imports from the app (keep files only as backend seed source or delete).

## 6. Testing and definition of done

- Backend: endpoint tests per resource, including pagination and tenant isolation.
- Frontend: component tests with MSW for loading/error/empty; Playwright runs against the real API + seeded DB.
- Contract drift check in CI.
- With the API stopped, the UI shows a clear error state, not a blank screen.

## 7. Dependencies and prerequisites

- Phase 04 auth (token in requests).
- Seed data in DB.

## 8. Scalability and extensions

- HTTP caching (`ETag`) for rarely changing resources (settings, integrations).
- Virtualised lists (`@tanstack/react-virtual`) for large task/activity tables.
- GraphQL not needed; revisit only if many clients with very different shapes appear.
- The same generated client can serve the Tauri app and future mobile clients.

## 9. Outcome (as delivered)

### What exists

- **Read endpoints** (all need a company and return only its rows): `GET /company`, `/settings`, `/agents`, `/agents/{id}`, `/agents/{id}/workflow`, `/workflows`, `/tasks` (filters `status`, `agentId`, `priority`, `q`; `sort`; cursor), `/tasks/{id}`, `/schedules`, `/approvals` (cursor), `/activity` (cursor), `/integrations`, `/usage`, `/chats`, `/chats/{id}`. A person sees only their own chats.
- **Pagination** (`core/pagination.py`): keyset cursors, `?cursor=&limit=` (default 50, at most 200), `{ items, nextCursor }`. A cursor that cannot be read is a 400 with what to do. Migration `0003` adds the three indexes the pages use.
- **Contract** (`packages/contracts`): `openapi.json` and `schema.d.ts`, written by `just contracts`. `just ci` and the CI web job regenerate them and fail on a difference.
- **API client** (`apps/web/src/lib/api.ts`): `openapi-fetch`, typed by the contract. Sends the token and `X-Company-ID`; `unwrap()` returns the data or throws an `ApiError` with wording that is safe to show.
- **Loading** (`apps/web/src/api`): `workspace.ts` (one fetch function per resource, cursor following, the three queries), `adapt.ts` (contract types to the screens' types), `WorkspaceGate` (loading, error with retry, then the screens), `details.ts` (a task's log and a chat's messages, fetched when opened).
- **Store:** no `localStorage` copy and no bundled data. `hydrate()` loads a company; every existing action works on that copy. `src/data` is now only the source of the API's seed file and a test fixture.
- **Screens:** tasks show their reference (`ACC-7842`) and not the database id. A line under the header says that changes are not saved yet. Usage shows the real month and handles a company with no monthly limit. The "Demo data" settings section and the reset are gone.
- **A new company** opens to empty states on every screen.
- **Local development without Clerk:** `OPSDESK_DEV_LOGIN_EMAIL=meera@northstar.example` in `apps/api/.env`. The web app then needs no key.
- **Tests:** 227 pytest tests (99% coverage), 117 Vitest tests, 5 Playwright tests. Playwright runs the built web app against the real API on port 8010 and the `opsdesk_e2e` database, migrated and seeded when the API starts. `just ci` passes locally.
- **Read speed** on the dev machine, demo company, 40 calls per endpoint: the slowest p95 is 17 ms (`GET /tasks?limit=100`, 26 kB). The target was 200 ms.

Not verified: the changed CI web job on GitHub (PostgreSQL service, uv, the role's password, the contract check). Nothing has been pushed.

### Left open for later phases

- **Changes are lost on reload (Phase 06).** Approving, creating a task, editing an agent or a setting changes the browser's copy only. The app says so under the header. Closed by Phase 06.
- **The first load fetches every task and approval** (pages of 100, at most 2,000 rows each). Fine for a company's first months. The board's filtered, paged queries moved to Phase 07 (Phase 06, D16); `@tanstack/react-virtual` when lists get long.
- **Agent status and the scheduler still run in the browser** (D5).
- **No live updates (Phase 07).** Another person's change appears after a reload.
- **Sign-in with Clerk is still untested** (Phase 04, section 9). Reads use the same token check as the Phase 04 endpoints.
