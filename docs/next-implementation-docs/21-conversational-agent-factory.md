# Phase 21: Conversational company onboarding and agent factory

> Status: **Done** (11 December 2026), smaller than proposed: see sections 11 and 12 · Depends on: Phase 20; existing Phase 09, 10 and 14; Phase 11 when SOP/document upload is used · Priority: **High**

## 1. Goal

Let a company founder or authorized administrator explain how the company operates in the existing Chat screen, upload SOPs and answer follow-up questions. A **Master Agent / Workforce Architect** converts that information into a proposed company operating model and a set of specialized digital workers. The founder can inspect, edit, test and approve each proposal before activation.

The goal is to reduce manual agent configuration—not to create agents blindly from one vague paragraph.

## 2. Example user experience

Founder: "We are a software company. Our SDLC starts when a customer request arrives. The product manager clarifies the requirement, design prepares Figma screens, frontend and backend developers implement it, the AI team handles AI features, QA tests everything, and a release manager deploys after approval."

Master Agent:

1. Summarizes the described workflow and identifies missing details.
2. Asks targeted questions about tools, handoffs, ownership, acceptance criteria, approvals, environments and exceptions.
3. Proposes a workflow map and specialist agent team, for example:
   - Product/Requirements Agent
   - UI/UX Design Agent
   - Frontend Engineering Agent
   - Backend Engineering Agent
   - AI Engineering Agent
   - QA/Testing Agent
   - Release/Deployment Agent
4. Shows each agent's purpose, scope, inputs, outputs, triggers, tools, permission levels, dependencies and success criteria.
5. Lets the founder edit instructions, responsibilities, tools, handoffs and approval rules.
6. Runs a dry-run or simulation with sample work items.
7. Activates only the agents and workflow versions explicitly approved by an authorized company user.

The generated team is a proposal. The Master Agent must not create active, permissioned workers without review.

## 3. Discovery interview schema

The Master Agent should gather and validate:

- Company profile, departments, locations and time zones.
- Business goals and operational outcomes.
- Process names, triggers and frequency.
- Step-by-step SOPs, inputs, outputs and source systems.
- Roles/owners and handoff conditions.
- Business rules, thresholds, formulas and required validations.
- Common exceptions and escalation paths.
- Tools, APIs, files, databases and integrations used.
- Read/write permissions and sensitive data categories.
- Actions that require human approval.
- SLAs, deadlines and operating hours.
- Definition of success and measurable KPIs.

When details are missing or contradictory, ask questions and flag assumptions. Never invent company policy and silently treat it as approved.

## 4. Agent design rules

The Master Agent should not create one worker for every job title. It should group responsibilities into coherent agents and split responsibilities when one or more of these applies:

- Different permission or data boundaries.
- Different business owner/approver.
- Distinct specialist instructions or evaluation criteria.
- Different execution schedule or trigger.
- Different systems/tools or materially different risk level.
- Independent workload that benefits from separate monitoring and scaling.

Each proposed agent should include:

- Name, department, purpose and owner.
- Responsibilities and out-of-scope tasks.
- Versioned system instructions and SOP references.
- Trigger definitions and workflow association.
- Required input/output schemas.
- Tool and integration allow-list.
- Permission scope (read, draft, write-after-approval, etc.).
- Approval policy and escalation rules.
- Memory scope and context budget.
- Handoffs/dependencies with other agents.
- Evaluation cases and measurable success criteria.

The Master Agent itself is a planner/coordinator. It has no blanket permission to call every connector. It should delegate through explicitly authorized workflow capabilities.

## 5. Proposed architecture

```text
Founder Chat + SOP uploads
          |
          v
Master Agent (LangGraph conversation / discovery)
          |
          v
Operating Model Extractor
  ├─ company & department model
  ├─ SOP/process map
  ├─ handoffs and exception map
  ├─ tools/integrations requirements
  └─ approval and permission requirements
          |
          v
Workforce Blueprint Generator
  ├─ proposed agents
  ├─ proposed workflows
  ├─ dependencies / handoffs
  ├─ tool scopes
  └─ evaluation scenarios
          |
          v
Blueprint Review UI (edit / compare / test / approve)
          |
          v
Provisioning Service
  ├─ create versioned agent definitions in draft
  ├─ create validated workflow versions
  ├─ bind approved tools and permissions
  └─ activate after authorized approval
          |
          v
Existing Temporal + LangGraph runtime
```

Use the existing LangGraph runtime and Temporal workflow engine. Do not create a new orchestration engine. The Master Agent can create blueprint records and invoke a controlled provisioning service; it must not write database rows or connector credentials directly from model-generated tool calls.

## 6. Data model additions

Inspect existing `companies`, `departments`, `agents`, `workflows`, `agent_tools`, `chats` and approval tables before adding migrations. Add only missing concepts:

