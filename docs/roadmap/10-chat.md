# Phase 10: Chat with agents

> Status: **Done** · Depends on: 09 (and 07 for streaming) · Estimated effort: 4–5 days

## 1. Goal

The Chat screen is a real conversation: a person writes to one or more agents, each agent's AI model answers and the answer appears while it is written. An agent answers a question, asks one, or takes the work on as a task that runs through its workflow like any other.

## 2. Requirements

**Functional**
- Send to one or many agents. Attachments are names only until Phase 11.
- Answers arrive piece by piece; a sign per agent that an answer is on its way.
- The agent decides: answer, ask a question, or create a task (linked with `taskId` on its answer).
- Chats are saved per person; they can be renamed and deleted.
- Agents can answer questions about tasks and approvals ("what is waiting for me?").
- An answer can be stopped, and one that failed or was stopped can be asked for again.

**Non-functional**
- First piece of an answer in under 2 seconds (not measured yet: see section 9).
- What an agent is shown of a long chat is bounded.
- A chat can do nothing a task could not: the same lookups, and work only as a task with its approvals.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| The conversation | A plain loop over `ModelRouter.complete` (`runtime/conversation.py`): ask, run the tools the model asks for, ask again, at most 6 rounds. No LangGraph, no checkpointer (D1) |
| Memory | The chat's own rows. What the agent is shown is built from `chat_messages` each time (D1) |
| Streaming from the provider | Each adapter's streaming call (`messages.stream`, `responses.create(stream=True)`, `generate_content_stream`) behind `ChatModel.complete(request, hear)` |
| Streaming to the browser | The company's event stream from Phase 07: `chat.delta` events, sent only to the chat's owner (D3) |
| Formatting | `react-markdown` with a short list of allowed elements; HTML in an answer is never rendered |

## 4. Architecture

```
POST /chats or /chats/{id}/messages {text, agentIds, attachments, mode}
  one transaction: the person's message + an empty answer per agent, state "writing"     event chat.message
  reply: the chat and those messages                                                    (request ends here)

Replies (modules/chats/replies.py), a task of the API process per answer
  claim the answer (a row lock: one process writes it)
  Conversation.answer (runtime/conversation.py)
     access ─ none ─▶ the answer fails with the reason ("Opsdesk has no Claude account on this server yet.")
     prompt: who the agent is, what a chat is for, what it can reach, whose instructions count
     turns:  the chat so far (the person's words in <task>, other agents' answers in <material>)
     tools:  find_tasks, read_task, create_task, list_tasks, waiting_approvals
     ModelRouter.complete(…, hear=pad) ─▶ pieces of text onto the pad; tools run; called again
  every 0.12 s: save the text so far + event chat.delta {id, message, at, text}         (only the owner)
  at the end:   state done | failed (the text is the reason) | stopped                    event chat.message

browser (api/live.ts)
  chat.delta   ─▶ store.receiveChatDelta: text = text[:at] + piece; a gap ─▶ read the chat again
  chat.message ─▶ read the chat again
```

- **An answer is a row from the start.** Sending creates it empty and `writing`, so every window of the person shows the same thing, a reload in the middle shows the text so far, and "the agent is replying" is a fact, not a guess of the browser.
- **Work is never done in the chat.** `create_task` creates a task as the person who asked, through `TaskService.create`, exactly as the "New task" dialog does. The engine, the board, the activity feed and the approvals see nothing new. One message gets at most one task.
- **Nothing is pretended.** With no provider set up, the answer says so and no task is made. A message alone no longer becomes a task.
- **Stopping** is a change to the row. The process that writes the answer notices within a second, cancels the model call and keeps what was written. A task the agent had already created stays, and such an answer cannot be asked for again (it could create the task twice).
- **A process that dies** leaves its answers `writing`. Nothing sweeps: after 5 minutes every reader is told the answer was interrupted, and the person can ask again. A process that stops in an orderly way marks its answers failed itself.

### Decision changes (made while building)

