# Phase 07: Real-time updates

> Status: **Proposed** · Depends on: 06 · Estimated effort: 2–3 days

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
| Transport | **Server-Sent Events** via `sse-starlette` | One-way, auto-reconnect, `Last-Event-ID` resume, plain HTTP |
| Fan-out between API instances | **Redis Pub/Sub** (or Redis Streams for replay) | Light, fast. Alternative for zero extra infra: Postgres `LISTEN/NOTIFY` |
| Client | `@microsoft/fetch-event-source` (supports auth headers, unlike native `EventSource`) |
| Cache updates | `queryClient.setQueryData` / targeted `invalidateQueries` |

## 4. Architecture

```
Service tx → outbox_events → relay (async task) → Redis channel company:{id}
API instance(s): GET /api/v1/stream (SSE) → subscribe company:{id} → push events
Browser: fetch-event-source → event router → TanStack Query cache patches
```

- Event envelope: `{ id (ULID/UUIDv7), type, companyId, at, data }`.
- Replay: keep last N minutes in a Redis Stream; on reconnect with `Last-Event-ID`, send missed events or tell client to refetch.
- Heartbeat comment every 15 s to keep proxies open.
- Auth: short-lived token in header; re-connect on token refresh.

## 5. Implementation steps

1. Outbox relay worker (in API lifespan for now; separate process later).
2. Redis publisher/subscriber module.
3. `/stream` endpoint with tenant check, heartbeat, replay.
4. Frontend `useLiveEvents()` hook mounted once at app root; per-type handlers patch the cache.
5. Typing indicators and streamed tokens for chat (used in Phase 10).
6. Connection status indicator in the header (connected / reconnecting).

## 6. Testing and definition of done

- Backend: test client consumes stream, triggers mutation, receives event; tenant B never receives A's events.
- Frontend: handler unit tests with synthetic events.
- E2E: two browser contexts; approve in one, the other updates within 1 s.

## 7. Dependencies and prerequisites

- Phase 06 outbox. Rows are written with every change; this phase adds the relay that publishes them and removes delivered rows.
- Carried from Phase 06 (its D16): the board's filtered, paged reads. The first load still fetches every task and approval.
- Redis running locally.

## 8. Scalability and extensions

- SSE connections are cheap with async Python; scale API horizontally, Redis does fan-out.
- Move to WebSockets only when the client must push frequent messages (e.g., collaborative builder editing).
- For very large fan-out, a managed service (Ably, Pusher) or NATS can replace Redis without client changes.
