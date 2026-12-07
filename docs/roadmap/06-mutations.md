# Phase 06: Server-side mutations

> Status: **Proposed** · Depends on: 05 · Estimated effort: 3–4 days

## 1. Goal

Every action in `useStore.ts` becomes an API call that persists, validates and records activity on the server, while the UI keeps its instant feel through optimistic updates with rollback.

## 2. Requirements

| Store action (today) | Endpoint |
| --- | --- |
| `decideApproval` | `POST /approvals/{id}/decision` |
| `runTaskAction` (pause/resume/retry/cancel) | `POST /tasks/{id}/actions` |
| `setTaskPriority` | `PATCH /tasks/{id}` |
| `addTask` | `POST /tasks` |
| `sendChat`, `deleteChat` | `POST /chats`, `POST /chats/{id}/messages`, `DELETE /chats/{id}` |
| `addAgent`, `updateAgent` | `POST /agents`, `PATCH /agents/{id}` |
| `moveAgent`, `reorderAgent` | `PUT /agents/order` |
| Builder save | `POST /agents/{id}/workflows` (new version) |
| `setIntegration` | placeholder `PATCH /integrations/{id}` (real flow Phase 12) |
| `updateCompany`, departments | `PATCH /company`, `POST/PATCH/DELETE /departments` |
| `updateSettings` | `PATCH /company/settings` |
| `resetDemo` | `POST /admin/demo/reset` (dev/demo tenants only) |

**Non-functional**
- Server enforces state machine rules (e.g., cannot approve a completed task).
- Idempotent writes via `Idempotency-Key` header for create/decision endpoints.
- Optimistic concurrency on agents/workflows/settings via `version` column (`409` on conflict).
- Each mutation writes an `activity_events` row in the same transaction.

## 3. Tech stack

- TanStack Query `useMutation` with `onMutate` (optimistic), `onError` (rollback), `onSettled` (invalidate).
- Backend: service layer with explicit **task state machine** (simple transition table; library `python-statemachine` optional).
- Validation: Pydantic request models; workflow graph validator (exactly one trigger, no orphan nodes, condition branches connected).

## 4. Architecture

```
UI action → useMutation → optimistic cache patch → POST
API: auth + permission → service (validate transition) → DB tx {update, activity, outbox row} → 200
     error → Problem Details → UI rollback + toast
```

- **Transactional outbox** table (`outbox_events`): written in the same transaction; drained by a relay that publishes to SSE (Phase 07) and Temporal (Phase 08). Prevents "saved but not broadcast" bugs.
- Until Phase 08, task actions only change state (no execution) — same as today but persistent.

## 5. Implementation steps

1. Task state machine module + exhaustive unit tests (`queued→running→waiting_approval→running→completed`, etc.).
2. Mutation endpoints module by module; activity recording helper.
3. Idempotency middleware (store key + response hash for 24 h in Redis or a table).
4. Outbox table and writer.
5. Frontend: replace store actions with mutation hooks; keep toasts; map 409 to a "changed by someone else, reload" message.
6. Workflow graph validation shared rules: server authoritative; client shows the same errors inline in the builder.

## 6. Testing and definition of done

- State machine table tests; illegal transitions return 409/422.
- Each endpoint: happy path, permission denied, cross-tenant, validation error.
- Frontend: rollback test with MSW returning 500.
- E2E: approve a task, reload page, decision persists.

## 7. Dependencies and prerequisites

- Phase 05 client and queries.
- Redis installed (`brew install redis`) if used for idempotency keys.

## 8. Scalability and extensions

- Outbox enables future event bus (NATS/Kafka) without changing services.
- Bulk actions (approve many) can reuse the same service with batching.
- Undo for reversible actions via compensating commands.
