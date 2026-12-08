# Phase 07: Real-time updates

> Status: **Done** · Depends on: 06 · Estimated effort: 2–3 days

## 1. Goal

Board, task drawer, approvals and chat update live when anything changes (another user, a running workflow, an integration), with no manual refresh.

## 2. Requirements

**Functional**
- Events: `task.created|updated|step|event`, `approval.created|decided`, `agent.updated`, `activity.created`, `integration.updated`, `chat.message|typing|token`.
- Per-company stream; users only receive their company's events.
- Reconnect automatically and catch up on missed events.

**Non-functional**
- Event delivered to clients < 1 s after commit.
- Works behind corporate proxies and in the Tauri webview.

## 3. Tech stack

| Concern | Choice | Why |
| --- | --- | --- |
| Transport | **Server-Sent Events**, written by us on a plain `StreamingResponse` (D6) | One-way, `Last-Event-ID` resume, plain HTTP |
| Fan-out between API instances | **PostgreSQL `LISTEN/NOTIFY`** (D1) | No extra service to run. The events are already in PostgreSQL |
| Replay | The `outbox_events` table, kept 24 hours (D1, D2) | The same rows that are delivered live |
| Client | A small reader on `fetch` in `apps/web/src/api/stream.ts` (D10) | Sends the token in a header, which the browser's `EventSource` cannot |
| Screen updates | The event names what changed; the browser reads it again and hands it to the store (D4) | Nobody is sent more than they may read |

The first plan named `sse-starlette`, Redis and `@microsoft/fetch-event-source`. None of the three is used: see the decision changes.

## 4. Architecture

```
Request transaction ──▶ outbox_events rows ──▶ trigger: NOTIFY opsdesk_outbox (delivered at commit)
Relay (one in every API process, its own LISTEN connection)
        └─▶ SELECT publish_outbox(): numbers the committed rows in commit order
              └─▶ NOTIFY opsdesk_events with the company's id
Hub (in every API process) wakes the open streams of that company
GET /api/v1/stream (SSE) ──▶ reads "events after N" from outbox_events ──▶ browser
Browser: stream reader ──▶ event router (api/live.ts) ──▶ reads the changed thing ──▶ store
```

- Event on the wire: SSE `id` is the event's number, `event` its type, `data` is `{ type, at, data: { id, actor, agentId, taskId } }`.
- A notification only means "look again". A stream always reads from the table, so a lost notification delays an event (the relay also looks every 5 seconds) and never drops one.
- Replay: the browser sends `Last-Event-ID`; the stream first sends what came after it, then `ready`. A position older than what is kept (24 hours) gets `reset`, and the browser loads everything again.
- No gap at the start: the browser reads `GET /api/v1/stream/position` before it loads the company's data and opens the stream from that position.
- A ping comment every 15 seconds keeps proxies open. A browser that hears nothing for 45 seconds opens a new stream.
- Auth: the session token in a header. The server ends every stream after 10 minutes, so the next one carries a fresh token and membership is checked again (it is also checked on every read).

### Decision changes (made while building)

