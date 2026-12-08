# Phase 06: Server-side mutations

> Status: **Done** · Depends on: 05 · Estimated effort: 3–4 days

## 1. Goal

Every action in `useStore.ts` becomes an API call that persists, validates and records activity on the server, while the UI keeps its instant feel through optimistic updates with rollback.

## 2. Requirements

| Store action | Endpoint |
| --- | --- |
| `decideApproval` | `POST /approvals/{id}/decision` |
| `runTaskAction` (pause, resume, retry, cancel) | `POST /tasks/{id}/actions` |
| `setTaskPriority` | `PATCH /tasks/{id}` |
| `handoffTask` | `POST /tasks/{id}/handoff` |
| `addTask` | `POST /tasks` |
| `addSchedule`, `updateSchedule`, `deleteSchedule`, `runScheduleNow`, `runDueSchedules` | `POST /schedules`, `PATCH /schedules/{id}`, `DELETE /schedules/{id}`, `POST /schedules/{id}/run`, `POST /schedules/run-due` |
| `sendChat`, `deleteChat` | `POST /chats`, `POST /chats/{id}/messages`, `DELETE /chats/{id}` |
| `saveAgent` (the builder: agent and workflow together), `updateAgent` | `POST /agents`, `PATCH /agents/{id}` |
| `moveAgent`, `reorderAgent` | `PUT /agents/order` |
| `updateCompany`, departments | `PATCH /company`, `POST /departments`, `PATCH /departments/{id}`, `DELETE /departments/{id}` |
| `updateSettings` | `PATCH /settings` |

The table shows what was built. The first plan differed in places; see "Decision changes" in section 4.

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
- Until Phase 08, task actions only change state (no execution): same as before, but saved.

### Decision changes (made while building)

| # | Planned | Built | Why |
| --- | --- | --- | --- |
| D1 | Each screen calls `useMutation` with `onMutate`, `onError`, `onSettled` | The Zustand store stays the browser's copy of the company. Every store action calls the API through `api/writes.ts`. A change to something that exists shows at once and goes back to what the server last confirmed when the save fails (the store's `edit()` helper). Saves to one thing go out in order, each with the `version` the one before returned | The screens already read the store and call its actions. Moving every screen to its own query and mutation would have rewritten all of them for the same behaviour. Live updates (Phase 07) can patch the same store |
| D2 | Everything is optimistic | New things wait for the server: a task, a chat message, a repeating task, an agent, a department. The form stays open with what was typed and shows the server's reason | A new thing needs what only the server has (the reference `ACC-7843`, the id, the agents' replies). A failed create must not lose what the person typed |
| D3 | "Changed by someone else, reload" message on 409 | On 409 or 404 the store asks for the company's data again and the screens stay up. The toast says what the server said | The person should not have to reload by hand |
| D4 | Settings fields save as the person types | Text fields save on blur or Enter, check the value first and show a refusal under the field. Switches, selects and radios save at once | One request per keystroke would race and fill the activity feed |
| D5 | The browser keeps moving tasks along as if agents worked | Removed. A new task stays queued until agents run (Phase 08). Its `route` is stored | A pretend run would have to be saved too, and then it would be false data in the database |
| D6 | The repeating-task scheduler moves to the server in Phase 08 | Stopgap: `POST /schedules/run-due` hands out every due task in one transaction (`FOR UPDATE SKIP LOCKED`, so two browsers cannot both create it). The browser calls it only when a schedule it has loaded is due | The run itself must be saved and must happen once. Only the clock is still the browser's, so nothing runs while nobody has the app open |
| D7 | Six endpoints were missing from the plan | Added `POST /tasks/{id}/handoff` and the five schedule endpoints | The screens already had these actions |
| D8 | `POST /agents/{id}/workflows` saves a new workflow version | `POST /agents` and `PATCH /agents/{id}` take an optional `workflow`. The agent and its graph are saved in one transaction, and `agent.version` guards both | The builder has one Save button. Two requests could save the name and refuse the graph |
| D9 | `PATCH /company/settings` | `PATCH /settings`, next to `GET /settings`. Changing `billingMode` needs `billing.manage` | One path per resource |
| D10 | Placeholder `PATCH /integrations/{id}`; `POST /admin/demo/reset` | Neither exists. `just seed --reset` reloads the demo company | No screen calls the first (connecting is Phase 12). The second would be an endpoint that deletes a company's data |
| D11 | Idempotency keys in Redis or a table | The `idempotency_keys` table, written in the action's own transaction. Keys are kept 24 hours and deleted as new ones come in. The same key with another body is a 422. The browser sends a key with every create and decision and repeats the request once, with the same key, when the connection drops | No Redis on the dev machine or in production yet. In the same transaction the key and the change cannot disagree |
| D12 | Not in the plan | Cancelling a task that waits for approval rejects its open request. Task actions and decisions answer with the task and its requests (`TaskChangeOut`) | Otherwise the request stays open for a task that will never run |
| D13 | Chat messages are saved; agents answer in Phase 10 | One transaction saves the message, makes the tasks and writes each agent's short fixed reply ("Got it. I've added this to my queue."). Attachments are saved as file names on the task | The chat is how tasks are made, so it has to work now. Real conversations come with Phase 10, uploads with Phase 11 |
| D14 | The browser writes activity lines | The server writes them, in the action's transaction. Team changes leave a line too (role change, removal, leaving, an invitation without the address). Deleting a chat leaves none, because chats are private | The feed must be the same for everyone and survive a reload |
| D15 | Not in the plan | Agent names are unique in a company, whatever the case. The task prefix comes from the name and cannot be set. `PUT /agents/order` must list every agent once (409 `agents-changed`). A department that still has agents cannot be removed (409 `department-in-use`). The default AI provider must be switched on. Changing the company's time zone moves every schedule's next run | Rules the prototype did not need because nothing was shared |
| D16 | Phase 05 said this phase moves the board to filtered, paged reads | Moved to Phase 07 | Paging the board means changing how the store is loaded, which is the same work as patching it from live events |

