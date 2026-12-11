# Phase 22: Agent contextual actions and chat drawer

> Status: **Done** (11 December 2026), smaller than proposed: see sections 9 and 10 · Depends on: existing Phase 05 (API reads), 06 (mutations), 07 (SSE), 10 (agent chat) · Priority: **Medium / UX quick win**

## 1. Goal

Make it easy for a user to interact with an agent from the task/agent view without navigating away from the current screen. When the user hovers over an agent card/row, show a contextual action button. Clicking it opens a small menu with actions such as **Chat with this agent**, **Edit agent**, and **View activity**. Selecting Chat opens a right-side drawer scoped to that agent.

## 2. User experience

### Hover and contextual menu

- On desktop hover, reveal a three-dot/action button without shifting the card layout.
- A normal left click opens a menu; do not require right-click.
- On touch devices, show the action button persistently or expose actions through a clearly labeled menu.
- Menu options are permission-aware:
  - Chat with this agent.
  - Edit agent (owner/admin or allowed role).
  - View agent activity.
  - Pause/Resume (if allowed and supported by current lifecycle).
  - View configuration/details.
- Do not show disabled actions as if they are executable. Explain missing permissions or state.

### Agent chat drawer

- Opens from the right without navigating away from the current task/agent screen.
- Header shows agent name, department, status and close/minimize action.
- Conversation is scoped to the selected `company_id` and `agent_id`.
- Support streaming responses, stop generation, retry, attachments when supported, and task links.
- Include an explicit **Use current task as context** control when opened from a task. Default it on only when opening from that task's own context; show what task is attached.
- Do not automatically inject all previous tasks or unrelated chats.
- On narrow screens, convert the drawer to a full-screen chat page/sheet.

## 3. Architecture

Reuse the existing Phase 10 chat implementation and SSE event types. This is primarily a new entry point and context mode, not a second chat engine.

```text
Agent card / agent row
       |
       v
Context menu
   ├─ Edit → existing agent editor route/dialog
   ├─ Activity → existing activity/task view
   └─ Chat → AgentChatDrawer(agentId, optional taskId)
                      |
                      v
              Existing chat API + SSE
                      |
                      v
              LangGraph agent chat runtime
```

## 4. API and data

Prefer reusing existing `chats`, `chat_messages` and Phase 10 endpoints. If missing, add:

- `POST /agents/{agent_id}/chats` to create or open a conversation scoped to an agent.
- `GET /agents/{agent_id}/chats` to list the user's conversations with that agent.
- `POST /chats/{chat_id}/messages` with optional `context_refs` containing an explicitly selected `task_id` or attachment IDs.

Persist `agent_id` and a context mode/reference on the chat. Validate that the agent, chat, task and user all belong to the same company and that the user can access the referenced task.

## 5. Frontend implementation

- Create reusable `AgentActionMenu` and `AgentChatDrawer` components.
- Keep drawer open state, selected agent ID and optional task reference in UI state (Zustand is appropriate for UI-only state).
- Use TanStack Query for conversation history and existing SSE streaming for live deltas.
- Preserve message draft when the drawer is temporarily minimized, but clear it on sign-out/company switch.
- Avoid loading every agent's full conversation list when rendering the task board.
- Use portal/layering carefully so menu and drawer are not clipped by cards or columns.

## 6. Accessibility and responsive behaviour

- Menu can be opened by keyboard and touch, not hover alone.
- Correct focus management, escape-to-close, focus return and screen-reader labels.
- Respect reduced motion.
- Ensure chat composer, messages and send button fit small screens.

## 7. Security

- Re-check `agents.read`, `agents.edit`, `chats.create` and task access server-side.
- Tool permissions are inherited from the agent's authorized tool allow-list and current approval policy, not from the drawer UI.
- Context references must be validated for company/agent scope.
- Never expose hidden reasoning or provider secrets in chat messages.

## 8. Testing and definition of done

- Menu opens by click, keyboard and touch.
- Edit is hidden/disabled for unauthorized roles and API rejects direct unauthorized requests.
- Chat drawer opens for the correct agent and streams responses.
- Task context is included only when explicitly attached and is visible to the user.
- Company switching closes/reset the drawer and does not leak messages.
- Responsive, focus and screen-reader checks pass.

## 9. Decision changes (11 December 2026)

This document was written without the code at hand. Before building, the code was read against it. What was found, and what was decided:

