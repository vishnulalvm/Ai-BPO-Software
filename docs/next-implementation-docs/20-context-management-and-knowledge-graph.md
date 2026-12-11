# Phase 20: Context management and knowledge graph

> Status: **Done** (11 December 2026), in a smaller form than proposed: see sections 11 and 12 · Depends on: existing Phase 09 (agent runtime), Phase 10 (chat) and Phase 15 (usage) · Priority: **High**

## 1. Goal

Make agent execution context explicit, isolated, relevant and measurable. When an agent finishes one task and starts another, it must not accidentally carry the previous task's transient conversation, tool outputs or assumptions into the new task. The runtime should retrieve only the business facts, SOP sections and history needed for the current task.

This phase also evaluates a codebase knowledge graph, using Graphify as a reference/possible integration for software-development agents.

## 2. Product behaviour

### Task isolation

- Every task execution receives a unique `task_run_id` and an isolated context/checkpoint namespace.
- A new task starts with a clean task state. Previous task messages, scratchpad content, tool results and temporary summaries are not automatically included.
- Existing workflow state is retained only when resuming the same Temporal execution.
- Stable approved company/agent memory can be retrieved when relevant and authorized.
- A task may explicitly reference another task; that relationship must be supplied as an input and recorded, not inferred from whichever task ran previously.

### Context layers

Assemble model context from explicit layers, in this order:

1. Platform safety and runtime rules.
2. Versioned agent role, instructions and allowed tools.
3. Company SOP/rules relevant to this workflow.
4. Current task input, attachments and state.
5. Retrieved business facts and related records with source/provenance.
6. A compact summary of relevant prior interactions, only when required.

Do not inject the full company history, every chat, all tool schemas or every document into every prompt.

### Memory types

- **Execution state:** temporary state for one Temporal/LangGraph run; retained for resume/debugging according to task retention.
- **Conversation memory:** messages and summarized history belonging to one chat thread.
- **Agent memory:** approved facts/preferences useful to that agent across tasks.
- **Company knowledge:** SOPs, policies, vendor/customer facts, department relationships and approved process rules.
- **Codebase knowledge:** symbols, files, dependencies and impact paths for internal software-engineering agents.

Keep these stores and their permission scopes separate. Do not treat a chat transcript as authoritative company policy.

## 3. Proposed architecture

```text
New task / resume task
        |
        v
Context Builder
  ├─ load versioned agent instructions + tool allow-list
  ├─ load task state and task attachments
  ├─ retrieve relevant company SOP sections / approved facts
  ├─ retrieve agent memory only within allowed scope
  ├─ enforce token budget and remove duplicates
  └─ emit ContextManifest + prompt/context telemetry
        |
        v
LangGraph run (checkpoint keyed by task_run_id)
        |
        v
Structured result + proposed memory candidates
        |
        v
Memory review/policy → approved memory store
```

The Temporal workflow remains responsible for durable task execution. LangGraph checkpoints are scoped to the same execution/thread. Never reuse a checkpoint/thread ID for unrelated tasks.

## 4. Graphify evaluation

Graphify converts a software repository and related technical artifacts into a queryable knowledge graph. Its repository describes deterministic local code parsing using tree-sitter ASTs, explicit/inferred relationships, and graph queries rather than a vector index. Documentation and non-code material may involve an LLM semantic pass. See https://github.com/Graphify-Labs/graphify.

**Recommended use:** evaluate Graphify for Opsdesk's own SDLC agents (architecture, frontend, backend, AI and testing agents) so they can query code relationships and estimate the impact of a change.

**Do not use Graphify as the whole memory solution for customer businesses.** A source-code graph is not automatically a suitable representation of vendor policies, invoices, HR rules or customer operational memory. Build a separately permissioned company knowledge layer for those use cases.

Run a small technical spike before adopting Graphify:

- Index a representative Opsdesk repository and its docs.
- Query symbols, dependencies and affected files after a proposed change.
- Compare exact code retrieval against current search/RAG.
- Verify local-data handling, license and dependency posture for the selected pinned release.
- Measure token usage and answer quality; do not assume a graph automatically reduces tokens.

Possible Graphify query patterns include graph/subgraph lookup, shortest path, affected-node analysis and node-neighbour lookup. Use its supported CLI or MCP interface rather than copying its internals without a need.

## 5. Token and context optimization