## 5. Implementation steps

1. Task state machine module + exhaustive unit tests (`queued→running→waiting_approval→running→completed`, etc.).
2. Mutation endpoints module by module; activity recording helper.
3. Idempotency: the key and the stored reply, kept 24 hours in a table (D11).
4. Outbox table and writer.
5. Frontend: store actions call the API (D1); keep toasts; on 409 load the data again (D3).
6. Workflow graph validation: the server is the judge; the builder shows its messages on the steps they are about.

## 6. Testing and definition of done

- State machine table tests; illegal transitions return 409/422.
- Each endpoint: happy path, permission denied, cross-tenant, validation error.
- Frontend: rollback test with the API answering 500 (the tests replace `fetch`; MSW is not used).
- E2E: approve a task, reload page, decision persists.

## 7. Dependencies and prerequisites

- Phase 05 client and queries.
- Redis is not needed (D11).

## 8. Scalability and extensions

- Outbox enables future event bus (NATS/Kafka) without changing services.
- Bulk actions (approve many) can reuse the same service with batching.
- Undo for reversible actions via compensating commands.

## 9. Outcome (as delivered)

### What exists

- **Saved actions.** Every action on the screens is an endpoint (table in section 2). Each one checks the person's permission and the company, changes the rows, writes the activity line and an outbox event in one transaction, and answers with what is now stored.
- **Task state machine** (`modules/tasks/state.py`): one table of `(status, command) → status`. A command the status does not allow is a 409 `illegal-transition` that says why in words ("This task is completed, so it cannot be paused.").
- **Versions** (`VersionMixin`, `check_version`): agents (with their workflow), the company profile and settings carry `version`. A save names the version it read; another person's save in between is a 409 `stale-version`.
- **Idempotency** (`modules/system/idempotency.py`): `Idempotency-Key` on creates and decisions. A repeat answers with the stored reply and `Idempotent-Replayed: true`.
- **Outbox** (`outbox_events`, `emit`): one row per change, in the change's transaction. Nothing reads it yet; Phase 07 and Phase 08 do.
- **Task references** come from a counter per company and prefix, so two people adding a task at once get `ACC-7843` and `ACC-7844`.
- **Workflow check** (`modules/agents/graph.py`): one trigger, every other step connected to a step before it, every condition branch connected, hand-offs to another agent of this company, at most 200 steps. A refusal is a 422 `invalid-workflow` with one message per step.
- **Migration `0004_saved_actions`**: the `version` columns, `idempotency_keys`, `outbox_events`, the reference counter, with row-level security and grants.
- **Web app.** `api/writes.ts` has one function per endpoint. The store (`store/useStore.ts`) calls them: `edit()` for changes that show at once and are undone on failure, plain awaits for creates, which return `Saved<T>` so a form can keep its input and show the reason. `WorkspaceGate` loads the company again when the store asks. Settings fields save on blur (`CommitInput`). The builder shows the server's messages on the steps. The line "Changes are not saved yet" is gone, and so is the pretend progress of tasks.
- **Fixed on the way:** an opened chat now sends a follow-up to the agents of its last message once the messages have loaded (before, no agent was picked).
- **Tests:** 463 pytest tests (99% coverage): the state table, and for each endpoint the happy path, a role that may not, another company's row, a bad body; replayed and reused idempotency keys; stale versions; two requests at once for references, decisions, due schedules and agent edits. 161 Vitest tests: every store action against a replaced `fetch`, including undo on 500, reload on 409, queued edits with the right versions, the retry with the same key; the forms that keep their input. 8 Playwright tests against the real API: an approval, a new task and a chat message are still there after a reload; a decision that could not be saved is put back. The demo company is loaded again before every Playwright run (`e2e/global-setup.ts`). `just ci` passes locally.

Not verified: the CI workflow on GitHub (nothing has been pushed), and sign-in with Clerk (Phase 04, section 9). The saved actions use the same permission check as the Phase 04 endpoints.

### Left open for later phases

- **Tasks stay queued (Phase 08).** Nothing runs them. Pause, resume, retry, cancel, hand-off and approval change the status only.
- **Repeating tasks run only while someone has the app open (Phase 08).** The server makes the task; the browser tells it when to look (D6).
- **Agent status ("working", "idle") is still worked out in the browser** from the loaded tasks, and "completed today" is counted up locally when a task completes (Phase 08, when agents run).
- **Another person's change appears after a reload, or after one of your own saves is refused (Phase 07).** The outbox rows are ready for it.
- **The first load still fetches every task and approval** (pages of 100, at most 2,000 each). Paged board reads moved to Phase 07 (D16).
- **Agents answer in chat with a fixed line (Phase 10).**
- **Attachments are file names only (Phase 11).** A chat message shows its files until the page reloads; the names stay on the task.
- **Agents cannot be deleted.** Switching an agent off takes it out of every picker and keeps its tasks. A real archive, if it is still wanted, belongs with the audit work in Phase 14.
- **Sign-ins are not written to the activity feed.** Role changes, removals and invitations are. Sign-in history belongs in the audit log (Phase 14).
- **Outbox rows are never deleted, and nothing reads them yet.** The relay that publishes them and removes delivered rows comes with Phase 07. (Idempotency keys older than 24 hours are deleted as new ones come in.)
- **Integrations cannot be changed** from the app (Phase 12).