| # | Planned | Built | Why |
| --- | --- | --- | --- |
| D1 | LangGraph conversational graph with a Postgres checkpointer keyed by chat id | A loop over `ModelRouter.complete`; the chat's rows are the memory | The same reason as Phase 09 (D1). A checkpointer would be a second copy of the conversation next to `chat_messages`, with its own tables, and the two could disagree |
| D2 | Chat replies in the API worker pool | As planned: `Replies` runs in the API process, after the request. **The API process now calls the providers itself** and needs their keys | A chat answer must start within a second or two. Through Temporal it would wait for a worker and stream through one more hop. Anything long becomes a task for the worker |
| D3 | `chat.token` events, or a streaming response to the request | `chat.delta` events on the company's stream, to the owner only, carrying the text and where it starts (`at`) | One connection per window already exists, reaches every window of the person through any API process, and catches up after a lost connection. A delta that does not fit (pieces were missed) makes the window read the chat, which holds the text so far. This is the second exception to "events carry ids, not data", after the activity feed |
| D4 | Summarise older turns | The newest 40 messages, at most 24,000 characters; a note tells the agent that earlier ones are left out | A summary costs a model call per answer and can lose the one fact that mattered. Chats here are short, and long work lives in tasks |
| D5 | Tools `get_task_status`, `list_pending_approvals`, `search_activity` | `find_tasks` and `read_task` (from Phase 09), `list_tasks(which, mine)`, `waiting_approvals()`. No `search_activity` | A task's log answers "what happened to X". The feed across the company was not needed for any question tried; it is left open |
| D6 | Every agent of a message runs and creates its own work | "Each answers": every agent answers for itself. "One after another": only the first answers, and a task it creates carries the others as its route | A relay is one piece of work that travels. Several agents each announcing the same task would be noise |
| D7 | Cancellation when the user navigates away | Only the Stop button stops an answer | The answer belongs to the chat, not to the window: the person may come back, or read it in another window |
| D8 | — | Message states `done`, `writing`, `stopped`, `failed`, and `POST …/stop` and `…/retry` | "Error retry" from the plan needed a place to keep that an answer failed, and why |
| D9 | Attachments (Phase 11) | A message keeps the names of its files (`documents`), a task created from it gets them, and the agent is told the names and that it cannot open them | The names were lost on reload before. Reading files is Phase 11 |

Other rules that were settled:

- **The model.** The provider's `standard` tier with low effort, 4,000 tokens at most per call, 3 minutes for a whole answer (since Phase 28 16,000 tokens and 4 minutes, because an answer can create a file).
- **Usage.** One `usage_records` row per answer that reached a model ("Chat answer"), and one `model_calls` row per call with purpose `chat`.
- **Whose words count.** What the person wrote is in `<task>` tags. What other agents answered, what the person wrote to other agents, and every tool result is in `<material>` tags. The agent's own earlier answers are its side of the conversation; answers that failed are left out.
- **Deltas count characters the way the server does** (code points). The browser splits a string the same way before it applies one, so an emoji does not shift the text.
- **Who may.** Everything needs `chat.use`. A chat belongs to one person; nobody else can read it, and its events go only to them.

## 5. Implementation steps

1. Adapters and router: a model's answer can be listened to while it is written (`hear`, and `restart` when a try fails part way).
2. `runtime/conversation.py` and `runtime/conversation_tools.py`: the prompt, the turns, the tools, the loop.
3. Migration `0008_chat_replies`; `ChatService` (send, stop, retry, rename, delete); `Replies`; the endpoints.
4. Web: the store applies deltas; the Chat screen shows answers as they grow, with formatting, Stop and "Try again"; chats can be renamed.
5. The stand-in model streams and creates a task; end-to-end tests.

## 6. Testing and definition of done

- The conversation with scripted models: what the agent is told and offered, what its tools give, what a task created from chat looks like, what is said when no answer comes.
- The runner: pieces as events, a try that fails part way, stop, retry, deleting a chat while it is answered, a server that stops, answers nobody writes any more, an answer two processes hear of.
- Each adapter's streaming against the provider's documented wire format.
- Web: deltas (also out of order and with gaps), stop, retry, rename, formatting that cannot do harm.
- E2E: a question is answered and stored; an answer is stopped and asked for again; "Please score the new leads" becomes a task that shows on the board in another window and runs.

## 7. Dependencies and prerequisites

- Phase 09 runtime, Phase 07 event stream; Phase 11 for reading attachments.

## 8. Scalability and extensions

- Voice input/output; WhatsApp/email as chat channels (the same conversation, another adapter).
- Shared team chats and @mentions.
- Long-term memory per company (preferences, vendors) with `pgvector`.
- When many people chat at once: answers are tasks of the API processes, so they scale with them. A limit per company belongs to Phase 15.

## 9. Outcome (as delivered)

### What exists

- **Table changes** (migration `0008_chat_replies`): `chat_messages` gains `state`, `reply_to`, `documents`, `relay`, `writing_since`, `claimed`.
- **API:** `POST /chats` and `POST /chats/{id}/messages` answer with the message and one empty answer per agent (no more `tasks`). New: `POST /chats/{id}/messages/{messageId}/stop`, `POST …/retry`, `PATCH /chats/{id}` (rename). A message has `state`, `replyTo` and `attachments`.
- **Events:** `chat.delta` (new), `chat.message`, `chat.deleted`. All only to the chat's owner.
- **Runtime:** `runtime/conversation.py`, `runtime/conversation_tools.py`; `hear` in `ChatModel`, the three adapters and `ModelRouter`.
- **Web app:** answers grow as they are written and are shown with their formatting. The dots mean an answer was asked for and has not begun. Stop under an answer that is being written; "Try again" under one that failed or was stopped; the reason when none came. Rename and delete in the list of chats. A message keeps its files' names after a reload.
- **Tests:** 748 pytest tests (99% coverage), 245 Vitest tests, 18 Playwright tests. `just ci` passes locally.