| # | The plan said | What was built | Why |
| --- | --- | --- | --- |
| D1 | Redis Pub/Sub for fan-out, a Redis Stream for replay | PostgreSQL `LISTEN/NOTIFY` for fan-out, the `outbox_events` table for replay | The owner's instruction: no Redis. It is also one service fewer on an 8 GB machine, and the events are in PostgreSQL already |
| D2 | Event ids are UUIDv7, and replay is "everything after this id" | Committed events get a number (`seq`) from the SQL function `publish_outbox()`, one caller at a time. Replay is "everything after this number" | Ids and timestamps are given when a row is written, not when it commits. A transaction that commits late would land before a position that a browser already passed, and be skipped for good |
| D3 | A relay that publishes each event's content to a channel | The relay only numbers the rows and says which company has news. Each stream reads its events from the table in a short transaction | One code path for live delivery and replay. `NOTIFY` payloads are small and are dropped for a listener that is away; "look again" cannot lose anything |
| D4 | Events carry the changed data, and handlers patch the TanStack Query cache | Events carry ids. The browser reads the thing again through its normal endpoint and gives it to the Zustand store (`receive…` actions). The exception is `activity.created`, which carries its line | The store is the browser's copy since Phase 06 (its D1). Reading through the endpoint means row-level security and permissions decide what a person sees, exactly as on first load. An event can arrive twice or late and the result is the same |
| D5 | One event per action | One event per thing an action changes (`Journal.also`). A decision sends `approval.decided`, `task.updated` and `activity.created`. New events: `member.joined`, `invitation.revoked`. Chat events go only to the chat's owner (`outbox_events.user_id`) | The browser refreshes by id, so every changed thing must be named. Chats are private to a person |
| D6 | `sse-starlette` | A plain `StreamingResponse` over our own generator (`follow` in `modules/system/live.py`), which formats the events and sends the pings | No extra dependency for some thirty lines. FastAPI's own `EventSourceResponse` was tried first: when a browser left while an event was waiting to be sent, its keep-alive task wrote to a closed stream and every such disconnect was logged as an unhandled error |
| D7 | Replay or "tell the client to refetch" | Both, as two stream events: `ready` (you are up to date, at this position) and `reset` (your position is too old, load again) | The browser needs to know when it is current, to show the connection state and to make up for a read that failed |
| D8 | (not in the plan) | A stream gives its database connection back before it starts waiting. It ends after 10 minutes, when its reader is no longer a member, and when the process is told to stop. A read is finished even when the browser leaves in the middle of it | An open stream must not hold a pooled connection. Without the stop rule, uvicorn waits forever on shutdown ("Waiting for connections to close"). A read cut off halfway left its connection to be closed by force |
| D9 | Step 5: typing indicators and streamed tokens for chat | Moved to Phase 10 | Nothing produces them until agents answer for real |
| D10 | `@microsoft/fetch-event-source` | A reader of about 150 lines on `fetch` | The library is unmaintained since 2021. Ours takes a fresh token on every attempt, holds no connection in a hidden tab (browsers allow about six per site), backs off from 1 to 30 seconds, and is easy to test |
| D11 | (not in the plan) | A live update waits for this browser's own saves to the same thing, then reads (`saving`, `savesSettled` in the store) | Otherwise an event about an older state could overwrite what the person just did, for a moment |
| D12 | The board's filtered, paged reads (from Phase 06, D16) | The first load reads every open task, the newest 100 finished ones, the requests that wait, and `GET /tasks/summary` for totals. "Show older tasks" loads the next page; the search asks the server when not everything is loaded; a task that something points at, and its decided requests, load on demand | Open work must all be visible. Finished work only grows, so that is the list to page |

## 5. Implementation steps

