# Opsdesk — Next Implementation Phases (20–26)

> Status: Proposed implementation pack. These documents are additive. They do not replace or modify the existing Phase 00–19 documents.
>
> **Read this first (11 December 2026).** These documents were written without the code at hand, and some of what they assume is not so: Opsdesk has no LangGraph (agents run in its own runtime, `apps/api/src/opsdesk_api/runtime`), and Phases 17 and 18 are not built. Before a phase is built it is read against the code, and what was decided differently is written in that phase's "Decision changes" section, with the reason. Where such a section and the rest of a document disagree, the section is right. The owner decided to build Phases 20 to 22 first and to keep each one small.

## Progress

| Phase | Status |
| --- | --- |
| 20 | Done (11 December 2026), smaller than proposed: plain notes for agents, no knowledge graph, embeddings or Graphify |
| 21 | Done (11 December 2026), smaller than proposed: a team designer in the existing chat and one table of proposed teams; no operating-model tables, dry-run or draft agents |
| 22 | Done (11 December 2026), smaller than proposed: a chat drawer on the existing chat and menus; a message can name the task it is about; no agent-scoped chats or new endpoints |
| 23 | Done (11 December 2026), much smaller than proposed: agents report what should change, and a person accepts or rejects it under Settings → Improvements; accepting can change only an agent's description; of the path that changes Opsdesk's own code only the first step: `just feedback` lists what agents say Opsdesk lacks and writes one as a brief (no coding agent, no releases) |
| 24 to 26 | Proposed. Not started: they wait for the owner |
| 27 | In progress. Not part of the original pack: the owner asked for it on 23 December 2026. Since 27 December 2026 the agents of a lead can also work in order: one waits for another, gets its result, and is done again when that is corrected ([27 — Agent hierarchy](27-agent-hierarchy.md)) |
| 28 | In progress. Not part of the original pack: the owner asked for it on 24 December 2026 ([28 — Files that agents create](28-agent-documents.md)) |
| 29 | Proposed. Not started: it waits for the owner's decisions in its section 2. Not part of the original pack: the owner asked for it on 26 December 2026 ([29 — Software projects](29-software-projects.md)) |
| 30 | In progress. All 4 parts are built: a step that cannot be done stops its task, work goes back 3 times at most, what was put outside is corrected instead of doubled, and a task can go through a flow, with a person who looks between its stages and an agent that checks the work and sends it back; a flow can start by itself when something arrives or again and again, and the team designer proposed one. Hidden since 27 December 2026 on the owner's decision: agents work together through the hierarchy (27). The owner asked for it on 27 December 2026. Not tried yet with a real model or a real mailbox ([30 — Flows](30-flows.md)) |
| 31 to 33 | Proposed. Not started, and without a document of their own yet: see [Plan — Opsdesk for any company](30-any-company-plan.md), which the owner asked for on 27 December 2026. It also says where 29, 25, 19, 18, 17 and 04 come in the order |

## Purpose

This pack describes the next capabilities requested for the existing Opsdesk system:

1. Better task context isolation, memory and codebase knowledge retrieval.
2. A conversational master agent that studies a company's SOPs and proposes a workforce of specialized agents.
3. Faster agent interaction from the task/agent UI.
4. An agent-generated improvement feedback loop, including a safe engineering pipeline for platform code changes.
5. One MCP identity/endpoint per agent for external AI clients.
6. A mobile app for monitoring and managing agents.
7. Voice-call and WhatsApp escalation for approvals and clarifications.

## Important implementation rule

The original Phase 00–19 documents are the architecture baseline. Before implementing a phase, inspect the current repository and deployed system. Reuse completed components and migrations; do not recreate features that already exist. Update only these new documents if the new implementation decisions change. Do not rewrite Phase 00–19 as part of this work.

## Recommended implementation order