- Maintain a per-agent and per-task token budget.
- Select only relevant SOP chunks and facts; include source IDs and version numbers.
- Use concise structured tool outputs, not full raw payloads, where possible.
- Summarize long conversations at controlled checkpoints and retain references to source messages.
- Remove duplicate content and stale intermediate tool results before model calls.
- Use provider prompt caching only for stable prefixes; never mix customer-specific data into a shared cache key.
- Use smaller/cheaper models for deterministic extraction/classification where evaluation supports it; escalate difficult reasoning deliberately.
- Track input/output tokens, retrieved tokens, cache-read tokens, latency, retries and task success.

Do not discard context blindly. Removing relevant SOP constraints or task facts can increase errors and hallucinations. The goal is **minimal sufficient context**, not the shortest possible prompt.

## 6. Data model additions

Use existing company, agent, task, chat and usage tables. Add only what is missing after inspecting current migrations:

- `agent_memory_items`: company_id, agent_id nullable, scope, memory_type, content/structured_value, source_reference, status, confidence, created_by, approved_by, expires_at, created_at.
- `knowledge_entities`: company_id, entity_type, canonical_key, structured_attributes, source_reference, status.
- `knowledge_edges`: company_id, from_entity_id, relation, to_entity_id, source_reference, confidence, status.
- `context_manifests`: company_id, task_id, task_run_id, agent_version_id, selected_memory_ids, source_refs, token_estimates, created_at.
- Optional `context_summaries`: scope, scope_id, source range, summary, version, created_at.

Use PostgreSQL and existing tenant RLS first. Add `pgvector` only if semantic retrieval is needed and benchmarked. Avoid adopting a separate graph database in this phase.

## 7. API and runtime changes

- `POST /tasks` creates a new execution context automatically.
- Resume/retry endpoints retain the appropriate execution checkpoint and distinguish retry-from-step from new task.
- Add internal `ContextBuilder.build(task, agent_version, budget)` and `MemoryService.propose/approve/reject/search`.
- Store a `ContextManifest` per model invocation or at minimum per significant agent step.
- Expose memory review and provenance to authorized admins; do not expose hidden reasoning.

## 8. Security and privacy

- Enforce company and agent scopes at retrieval time, not only in the UI.
- Never retrieve one tenant's memory for another tenant.
- Mark external emails, documents, MCP outputs and website content as untrusted data.
- Memory writes are allow-listed. Sensitive facts, credentials, personal data and unverified instructions must not be automatically promoted to durable memory.
- Provide correction, deletion and retention controls consistent with the existing privacy model.
- Do not store chain-of-thought. Store concise decisions, evidence references, structured outputs and execution events instead.

## 9. Implementation steps

1. Audit current LangGraph checkpointer/thread ID usage and Temporal task/run IDs.
2. Implement a fresh task context namespace and tests proving unrelated tasks cannot share transient state.
3. Implement context manifest, token accounting and per-agent budgets.
4. Add scoped memory and source provenance; start with approved structured facts and SOP snippets.
5. Add retrieval, summarization and memory review lifecycle.
6. Run Graphify evaluation for internal coding agents only; document benchmark results and adoption decision.
7. Tune retrieval and prompt caching based on measured token cost and task accuracy.

## 10. Testing and definition of done

- Two tasks assigned to the same agent cannot see each other's transient chat or tool outputs unless explicitly linked.
- Resuming the same task restores its durable execution state.
- Company A memory is never visible to Company B.
- Every retrieved business fact has source/provenance and a version/status.
- Token telemetry is available per company/agent/task.
- Context reduction does not regress golden-set accuracy beyond an agreed tolerance.
- Memory correction/deletion and expiry tests pass.
- Graphify spike produces a written go/no-go decision with quality, token, latency and security measurements.

## 11. Risks and decisions

- Do not call this reinforcement learning. This phase is context engineering and controlled memory management; model training is a separate future project.
- Do not use a single global conversation thread for all work performed by an agent.
- Do not confuse clearing transient context with deleting the audit trail or business records.

## 11. Decision changes (11 December 2026)

This document was written without the code at hand. Before building, the code was read against it. What was found, and what was decided:

| Proposed | Decided | Why |
| --- | --- | --- |
| LangGraph checkpoints keyed by `task_run_id`, so tasks do not share state | Nothing to build. Tests were added that prove it | Opsdesk has no LangGraph. Its own runtime (`apps/api/src/opsdesk_api/runtime`) builds every step's prompt from the task, that task's earlier steps and nothing else, and keeps no thread between tasks. A task was already isolated |
| Token telemetry per company, agent and task | Nothing to build | Phase 15 already writes a `usage_records` row for every step and chat answer: model, tokens in and out, cost, connections used |
| Conversation summaries at checkpoints (`context_summaries`) | Left out | A chat already sends the newest 40 messages or 24,000 characters and tells the model that earlier ones are left out. No chat has been long enough to need more |
| `agent_memory_items`, `knowledge_entities`, `knowledge_edges` | One table, `knowledge_notes`: a note in plain sentences, for every agent or for one | Nobody has used the app with a real model yet. A graph of entities and edges needs to know what companies actually write down, and that is not known. Notes can be turned into a graph later; the reverse is not true |
| `pgvector` and retrieval of relevant chunks | Left out. All approved notes are given while they fit 6,000 characters; beyond that the ones that share the most words with the task | A company has at most 200 short notes. Word overlap needs no extension, no embedding calls and no second provider |
| `context_manifests`, one row per model call | One column, `usage_records.note_ids` | The usage row already says which step of which task, by which agent, with which model. The only thing missing was which notes it was given |
| Memory proposals reviewed by policy | An agent suggests with a tool; a person with `agents.edit` approves or rejects. No automatic approval | "Memory writes are allow-listed" (section 8): the simplest list is "a person said yes" |
| Memory expiry (`expires_at`), confidence | Left out | A person removes a note that no longer holds. The list shows how often and when each note was last given, so unused ones are easy to find |
| Per-agent token budgets | Left out | The plan's monthly action limit (Phase 15) already stops a company. A budget per agent would be a second limit nobody has asked for |
| Graphify spike for Opsdesk's own coding agents (section 4, step 6) | Not done | It is about how Opsdesk itself is developed, not about the product. It needs its own decision by the owner |
| Depends on Phase 17 | It does not | Phase 17 is not built. Nothing here needs tracing |

## 12. Outcome (as delivered)

### What exists

- **Knowledge**: a company's notes for its agents (Settings → Knowledge). A note has a title and up to 1,500 characters of text, and is for every agent or for one. Admins and owners add, change and remove notes; everyone in the company can read them. A company has 200 at most.
- **Agents are given the notes** that are for them with every step of a task and every chat answer, in a block of their own before the task, and are told that this is what the company's people wrote down or approved. When a note and the task contradict each other, the agent does what it is asked and says that the note says otherwise.
- **Agents suggest notes.** With the `suggest_note` tool, in a task or a chat, an agent writes down something lasting it was told or found. The suggestion waits under "Suggested by agents" with the agent and the task it came from. No agent is given it until an admin or owner approves it; a rejected one is gone, and the same words are not suggested again. One suggestion per step or answer, 30 waiting at most.
- **It is on record what an agent was given.** Each step's and each chat answer's usage row names the notes that were in the prompt. The list shows for each note how often agents were given it and when last.
- **A task starts clean**, as before, and this is now tested: a second task of the same agent is told nothing of the first one's result. What carries over is only what a person approved.
- **Nothing an outsider writes can pass for a note.** The notes stand in a tag only Opsdesk opens; the same tag inside a task, an email, a file or a note itself is defused.
- **API:** `GET /knowledge`, `POST /knowledge`, `PATCH /knowledge/{id}`, `POST /knowledge/{id}/decision`, `DELETE /knowledge/{id}`. Every change is in the audit log (`knowledge.created`, `.updated`, `.suggested`, `.decided`, `.deleted`), and the screen follows changes made elsewhere.
- **Tables** (migration `0018`): `knowledge_notes` with row-level security, and the column `usage_records.note_ids`.
- **Tests:** 20 new pytest tests (`tests/test_knowledge.py`: who may change notes, another company sees none, which notes are chosen when they do not fit, what reaches the model in a task and in a chat, the fence, suggestions and their limits, the usage row), 11 new Vitest tests, and one Playwright test that writes a note, sees the agent answer with it, has the agent suggest one and approves it.

### What changed for people who used the app before

- **Settings has a new section, Knowledge**, between Agents and Task statuses.
- **Every agent has one more tool**, `suggest_note`. An agent may now say in a chat that it suggested a note.
- **Prompts are a little longer** for a company that has notes: at most about 1,500 tokens per step.

### Not verified

- **A real model.** Whether Claude uses the notes well, and whether it suggests notes worth keeping or too many, has only been tried against the tests' stand-in model. Try it in the owner's trial: write two or three notes, give an agent a task they matter for, and tell an agent in chat to remember something.
- **The choice of notes when they do not fit** is by shared words. It has never met a company with more notes than fit.
