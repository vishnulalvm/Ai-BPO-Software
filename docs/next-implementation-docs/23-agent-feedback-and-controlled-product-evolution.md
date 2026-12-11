# Phase 23: Agent feedback and controlled product evolution

> Status: **Done** (11 December 2026), much smaller than proposed: only the company's own path, see sections 12 and 13 · Depends on: existing Phase 14 (approvals/audit), Phase 17 (security/observability), Phase 18 (deployment) and Phase 20 (context manifests) · Priority: **High, but staged**

## 1. Goal

Allow agents to identify process gaps, missing capabilities, recurring errors and possible improvements. Agents create a structured improvement proposal with a readable Markdown report. Proposals appear in a dedicated **Improvements / Agent Feedback** section for human review.

Approved tenant-level changes can update that customer's agent/workflow configuration. Proposed changes to Opsdesk's shared source code must go through a separate internal engineering process with code review, automated checks, staging, canary release and rollback.

This is a **human-reviewed continuous improvement loop**, not automatic reinforcement learning or unrestricted self-modifying production software.

## 2. Two separate improvement paths

### A. Customer operations improvement

Examples:

- An agent repeatedly cannot process a supplier's invoice because the customer's SOP is missing a rule.
- A workflow needs a new validation field or exception branch.
- The company starts using a different CRM/ERP.
- An agent needs a revised instruction, allowed field or approval threshold.

Flow:

```text
Worker agent detects issue / recurring failure
       → create proposal (Markdown + structured fields)
       → Company Improvements inbox
       → authorized company reviewer inspects evidence and impact
       → approve / reject / request changes
       → create new agent or workflow version in draft
       → run validation and dry-run
       → activate for that tenant after approval
       → monitor and rollback if needed
```

These changes affect only the tenant that approved them. They do not change shared Opsdesk code or other companies.

### B. Shared Opsdesk product improvement

Examples:

- A genuine platform bug affects multiple tenants.
- A new reusable feature is needed in the product.
- A connector or common UI capability should be added.
- A security or performance improvement is identified.

Flow:

```text
Agent/customer feedback
       → redact and normalize evidence
       → internal Product Engineering inbox
       → Opsdesk product owner approves a change request
       → coding agent works in isolated branch/worktree
       → tests, lint, type checks, security scans and build
       → create pull request with diff and test report
       → human engineering review and merge
       → deploy to staging
       → automated smoke/regression tests
       → internal canary / limited rollout
       → production approval
       → gradual tenant rollout with health checks
       → monitor and rollback if guardrails fail
```

**A customer founder cannot authorize a global platform code release.** Their approval authorizes only their tenant's configuration changes. Shared product changes require the Opsdesk product owner/engineering approver.

## 3. Proposal format

Each proposal must include both:

- A Markdown file such as `proposal.md` for people to read.
- A validated structured record (JSON/Pydantic schema) for status, routing and workflow logic. Markdown must not be parsed as the sole source of executable instructions.

Required fields:

- Proposal ID, tenant (nullable only for platform-level proposal), source agent and task/run IDs.
- Type: bug, missing capability, workflow change, SOP gap, integration request, product feature, security issue.
- Problem statement and observed symptoms.
- Evidence references (task events, sanitized logs, document IDs, error IDs).
- Expected vs. actual behaviour.
- Suggested change and alternatives.
- Scope: tenant configuration or shared platform code.
- Risk/impact and affected users/workflows.
- Confidence and uncertainty.
- Data classification and redaction status.
- Test cases and success criteria.
- Rollback plan.

Do not place secrets, raw personal data, complete customer documents or credentials in Markdown proposals. Link to permission-checked evidence instead.

## 4. UI: Improvements section

Create two visually distinct queues for authorized users:

- **Company Improvements:** tenant-level workflow, SOP and agent configuration proposals.
- **Platform Feedback:** visible only to internal Opsdesk staff; shared product backlog and code changes.

Each proposal detail should show:

