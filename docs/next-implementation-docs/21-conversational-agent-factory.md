# Phase 21: Conversational company onboarding and agent factory

> Status: **Proposed** · Depends on: Phase 20; existing Phase 09, 10 and 14; Phase 11 when SOP/document upload is used · Priority: **High**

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
