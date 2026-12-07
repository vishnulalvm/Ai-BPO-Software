# Phase 05: API contract and server reads

> Status: **Proposed** · Depends on: 04 · Estimated effort: 3–4 days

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