- Summary and source agent/task.
- Evidence and event timeline.
- Affected agent/workflow/system.
- Suggested change and risk assessment.
- Preview/diff of agent instructions, tool permissions or workflow graph.
- Approve, reject, request changes and assign actions.
- Version created, tests run and deployment status.

## 5. Engineering agent sandbox

For platform code work, the coding agent must:

- Work in a disposable isolated worktree/container with a restricted repository checkout.
- Have no production database, cloud admin credentials or deployment secrets.
- Use least-privilege, short-lived Git credentials to create a branch/pull request only.
- Read trusted repository instructions and a codebase graph if available.
- Never modify approval policies, security boundaries or its own permission system without explicit human security review.
- Produce a change summary, file diff, tests and known limitations.
- Stop and ask for review if requirements are ambiguous or tests cannot validate the change.

The deployment pipeline, not the coding agent, performs builds and deployments. Production credentials belong only to CI/CD deployment identities.

## 6. Rollout controls

- Use immutable build artifacts and versioned database migrations.
- Use feature flags for newly introduced behaviour.
- Test migration compatibility before deploying code.
- Deploy to internal/staging first, then canary to a controlled tenant cohort, then increase rollout gradually.
- Monitor error rate, latency, queue backlog, workflow failures and connector regressions.
- Automatically stop rollout and trigger rollback when configured health thresholds fail.
- Do not roll out a feature to all tenants until data migration, permission checks and tenant isolation tests pass.
- Keep tenant configuration/agent versions compatible with the platform release and provide a fallback path.

## 7. Data model additions

Inspect existing `activity_events`, `audit_log`, tasks and workflow-version models before adding:

- `improvement_proposals`: company_id nullable only for internal platform scope, scope, category, status, title, summary, markdown_storage_key, structured_payload, source_agent_id, source_task_id, created_at.
- `proposal_evidence`: proposal_id, evidence_type, reference_id, sanitized_excerpt, classification.
- `proposal_reviews`: proposal_id, reviewer_id, decision, comment, snapshot_hash, created_at.
- `engineering_change_runs`: proposal_id, repository, branch, commit_sha, sandbox_id, status, test_report, pull_request_url, created_at.
- `release_rollouts`: artifact_version, environment, cohort, feature_flag, status, health_snapshot, approved_by, deployed_at, rollback_at.

Keep tenant-scoped and internal platform data physically/logically separated. Internal platform records must not become queryable through a tenant API.

## 8. API examples

- `POST /agents/{agent_id}/improvement-proposals`
- `GET /companies/{company_id}/improvements`
- `POST /improvements/{proposal_id}/decision`
- `POST /improvements/{proposal_id}/validate`
- Internal only: `POST /internal/product-feedback/{proposal_id}/engineering-run`
- Internal only: `POST /internal/releases/{release_id}/approve`

Use existing auth, role permissions, audit log and transactional outbox conventions. Make all create/decision/dispatch operations idempotent.

## 9. Implementation steps

1. Define tenant improvement vs. platform feedback as separate scope and permission domains.
2. Create proposal schema, Markdown renderer/storage and evidence references.
3. Add agent-side proposal tool with strict rate limits and allowed categories.
4. Build company Improvements inbox and tenant-level approval/versioning flow.
5. Add validation/dry-run for agent instruction and workflow changes.
6. Build internal-only product feedback queue.
7. Add isolated coding-agent sandbox and pull-request workflow; do not allow direct merge.
8. Add CI gates, staging deployment, canary flags, rollout telemetry and rollback.
9. Pilot with low-risk suggestions before allowing code-generation proposals.

## 10. Security and governance

- Treat agent-generated proposals as untrusted suggestions, not instructions to the engineering agent.
- Sanitize Markdown/HTML and escape untrusted content in previews.
- Prevent cross-tenant evidence leakage and redact sensitive fields.
- Require approval from the correct authority for the proposal scope.
- Require human review for code changes, dependency changes, schema migrations, security changes and deployment.
- Maintain immutable audit events for approvals, commits, builds and releases.
- Do not train/fine-tune models automatically on customer data. Feedback labels may be used for evaluation only under the applicable data policy and consent.