- `operating_models`: company_id, current_version_id, status, created_by, updated_at.
- `operating_model_versions`: operating_model_id, version, structured_model JSONB, source_refs, assumptions, created_at, created_by.
- `workforce_blueprints`: company_id, operating_model_version_id, status, title, summary, created_by, reviewed_by, approved_at.
- `agent_blueprint_versions`: blueprint_id, proposed_agent JSONB, workflow_spec JSONB, permissions_spec JSONB, version, validation_result.
- `blueprint_reviews`: blueprint_id, reviewer_id, decision, comments, snapshot_hash, created_at.
- `agent_dependencies`: company_id, source_agent_id, target_agent_id, relation, workflow_version_id.

Store the original SOP file and extracted text through the existing attachment/document pipeline. Keep source references so the founder can see which SOP passage supports each proposed instruction.

Suggested statuses: `collecting_requirements`, `needs_clarification`, `draft`, `validating`, `ready_for_review`, `approved`, `provisioning`, `active`, `rejected`, `archived`.

## 7. API and frontend work

Example endpoints (adjust to existing routing conventions):

- `POST /companies/{company_id}/operating-model/sessions`
- `POST /operating-model/sessions/{id}/messages`
- `POST /operating-model/sessions/{id}/attachments`
- `GET /companies/{company_id}/workforce-blueprints/{id}`
- `PATCH /workforce-blueprints/{id}/agents/{agent_blueprint_id}`
- `POST /workforce-blueprints/{id}/validate`
- `POST /workforce-blueprints/{id}/dry-run`
- `POST /workforce-blueprints/{id}/decision`

Frontend should provide:

- Chat-based discovery using the existing Chat experience.
- A structured company/process summary that the founder can correct.
- Proposed workforce/team view, including agent cards and handoff map.
- Per-agent editor for role, instructions, tools, permissions, triggers, memory and approvals.
- Missing-information and assumption warnings.
- Test/dry-run view with sample input/output and errors.
- Approval screen showing exact version/hash being activated.

## 8. Safety and governance

- Only company owner/admin or explicitly delegated role can approve a workforce blueprint.
- A blueprint approval applies to the exact reviewed snapshot. Any material edit creates a new version requiring re-approval.
- Agent tools are granted by server-side policy, never solely by natural-language instructions.
- Sensitive tools are disabled until approval policies exist and pass tests.
- Enforce limits on the number of proposed agents, tools and workflow nodes to prevent runaway agent creation/cost.
- Prevent recursive agent spawning. Only the provisioning service can create a worker from an approved blueprint.
- Keep company-specific prompts, SOPs and memory isolated under tenant RLS.

## 9. Implementation steps

1. Define the structured Operating Model and Agent Blueprint Pydantic schemas.
2. Build discovery conversation states and question generation; use explicit structured outputs.
3. Add SOP source references and extraction integration.
4. Generate an initial blueprint from a simple sample company; validate it deterministically.
5. Build review/edit/approval UI and versioning.
6. Add dry-run with mocked tools and sample cases; no production writes in dry-run.
7. Add controlled provisioning into existing agents/workflows tables.
8. Activate one approved agent team in a test tenant and monitor cost/quality.

## 10. Testing and definition of done

- A founder can describe a process and receive a structured summary with explicit assumptions.
- Contradictory/missing information leads to clarifying questions rather than invented policy.
- Generated agents have unique scopes, instructions, tools and approval requirements.
- The founder can edit a proposal and the changed snapshot requires a new approval.
- Dry-run cannot execute real external side effects.
- Unapproved agents cannot run or access tools.
- Cross-tenant blueprint and SOP access tests pass.
- A sample SDLC workflow produces a reviewable design/frontend/backend/AI/QA/release agent proposal without claiming that code has been shipped.

## 11. Decision changes (11 December 2026)

This document was written without the code at hand. Before building, the code was read against it. What was found, and what was decided:

| Proposed | Decided | Why |
| --- | --- | --- |
| A Master Agent on the "existing LangGraph runtime", with discovery conversation states | The **team designer**: one more voice in the existing chat. It is not a row in `agents`. A message is addressed to it (`designer: true`), and its answer is written by the same runner that writes an agent's answer, with a prompt and tools of its own (`runtime/designer.py`) | Opsdesk has no LangGraph. The chat already keeps the conversation, streams the answer, takes files, can be stopped and retried, and is counted in usage. A second conversation system would repeat all of it |
| Sessions with their own endpoints (`/operating-model/sessions/…`) and statuses (`collecting_requirements`, `needs_clarification`, …) | None. The chat is the session; whether the designer asks or proposes is the model's decision, guided by its prompt | A state machine around a conversation adds states to keep true and nothing a person can see |
| `operating_models`, `operating_model_versions`, `workforce_blueprints`, `agent_blueprint_versions`, `blueprint_reviews`, `agent_dependencies` | One table, `team_plans`: the proposal as JSON (what the designer understood, its assumptions, its open questions, the agents), a `version`, and the agents created of it | Nothing reads an operating model apart from the proposal it led to. Who approved which version is in the audit log, which is sealed. Which agent passes work to which is the hand-off step in the agent's workflow, where the engine reads it |
| Approval of an exact snapshot, by hash | The plan's `version`: every change, a person's or the designer's, raises it, and `POST /team-plans/{id}/create` names the version that was read. Another version is refused with 409 | It is the rule every other saved thing in Opsdesk follows (`check_version`) |
| Agents created as drafts and activated later | Created switched on. They start only when a person gives them a task, and their approval setting is "ask before every change" unless the person chose otherwise in the plan | An agent in Opsdesk does nothing by itself: the proposed ones are started by hand. A second switch would be one more thing to forget |
| Dry-run with mocked tools and sample cases | Left out | It needs a second way to run a task that touches nothing, which the engine does not have. A new agent has no connection the company did not give it and asks before every change outside: the first real task, on a sample, is the dry run |
| Per-agent triggers, input and output schemas, memory scope, context budget, evaluation cases, KPIs | Left out of the proposal. An agent gets a name, a department, a job, up to six steps, an approval setting, connections and the agent it passes its work to | These are what an agent in Opsdesk has today. Triggers other than "by hand" need a connection that is set up, which a person does in the builder afterwards |
| Source references from each instruction to the SOP passage | Left out | The designer reads an attached procedure with `read_file`, like any agent. What it understood is the proposal's summary and assumptions, which the person reads and corrects |
| A workflow map view | The review page lists the agents in order, each with "When it is done: pass the task to …" | Proposed teams are short chains. A canvas for them would be a second workflow builder |
| The Master Agent delegates through "authorized workflow capabilities" | It has two tools: `read_file` for the chat's files and `propose_team`. Neither changes anything | It designs. It does not work |
| (Added on 28 December 2026.) Which work a team is for | First the work the company lives from, then its office work. The designer is told that agents can design in words, write code as text, test plans and reviews, and hand them over as files | It was told that Opsdesk is for "back-office work". The owner asked it for a small software company's team and got a coordinator, an accounts agent and a hiring agent, and no one who makes software |
| Limits on agents, tools and nodes | 8 agents per plan, 6 steps per agent, one draft per chat (proposing again replaces it) | Small enough to read in one sitting |

## 12. Outcome (as delivered)

### What exists

- **The team designer in Chat.** Admins and owners can address a message to "Team designer" instead of to agents (the composer's "Send to", or "Design a team" on the Agents page). An owner whose company has no agent yet starts with it. It is told the company's name, departments, agents and the connections agents can work in (and which are connected), reads files attached to the chat, asks at most three questions at a time, and proposes when it knows enough.
- **A proposal is words until a person approves it.** `propose_team` keeps a `team_plans` row and tells the model so. The designer's answer links to it. Proposing again in the same chat replaces the draft; after a team was created, a new proposal is a new plan.
- **The review page** (`#/agents/team?plan=<id>`): what the designer understood, what it assumed and what it still wants to know; then each agent with its name, department (a new one is added when the agents are created), job, steps, what happens when it is done, approvals and connections. An agent can be left out. "Save changes" and "Create N agents" send the version that was read; when the designer or someone else changed the plan meanwhile, the page says so and offers the newest version.
- **Creating** makes each agent through the same service as the builder (same checks, same audit entries), then saves its workflow: started by hand, the proposed steps, then a hand-off to the next agent or a report to whoever started the task. All of a team is created or none of it: a name that is taken refuses the whole request. The audit log has one more entry, `team.created`, with who approved which version and which agents came of it.
- **API:** `POST /chats` and `POST /chats/{id}/messages` take `designer: true` (with no `agentIds`; 403 without `agents.edit`); a chat message has `designer` and `planId`. `GET /team-plans/{id}`, `PATCH /team-plans/{id}`, `POST /team-plans/{id}/create`, all for `agents.edit`.
- **Tables** (migration `0019`): `team_plans` with row-level security; `chat_messages.designer` and `chat_messages.plan_id`.
- **Tests:** 18 new pytest tests (`tests/test_teams.py`: what the designer is told, who may write to it, proposing and replacing, a proposal that does not fit together, changing and approving by version, another company and lower roles, all or nothing, and a task that runs through a created team), 15 new Vitest tests, and one Playwright test that asks for a team, changes it, creates it and runs a task from the first agent to the second.

### What changed for people who used the app before

- **Chat's "Send to" has one more choice** for admins and owners, and the Agents page a "Design a team" button.
- **An owner with no agents** is no longer told to create one first: the chat opens on the team designer. "New agent" on the Agents page is still there.
- **Every chat message in the API has two more fields**, `designer` and `planId`.

### Not verified

- **A real model.** Whether Claude asks good questions, proposes sensible teams and writes jobs an agent can work from has only been tried against the tests' stand-in model, which proposes the same two agents every time. Try it in the owner's trial: describe a piece of work your company repeats, answer its questions, and read what it proposes.
- **The size of a proposal.** An answer may be 8,000 tokens. A team of eight agents with long jobs has not been tried against that.