1. Outbox relay (in the API's lifespan for now; a separate process later).
2. Numbering and notification in PostgreSQL (`publish_outbox`, the trigger), and the hub that wakes streams (D1 to D3).
3. `/stream` endpoint with tenant check, pings, replay.
4. Frontend: `followCompany()` started by `WorkspaceGate` once a company has loaded; one handler per kind of event (D4).
5. Typing indicators and streamed tokens for chat: moved to Phase 10 (D9).
6. Connection status in the header (live / reconnecting).
7. Paged board reads (D12).

## 6. Testing and definition of done

- Backend: test client consumes stream, triggers mutation, receives event; tenant B never receives A's events.
- Frontend: handler unit tests with synthetic events.
- E2E: two browser contexts; approve in one, the other updates within 1 s.

## 7. Dependencies and prerequisites

- Phase 06 outbox. Rows are written with every change; this phase adds the relay that numbers them and deletes them after 24 hours.
- Carried from Phase 06 (its D16): the board's filtered, paged reads (D12).
- Redis is not needed (D1).

## 8. Scalability and extensions

- SSE connections are cheap with async Python. Each API process holds one extra database connection (the relay's `LISTEN`), outside the pool, and each stream uses a pooled connection only for the moment of a read.
- `LISTEN` needs a direct connection. Behind a transaction-mode pooler (PgBouncer, some managed poolers) point `listen_database_url` at the database itself (Phase 18).
- Every event wakes the streams of one company, and each reads the table once. That is fine for hundreds of open windows per company. If one company outgrows it, the hub is the place to share one read between its streams.
- `publish_outbox()` runs one caller at a time. It numbers rows in batches, so it keeps up with far more writes than this product makes; a busier system would move numbering to a logical-replication reader.
- Move to WebSockets only when the client must push frequent messages (for example several people editing one workflow).
- For very large fan-out, a managed service (Ably, Pusher) or NATS can take the hub's place without client changes.

## 9. Outcome (as delivered)

### What exists

- **Numbered events** (migration `0005_live_events`): `outbox_events.seq` and `user_id`, the single-row table `outbox_position`, the functions `publish_outbox()` and `trim_outbox(keep)` (the API's role may run them and nothing else on that table), and the trigger that notifies on insert.
- **Relay and hub** (`modules/system/live.py`): the relay listens on its own connection, numbers new rows, looks again every 5 seconds in case a notification was lost, reconnects when its connection drops (and then wakes every stream), and deletes events older than 24 hours every 10 minutes. The hub wakes the streams of a company.
- **Endpoints**: `GET /api/v1/stream` (SSE; `Last-Event-ID`; events `ready` and `reset`), `GET /api/v1/stream/position`, `GET /api/v1/approvals/{id}`, `GET /api/v1/approvals?taskId=`, `GET /api/v1/tasks/summary`.
- **Every action names what it changes** (`Journal.record`, `Journal.also`), and the activity line travels with its event.
- **Web app**: `api/stream.ts` (the reader and its reconnect rules), `api/live.ts` (what to read again for which event, several events about one thing gathered into one read, a full reload when a read failed or the server says `reset`), the store's `receive…` actions, and the header's status: a green dot while live, "Reconnecting…" when the connection is lost, "Reload to see changes" when the server refuses the stream. A person whose role changed or who was removed has their account read again.
- **Paged board** (D12): totals on the board come from the server for finished tasks, a line under the board says how many finished tasks are loaded and offers the next page, and a chat message's task link loads a task that is not on the board.
- **Fixed on the way:** messages to one chat are now sent in the order they were written.
- **Tests:** 496 pytest tests (99% coverage). The new ones cover numbering in commit order (also for a transaction that commits late, and for two relays at once), what the API's role may and may not do to the position, trimming, what a reader gets (its company, its own private events, `reset`), the relay (a notification, the periodic look, reconnecting after its connection was killed), stopping on a signal, and the stream over HTTP: missed events then `ready`, another company's events never, a chat only to its owner, pings, a browser that leaves. 219 Vitest tests: the stream reader (events in pieces, reconnect from the last event, back-off, a hidden tab, silence), one test per kind of event in `live.ts`, waiting for a save, dropping a read after a switch of company, the store's `receive…` actions, older tasks and search, the header's status. 11 Playwright tests against the real API, three of them new: a task added in one window shows in another and its cancellation shows back, an approval given in one window closes the request in the other, and a window that was cut off catches up. `just ci` passes locally.

The end-to-end tests give a change 1 second to show in the other window after the server has saved it, and pass on the development machine.

Not verified: behind a corporate proxy and in the Tauri webview (no such environment yet; the stream is plain HTTP with pings, which is what both need), the CI workflow on GitHub (nothing has been pushed), and sign-in with Clerk (Phase 04): the stream sends the same token as every other request.

### Left open for later phases

- **Nothing changes by itself yet.** Events come from people's actions. Running tasks (Phase 08) will write the same events, and the screens will follow without more work here.
- **Typing indicators and streamed answers in chat** (Phase 10, D9).
- **`integration.*` events**: the browser handles them, and nothing sends them until integrations can be changed (Phase 12).
- **Usage numbers** in settings are not live; they load with the company (Phase 15).
- **"Completed today" on the board's tile** counts the loaded tasks, so it stops at 100 on a very busy day. Agent status and the agents' own counters are still partly worked out in the browser (Phase 08).
- **Long lists are not virtualised.** Loading older tasks page after page adds them all to the page. Fine for thousands, not for hundreds of thousands.
- **A hidden tab holds no connection**, so nothing can notify a person there. In-app and other notifications are Phase 16, which needs its own delivery.
- **`listen_database_url` behind a connection pooler** (Phase 18, see section 8).