| Proposed | Decided | Why |
| --- | --- | --- |
| A new action button on agent cards and rows, revealed on hover | The board's columns already had a menu per agent ("… options"): it got "Chat with agent". The cards on the Agents page got a menu of the same kind, always visible | A button that shows only on hover does not exist on a touch screen, and a second menu on the board would be one too many |
| Menu: chat, edit, view activity, pause or resume, view configuration | Chat with agent, Edit agent (View agent for people who may not edit), Pause or Resume agent. No "View activity" | Each person sees only what they may do, and nothing that would not work (no chat with an agent that is switched off). An agent's activity is its column on the board; there is no screen of its own to open |
| `POST /agents/{id}/chats`, `GET /agents/{id}/chats`, `agent_id` and a context mode on the chat | No new endpoint and nothing new on the chat. The drawer sends to the endpoints of Phase 10 with the one agent | A chat in Opsdesk is not tied to an agent: each message names who it is for. A chat started in the drawer is an ordinary chat and is in the list on the Chat page |
| The drawer opens the conversation with this agent | It goes on in the chat it started for as long as the page is open, and offers "Start a new chat". After a reload it starts a new one; the earlier one is on the Chat page | Finding "the" chat with an agent would need the tie that was left out above. A fresh chat is also the cheaper one: it sends no long history |
| `context_refs` with task and attachment ids | One optional `taskId` on a message, kept in `chat_messages.about_task_id` | Files already travel with a message (Phase 11). A task is the only other thing a person points at |
| Task context is put into the conversation | The agent is told which task the person is looking at and to read it with `read_task`, a tool every agent has had since Phase 09. Attached a second time, it is told only that the task may have changed | The task is read when it is needed and as it is then, not copied into the prompt as it was. The task's title is a person's words, so it is fenced as content |
| "Use current task as context" control | A checkbox above the message, "Ask about ACC-104: …", ticked when the drawer was opened from that task and absent when it was opened from an agent. The sent message shows "About ACC-104" | As proposed |
| Minimise the drawer, keep its draft | The drawer closes. A draft is kept while it is open, also across "Start a new chat" | A minimised chat needs a place on every screen. Reopening the drawer shows the conversation again |
| TanStack Query for the history | The store, as on the Chat page | The answer arrives piece by piece into the store (`chat.delta`); a second copy of the chat would not follow it |
| `agents.read`, `chats.create` | `chat.use`, the permission the chat has had since Phase 10 | Opsdesk has no such permissions |

## 10. Outcome (as delivered)

### What exists

- **A chat with one agent beside the work** (`AgentChatDrawer`): a drawer on the right, over the board, the list of agents or an open task. The page behind stays where it was; closing the drawer gives it back. The header shows the agent, its department and its status, and offers a new chat, the same chat on the Chat page, and close. The answer arrives as it is written and can be stopped and asked for again, files can be attached, and a task the agent creates is linked, all as on the Chat page: it is the same thread and the same composer.
- **Where it opens from:** "Chat with agent" in the menu of a board column and of an agent's card, and "Chat about this task" in the task drawer. Only for people who may chat, and only for agents that are switched on.
- **A message about a task.** Opened from a task, the composer has "Ask about REF: title", ticked. The message then names the task (`taskId`), the agent is told which task it is and reads it, and the message shows "About REF", which opens the task. Unticked, the message is about nothing but its words.
- **The agent's card has a menu**: Chat with agent, Edit agent or View agent, Pause agent or Resume agent.
- **API:** `POST /chats` and `POST /chats/{id}/messages` take an optional `taskId` (422 when the task is not the company's or is gone, or together with `designer`); a chat message has `aboutTaskId`.
- **Table** (migration `0020`): the column `chat_messages.about_task_id`.
- **Tests:** one new pytest test (`test_a_message_about_a_task_tells_the_agent_which`: what the agent is told the first and the second time, that the title is fenced, another company's task), 7 new Vitest tests (`AgentChatDrawer.test.tsx`: opening from the menu, going on in one chat, the task checkbox, what each role is offered, pause and resume, closing on a change of company), and one Playwright test that opens the chat from a task and sees the agent read that task.

### What changed for people who used the app before

- **The board's agent menu has a first entry, "Chat with agent"**, and the Agents page a menu on each card.
- **The task drawer has a "Chat about this task" button** beside the task's reference.
- **Every chat message in the API has one more field**, `aboutTaskId`.

### Changed after the owner's first trial (11 December 2026)

The owner found the open task overloaded: everything on one screen, side by side. It now has tabs (Overview, Steps, Files, Activity, Chat), and the chat about a task is its Chat tab, not a second drawer over the first:

- **The "Chat about this task" button is gone.** The task's Chat tab shows the same conversation (`AgentConversation`, which `AgentChatDrawer` shows too), with "Ask about REF: title" ticked.
- **A task's tab has a chat of its own** for the page load (`agentChatIds` under `agentId:taskId`), so the chat about one task does not go on in the chat about another. The agent's drawer keeps its own, under the agent's id.
- **`openAgentChat` takes the agent only**, and `agentChat` no longer holds a task: the drawer is opened from an agent's menu, never from a task.
- **Tests:** the Vitest test of the task checkbox and the Playwright test open the task's Chat tab.
- **The Result has three actions.** "Copy" (the answer and what the agent noted), "Chat about it" (opens the task's Chat tab with the cursor in its box) and "Run again", for a completed or rejected task: the person writes what should be different, and, when the task went through several agents, says which one does it again. The server side is `POST /tasks/{id}/again`; the agent is told the note word for word, and still has what was found the first time.
- **A hand-off's note reaches the agent.** Until now it was written in the task's log and nowhere else: the agent that took the task over was never told it.
- **Add a task opens at the side**, so the board stays in view while the task is written.

### Not verified

- **In a browser, by eye.** The drawer and the menus were tried through the tests (Vitest and Playwright in Chromium), not looked at on a phone or with a screen reader.
- **A real model.** Whether Claude reads the task when it is told to, and answers about it well, has only been tried against the tests' stand-in model.

