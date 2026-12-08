# Phase 10: Chat with agents

> Status: **Proposed** · Depends on: 09 (and 07 for streaming) · Estimated effort: 4–5 days

## 1. Goal

The Chat screen becomes a real conversation: the user messages one or more agents, agents answer with streamed text, ask clarifying questions, and turn requests into tracked tasks (as the prototype simulates with `sendChat`).

## 2. Requirements

**Functional**
- Send to one or many agents; attachments (Phase 11).
- Streamed replies token by token; typing indicator per agent.
- Agent decides: answer directly, ask a question, or create a task (linked via `taskId` on the message).
- Chat history persisted per user; rename/delete chats.
- Agents can answer questions about task status ("what's waiting on me?").

**Non-functional**
- First token < 2 s.
- Conversation context bounded (summarise older turns).
- Same tool permissions and approval rules as workflows.

## 3. Tech stack

- LangGraph conversational graph with checkpointer (`langgraph-checkpoint-postgres`) keyed by chat id. Phase 09 did not take LangGraph (its D1): decide again here, and use the runtime's `ChatModel` and `ModelRouter` either way.
- Streaming: LLM token stream → API → SSE (`chat.token` events) or a dedicated streaming response (`text/event-stream`) for the request.
- Frontend: existing `Chat.tsx`; incremental rendering; Markdown rendering via `react-markdown` + sanitisation.

## 4. Architecture

```
POST /chats/{id}/messages {text, agentIds, attachmentIds}
  → persist user message
  → for each agent: start short-lived activity/stream (not a long workflow)
       graph: understand intent → (answer | clarify | create_task tool)
       create_task tool → POST /tasks internally → Temporal workflow (Phase 08)
  → tokens streamed via SSE chat.token {chatId, agentId, delta}
  → final agent message persisted with taskId if created
```

- Chat replies run as **direct streaming calls in the API worker pool** (low latency); anything long-running becomes a task in Temporal.
- Multi-agent messages run agents in parallel; replies ordered by completion.

## 5. Implementation steps

1. Conversational graph with tools: `create_task`, `get_task_status`, `list_pending_approvals`, `search_activity`.
2. Postgres checkpointer; history summarisation node.
3. Streaming endpoint + SSE events; cancellation when user navigates away / presses stop.
4. Frontend: render deltas, typing state from events, stop button, error retry.
5. Link task chips in messages to the task drawer (already in UI).

## 6. Testing and definition of done

- Graph tests with fake model producing tool calls.
- API streaming test.
- E2E: "Please post the invoice from Shree Balaji" → agent replies, task appears on Board live.

## 7. Dependencies and prerequisites

- Phase 09 runtime, Phase 07 SSE; Phase 11 for attachments.

## 8. Scalability and extensions

- Voice input/output; WhatsApp/email as chat channels (same graph, different adapter).
- Shared team chats and @mentions.
- Long-term memory per company (preferences, vendors) with `pgvector`.