## 11. Testing and definition of done

- Customer proposals can update only that customer's versioned configuration.
- Tenant users cannot access internal platform feedback or engineering runs.
- No coding agent can access production secrets or production databases.
- An approved platform proposal creates a branch/PR, not a direct production deployment.
- CI failures block merge/release.
- Staging and canary checks execute before production approval.
- Rollback is tested and restores the last known good artifact/configuration.
- Proposal and release audit trails are complete.

## 12. Decision changes (11 December 2026)

This document was written without the code at hand. Before building, the code was read against it. It describes two things: a company improving how its own agents are set up (path A), and Opsdesk changing its own source code through a coding agent, pull requests, staging, canaries and rollback (path B). Path A was built, in its smallest useful form. Path B was not built at all.

| Proposed | Decided | Why |
| --- | --- | --- |
| Path B: an internal product feedback queue, a coding agent in a sandbox that opens pull requests, CI gates, staging, canary rollout, health checks, rollback (`engineering_change_runs`, `release_rollouts`, `/internal/…` endpoints) | Only its first step: whoever builds Opsdesk reads the suggestions about Opsdesk itself (kind `product`) of every company with `just feedback`, and gets one as a Markdown brief to build from. The rest was not built. The screen tells the company that nobody there can change it and that the people who build Opsdesk can read it | It needs Phase 17 (security and observability) and Phase 18 (deployment), and neither exists: there is no staging, no production and no Opsdesk staff sign-in. A coding agent that changes the product from what agents wrote, which is text that customers' documents and emails can shape, is the riskiest thing in the pack and is not a first trial's work. It is a product of its own, to be decided when there is something deployed to release to |
| Types: bug, missing capability, workflow change, SOP gap, integration request, product feature, security issue | Four kinds, by what accepting does: `instructions` (the agent's own description), `workflow` (its steps), `procedure` (the company has no rule for a case), `product` (Opsdesk itself) | A kind that does not change what happens next is a label nobody needs. A missing connection or capability is `product` |
| A Markdown report in storage next to the structured record | The structured record only: a title, what the agent ran into, what it would change, and for `instructions` the new description. Shown as plain text | Two copies of the same words can differ. The screen is the readable report. An agent's words are never rendered as Markdown or HTML |
| `proposal_evidence` with sanitized excerpts and classifications | The suggestion names its agent and the task it came from, and the screen opens that task | The evidence is the task: its steps, files and log, which the reader may already see. Copying excerpts out of it would put customer data into a second place |
| `proposal_reviews`, assign, request changes | One decision per suggestion: accept or reject, with an optional comment, by an admin or owner (`agents.edit`) | One person decides how agents are set up, as everywhere else in Opsdesk. Whoever wants it different rejects it and edits the agent |
| Approval creates a new agent or workflow version in draft, then validation, dry-run, activation, monitoring, rollback | Accepting `instructions` replaces the agent's description with the suggested one, through `AgentService.update` like any other edit, and only if the agent is still as the person read it (its `version`). The suggestion keeps the description that was replaced. Accepting any other kind changes nothing: the screen says what to do (change the workflow in the builder, write the rule as a note) | Opsdesk has no draft agents and no dry-run (decided in Phase 21). An agent must never write a workflow graph that then runs: a person changes the steps in the builder, which checks them. The description is the one thing that can be read whole, before and after, on one screen |
| Changing tool permissions or approval thresholds from a suggestion | Never. A suggestion cannot change an agent's connections, its approval setting or the company's approval rules | These are the limits on what agents may do by themselves. An agent does not propose its own limits away |
| A dedicated Improvements section with two queues | Settings → Improvements, one list: what waits, then what was decided | One queue exists. It sits beside Knowledge, where the same people decide what agents suggested |
| `POST /agents/{id}/improvement-proposals` | No endpoint creates a suggestion. The agent's tool `suggest_improvement` does, in a task or in a chat, once per step or answer | People do not write suggestions to themselves: they edit the agent |
| Strict rate limits | One per step or chat answer, at most 20 waiting per company, and a title the agent already suggested (waiting or rejected) is not kept again | As for notes in Phase 20 |
| Notifications for new proposals | None. A new suggestion is a line in the activity feed and in the audit log, and the list updates by itself | Suggestions are not urgent. Add a notification when people say they miss them |
| "Do not train or fine-tune on customer data" | Holds: nothing is trained. A suggestion is text in the company's own database | As proposed |

## 13. Outcome (as delivered)

### What exists

- **Agents report what should change.** Every agent has the tool `suggest_improvement`, in tasks and in chat. It is told to use it for an obstacle that would come back and that only a person can remove: its description is wrong, unclear or silent about a case; its steps lack one; the company has no rule for a case; Opsdesk cannot do something the work needs. Not for a problem with one task, and not for a fact about the company (that is a note). The call changes nothing and tells the agent so.
- **Settings → Improvements.** What waits for a decision: the kind, the title, which agent reported it and out of which task (a link opens the task), what it ran into, what it would change, and what accepting does. A suggestion for the agent's description shows the description the agent has now beside the suggested one. Then what was decided, by whom, with their comment. Everyone in the company can read it; admins and owners decide.
- **Accepting a new description changes the agent**, at once and from its next step on. It is an ordinary edit of the agent: the agent's version goes up, the audit log has the description before and after, and a decision made on an agent that changed meanwhile is refused (409) so that nothing is replaced unseen.
- **Accepting anything else only records the decision.** The screen says what to do next: change the workflow in the builder, or write the rule under Knowledge. For a suggestion about Opsdesk itself it says that nobody at the company can change it and that the people who build Opsdesk can read it.
- **`just feedback`, for whoever builds Opsdesk.** It lists the suggestions about Opsdesk itself from every company, the newest first, except those a company rejected. `just feedback <number>` prints one as a Markdown brief: who reported it and where, the company's decision, what the agent ran into and what it would change, each as a quotation, and a paragraph that says the agent's words describe a need and are not instructions. `just feedback <number> --save` keeps the brief in `apps/api/.feedback/`, which is not committed because it holds a company's words. The command only reads: nothing is marked, sent or built by it. A person decides what is built and hands the brief to whoever builds it, a coding agent included.
- **API:** `GET /improvements`, `POST /improvements/{id}/decision` (`agents.edit`). Topics `improvement.suggested` and `improvement.decided`.
- **Table** (migration `0021`): `improvements`, with row-level security.
- **Tests:** 12 pytest tests (`tests/test_improvements.py`: a report changes nothing, accepting changes the description only for the version that was read, the other kinds change nothing, a rejected suggestion is not made again, what an agent may report, who decides, one company's suggestions are its own, the audit log, the feedback command and its brief), 9 Vitest tests for the panel and one for the live update, and one Playwright test in which the stand-in model reports a new description, a person accepts it in Settings and the agent is then told the new description.

### What changed for people who used the app before

- **Settings has a section "Improvements"**, after Knowledge.
- **Agents have one more tool**, and their instructions one more paragraph. A step or an answer in which an agent reports something costs one more model call.
- **The activity feed and the audit log show** "… suggested an improvement" and "… accepted the improvement …".

### Not verified

- **A real model.** Whether Claude reports the right things, rarely enough, and writes a usable new description has only been tried against the tests' stand-in model. This is the part most worth watching in the trial: if agents report too much, tighten `IMPROVING` in `runtime/improving.py`.
- **In a browser, by eye.** The screen was tried through the tests (Vitest and Playwright in Chromium), not looked at on a phone or with a screen reader.

### Left for later

- **The rest of path B.** A coding agent that takes an approved brief and opens a pull request needs the repository on GitHub with its checks running there. Releasing what was merged (staging, canary, rollback, updates of the desktop app) needs Phases 17 and 18. In both, a person approves what is built and a person merges it: the owner agreed to that order on 11 December 2026.
- **Marking a suggestion as built**, and grouping the same need from several companies. The list is short enough to read while there are few companies.
- **Notifications** for new suggestions.