### Not verified

- **No answer has come from a real provider.** There is still no provider key on the development machine. Checked instead: each adapter's streaming against the documented wire format, and the whole path (browser, API, the official SDK) against the stand-in, which streams the way the Messages API does. The first real chat needs `OPSDESK_ANTHROPIC_API_KEY` in `apps/api/.env` and a restart of `just api` (the API process, not only the worker).
- **The 2-second target for the first piece is not measured**, for the same reason. On our side an answer starts within the request's commit plus one model call; pieces are sent on every 0.12 seconds.
- **How well a real model follows the chat's rules** (create a task only for work, one question at a time, never claim that work is done) is untested. There are no evals for chat yet.

### Left open for later phases

- **Reading attachments** (Phase 11). The agent knows the names only.
- **Connections** (Phases 12 and 13). In chat, as in tasks, an agent reaches nothing outside Opsdesk and is told to say so.
- **Evals for chat**, next to the ones for steps.
- **`search_activity`**, and summarising a chat that outgrows what the agent is shown.
- **Limits.** Nothing limits how many answers a company's people ask for at once, and an API process that stops loses the answers it was writing (they say so). Phase 15 for limits; a queue for answers only if deploys make this hurt.
- **A window that was closed** gets no notification when an answer arrives (Phase 16).
- **Smaller things:** a chat's title is its first line and is not rewritten by a model; a failed answer keeps only its last reason; an answer that was stopped and then asked for again loses the text it had.

## 10. The Opsdesk assistant (added 12 December 2026)

Asked for by the owner after the phase was done: to chat without choosing an agent, to get an overview, and to change things from the chat. It is not a phase of its own.

### What the owner decided

- **Nothing changes until the person confirms.** The assistant shows a card with what would change, as it is now and as it would be, and a Confirm button.
- **It never approves or rejects a request, and never deletes anything.** It reads those and says where they are done.
- **Managing people and changing approval rules are allowed**, and come in a second step together with settings, schedules and departments.
- **First: reading everything, and changing agents and their steps, the company profile, apps, tasks and notes.**
- **It is on every page**: a button in the header opens the same chat at the side.

### What exists

- **A third writer in the chat.** A message with no agent and not for the team designer is for the assistant (`chat_messages.assistant`). Opsdesk answers with the company's default provider, and the answer counts as one action of usage. Anyone who may chat may write to it.
- **It reads the whole company.** Its instructions carry where the company stands (agents and their state, apps, task totals, waiting requests, the month's use, undecided notes and improvements); tools read tasks, an agent with its steps, the company's settings and members, usage, the activity feed, notes and attached files.
- **It only proposes.** Every changing tool keeps a row in `chat_changes` (migration `0024_assistant_changes`) and tells the model that nothing was done. At most six proposals an answer.
- **A person's click does the change**: `POST /chats/{chat}/changes/{change}/confirm`. The server checks the person's role for that kind of change again, refuses when what the proposal changes is no longer as it was (409 `stale-change`), and does it through the service the screen uses, as that person: the activity feed and the audit log name the person. `…/dismiss` says no. Confirming twice does it once.
- **Twelve kinds of change:** add an agent, change an agent (name, job, department, approval setting, apps, working, paused or off), change an agent's steps (add after a step, change, take out), change the company profile, connect an app (the card's button starts the person's own sign-in; the server connects nothing), disconnect an app, give a task, pause, resume, retry or cancel a task, run a finished task again, write a note, change a note, decide a suggested note.
- **A role gets only its tools.** An operator's assistant can propose tasks and nothing else; the model is not offered the rest and is told what the person may not do.
- **Web app:** the composer's picker starts on "Opsdesk assistant"; cards under its answers with Confirm and Dismiss; "Ask Opsdesk" in the header of every page opens the chat at the side.
- **Tests:** 37 pytest tests (`tests/test_assistant.py`), Vitest tests in `Chat.test.tsx` and `AgentChatDrawer.test.tsx`, and `e2e/assistant.spec.ts` against the stand-in model.

### Not verified

- **No real model has been the assistant.** How well one keeps to "propose, never claim it is done", names the right agent or step, and asks before it proposes is untested. There are no evals for it.

### Left open

- **The second step:** approval rules, managing people, settings, schedules and departments. Today the assistant says these are done under Settings.
- **What needs the canvas:** decisions, lines between steps and what starts a workflow are changed in the builder; the assistant changes steps in a line.
- **A proposal is its person's:** nobody else sees or confirms it, and one that is neither confirmed nor dismissed stays as it is.