| Order | Phase | Deliverable | Depends on |
|---:|---|---|---|
| 1 | [20 — Context management and knowledge graph](20-context-management-and-knowledge-graph.md) | Isolated task contexts, bounded memory, selective retrieval and token telemetry | Existing Phase 09, 10, 17 |
| 2 | [21 — Conversational agent factory](21-conversational-agent-factory.md) | Founder describes operations/SOPs; master agent proposes editable specialist agents | Phase 20; existing 09, 10, 14; 11 where SOP files are uploaded |
| 3 | [22 — Agent task actions and chat drawer](22-agent-task-actions-and-chat-drawer.md) | Hover actions and a contextual right-side agent chat panel | Existing 05, 06, 07, 10 |
| 4 | [23 — Agent feedback and controlled product evolution](23-agent-feedback-and-controlled-product-evolution.md) | Feedback inbox, improvement proposals, reviewed configuration changes and gated code releases | Existing 14, 17, 18; Phase 20 |
| 5 | [24 — Agent-specific MCP exposure](24-agent-specific-mcp-servers.md) | External AI applications can discover and invoke authorized individual agents | Existing 04, 09, 14, 17; Phase 20 |
| 6 | [25 — Mobile monitoring app](25-mobile-monitoring-app.md) | iOS/Android app for monitoring, approvals and notifications | Existing 04, 05, 07, 14, 16 |
| 7 | [26 — Voice and WhatsApp escalation](26-voice-and-whatsapp-escalation.md) | Policy-driven calls and WhatsApp messages for high-priority clarifications and approvals | Existing 14, 16; Phase 25 recommended |

Phases 20 and 21 should be treated as foundations for the new agent model. Phases 22–26 can be split into independently shippable releases once their dependencies are present.

## Architecture boundaries

### 1. Master agent vs. worker agents

The master agent is a workflow architect and coordinator. It can analyze SOPs, ask questions and generate proposed agent definitions. It must not silently activate workers, grant itself permissions, or create unrestricted tools. A company administrator approves the proposed workforce and each agent's permissions before activation.

### 2. Customer improvements vs. platform code changes

These are two different approval domains:

- **Customer-scoped improvement:** changes that customer's SOP interpretation, agent instructions, workflow graph, thresholds or integration configuration. The customer's authorized approver can approve it. It affects only that tenant.
- **Platform product change:** changes to Opsdesk source code, shared services, database migrations or releases. Only the Opsdesk product owner/engineering approver can authorize these. A customer founder's approval is feedback, not authorization to change shared production code.

No customer-facing agent gets direct access to production deployment credentials. No agent may push directly to the production branch or deploy an unreviewed change to every customer.

### 3. One logical MCP server per agent, shared gateway infrastructure

Each agent can have its own identity, endpoint, capabilities and authorization scopes. The first implementation should use a shared MCP gateway that resolves an authenticated request to a tenant and agent. Avoid running a separate server process/container for every agent unless isolation or scale later requires it.

### 4. Task context vs. durable memory

A new task starts with a clean task context. Do not carry the previous task's conversation, hidden reasoning or tool outputs into the next task. Retrieve only relevant, permission-checked company/agent memory. Preserve audit history and approved business facts; context clearing must not mean deleting business records.

### 5. Human approval is a control boundary

LLMs can recommend actions, but server-side authorization and approval policies decide whether actions can execute. A model response, phone conversation or MCP caller cannot bypass the existing approval engine.

## Shared conventions for all new phases

- Backend Pydantic schemas remain the source of truth; update generated TypeScript contracts.
- All customer-owned records must carry `company_id` and be protected by the existing tenant/RLS model.
- Use UUIDv7 IDs, UTC timestamps, integer minor currency units and RFC 9457 errors, consistent with Phase 00.
- Use existing Temporal for durable work and LangGraph for bounded agent reasoning; do not create a second workflow engine.
- Record `company_id`, actor, agent, task, correlation ID, version and timestamps for actions.
- Keep prompts, SOPs, retrieved data, tool results and model outputs distinguishable in traces. Redact secrets and unnecessary personal data.
- Every phase must include migrations, tests, security checks, observability, a demo and rollback/recovery notes.

## Recommended first demo

A founder describes a company process or uploads an SOP. The master agent asks targeted questions, proposes a small set of specialist agents, shows each agent's responsibility/tools/permissions/workflow, lets the founder edit the proposals, runs a dry-run using sample inputs, and activates only the approved agents. A user can then open an agent from the task view, chat with it, and see its task history.

## External references reviewed

- Graphify repository: https://github.com/Graphify-Labs/graphify
- MCP specification: https://modelcontextprotocol.io/specification/latest
- Expo push notifications: https://docs.expo.dev/guides/using-push-notifications-services/
- Exotel Connect Voice AI: https://developer.exotel.com/docs/agentstream/connect-voice-ai
- Twilio WhatsApp Business Calling: https://www.twilio.com/docs/voice/whatsapp-business-calling
