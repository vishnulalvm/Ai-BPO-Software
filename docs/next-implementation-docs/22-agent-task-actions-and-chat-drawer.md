# Phase 22: Agent contextual actions and chat drawer

> Status: **Proposed** · Depends on: existing Phase 05 (API reads), 06 (mutations), 07 (SSE), 10 (agent chat) · Priority: **Medium / UX quick win**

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
