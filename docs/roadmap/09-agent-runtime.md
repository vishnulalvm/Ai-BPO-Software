# Phase 09: AI agent runtime (model providers)

> Status: **Done** · Depends on: 08 · Estimated effort: 1–2 weeks

## 1. Goal

`action`, `message` and `condition` steps are done by the agent's AI model: it reads the task, looks up what it is allowed to, and answers in a fixed shape that becomes the step's line, the task's fields, its check and its result. Which provider answers, and who pays, is the company's choice.

## 2. Requirements

**Functional**
- Provider per agent: Claude, OpenAI, Gemini (matches `ModelProvider`); company default + enabled providers from Settings.
- Two billing modes: platform-managed keys and BYOK (bring your own key).
- Tool calling limited to the agent's `tools` (integration ids) and node config.
- Structured outputs (e.g., invoice fields → `TaskField[]`, validation result).
- Agent prompt/instructions versioned with the workflow.

**Non-functional**
- Keys never reach the browser; BYOK keys encrypted at rest.
- Timeouts, retries with backoff, fallback model on provider outage.
- Every LLM call traced (prompt, tokens, cost, latency) for debugging and billing.
- Guardrails against prompt injection from external content (emails, documents).

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Model clients | The providers' own SDKs: `anthropic`, `openai` (Responses API), `google-genai`, each behind one small interface of ours, `ChatModel` (D1) |
| The loop | Our own: ask, run the lookups the model asks for, ask again, at most 6 rounds (`runtime/agent.py`). No agent framework (D1) |
| Models | A registry in code (`runtime/registry.py`): two tiers per provider, `fast` for conditions and `standard` for actions and messages, each with a second model and a price. `OPSDESK_AI_MODELS` replaces any id without a deploy (D3) |
| Structured output | A Pydantic model per kind of step; its JSON Schema goes to the provider's own structured-output feature, and the answer is validated again on arrival |
| Tracing | The table `model_calls` in PostgreSQL: one row per call to a provider (D2) |
| Secrets | `cryptography` Fernet with the server's `OPSDESK_SECRETS_KEY` (several keys: the first seals, all open, for rotation). Required in staging and production. KMS comes with deployment (D4) |
| Evals | A pytest file of golden cases that calls a real provider, run on purpose: `just evals` (D7) |

## 4. Architecture

```
Temporal activity "perform" (engine/activities.py), heartbeating so a cancelled task stops its call
  executor of the step's kind (engine/executors.py)  ─▶  AgentRuntime.act | write | judge (runtime/agent.py)
     ├─ access:   is the provider switched on for the company, and whose key pays?  (modules/ai/access.py)
     │            none ─▶ the step says what is missing and where to fix it, and the task stops (since Phase 30)
     ├─ prompt:   who the agent is, what it can and cannot reach, whose instructions count  (system)
     │            the task in <task> tags, what earlier steps found and tool results in <material> tags (guard.py)
     ├─ tools:    only those offered for the step; arguments checked; a tool that changes something outside
     │            does not run while the agent's policy asks for a person  (tools.py)
     ├─ ModelRouter.complete  (router.py)
     │            retries with backoff when the provider is busy, then the tier's second model;
     │            one model_calls row per call, with prompt, answer, tokens, cost and time
     └─ answer:   validated against the step's shape ─▶ Outcome (detail, fields, validation, output, branch)
  ModelRouter.settle ─▶ one usage_records row for the step
```

- **Changed in Phase 30:** a step that could not be done stops its task and waits for a person; it does not say "Not run" and go on, as the next line describes. See [30 — Flows](../next-implementation-docs/30-flows.md), section 3.
- **Nothing is pretended.** A step whose provider is not set up says "Not run" with the reason. A step the model says it cannot do with what it has (`done: false`, `ready: false`) says "Not run" with the model's sentence. A condition that cannot be judged takes its first branch, which in the standard workflow leads to a person.
- **A provider that fails is a failed step, not a failed sentence.** The router's errors become a line people can act on ("Claude is busy or cannot be reached right now. Retry the task in a few minutes."), the task is `failed` and can be retried.
- **Keys.** The server's own keys are environment variables of the worker. A company's own key is sealed before it is stored, opened only in the worker at the moment of a call, and never returned by any endpoint: the API answers with the last four characters and the day it was saved.
- **Side effects never happen inside the model's loop** when the agent's policy asks for a person. There is no tool that changes anything outside yet; the rule is in `Toolbox` for when there is.

### Decision changes (made while building)

| # | Planned | Built | Why |
| --- | --- | --- | --- |
| D1 | **LangGraph** graphs per kind of step, model clients through `langchain-*` and `init_chat_model` | The three official SDKs behind `ChatModel` (`complete(request) -> reply`), and a plain loop | A step is one question with a few lookups, not a graph. The providers differ exactly where a wrapper hides things: thinking that must be sent back as it came, refusals, cache accounting, how a shape is guaranteed. Going through their SDKs keeps those in our hands, with three dependencies in place of a framework. Phase 10 (chat) can decide again for itself |
| D2 | **Langfuse** (or LangSmith) for traces | `model_calls` in our database, under the same row-level security as everything else | The prompt holds customers' invoices and emails. Keeping them in the company's own rows needs no second processor, no account and no RAM. Phase 17 can export from the table |
| D3 | A model registry table | A registry in code, with `OPSDESK_AI_MODELS` to replace ids | Model ids change with deploys, and a price belongs next to its id. A table would need a screen nobody asked for |
| D4 | Envelope encryption: a data key per company, the master key in KMS | One server key (Fernet, rotation by listing several) | There is no cloud account yet. `Vault` (`core/secrets.py`) is the one place that seals and opens; KMS replaces its inside in Phase 18 |
| D5 | Fallback model on provider outage | The router tries the tier's model `OPSDESK_AI_ATTEMPTS` times with backoff (honouring `retry-after`), then the second model of the same provider. The SDKs' own retries are off | One place decides how often a call is tried and records each try. Falling back to another provider would move a company's data to a provider it did not choose |
| D6 | The tool allow-list is the agent's `tools` | Agents have two tools, both read this company's tasks (`find_tasks`, `read_task`). The agent's connections are named to the model as things it cannot use yet | Connections cannot do anything before Phases 12 and 13. `CONNECTORS` in `tools.py` is where their tools will be listed |
| D7 | 20–50 golden examples per graph, a target accuracy | 15 cases across the three kinds of step, pass or fail each, run by hand | A start that exists. No run has been made: there is no provider key on the development machine |
| D8 | E2E: "Post invoice" extracts fields from a sample PDF | The end-to-end tests run the real worker and the real SDK against a local stand-in for the Messages API (`e2e/model.mjs`) | Files arrive in Phase 11. A test must never spend a real key, and a faked executor would not have tested the adapter |
| D9 | — | **A gateway per provider:** `OPSDESK_AI_BASE_URLS` | A deployment can put its own gateway in front of a provider, and it is what points the end-to-end worker at the stand-in |
| D10 | — | **`ready` and `problem`:** `GET /providers` says for each provider whether agents can use it now, and what is missing whether or not it is switched on | The switch in Settings is shown at once, before the server answers. What is missing must not depend on it |

Other rules that were settled:

- **Who pays.** Managed: the server's key. BYOK: the company's key. A saved key is not used while Opsdesk pays. Every call records whose key it used.
- **Usage.** One `usage_records` row per step that reached a model, with the tokens of all its calls and their cost in rupees (the provider's list price in dollars times `OPSDESK_AI_USD_INR`), whoever paid the provider. What Opsdesk charges for a step, invoices and limits are Phase 15.
- **Messages are written, not sent.** The draft goes to the task's result. A message set to send says "Not sent: agents cannot send a message yet."
- **Time.** One model call may take `OPSDESK_AI_TIMEOUT_SECONDS` (240 since Phase 28; it was 120), a step with all its calls 8 minutes (its activity 10). A worker makes `OPSDESK_AI_MAX_CONCURRENT` (4) calls at the same time.
- **The agent's instructions** are its purpose and description as they are saved when the step runs, plus the step's own text from the workflow version the task runs on. The exact prompt of every call is in `model_calls`.

## 5. Implementation steps

1. `runtime/chat.py` (the interface and its errors), `runtime/providers/` (one adapter per provider), `runtime/registry.py`.
2. Migration `0007_agent_runtime`: `provider_keys`, `model_calls`. `core/secrets.py`. `modules/ai` (access, the keys' endpoints).
3. `runtime/router.py`: retries, the second model, the record of each call, the step's usage.
4. `runtime/guard.py`, `runtime/tools.py`, `runtime/agent.py`: the prompt, the lookups, the three kinds of step.
5. Executors for `action`, `message` and `condition`; the activity heartbeats.
6. Web: provider status and the company's keys in Settings.
7. End-to-end with a stand-in model; evals on demand.

## 6. Testing and definition of done

- Unit tests with chat models that answer from a script (`tests/ai.py`).
- Each adapter against recorded wire formats: what is sent, how an answer, a refusal and each error are read.
- The engine with a scripted model: a task runs through its workflow and shows what the model found.
- E2E: the worker calls a stand-in provider over HTTP; a company saves its own key and its agent works with it.
- Evals: `just evals`, by hand, with a real key.

## 7. Dependencies and prerequisites

- Phase 08 engine; Phase 11 for document inputs (text until then).
- An API key for at least one provider to see an agent work outside tests.

## 8. Scalability and extensions

- Dedicated Temporal task queue for model calls; limits per provider and per company.
- Batch API for non-urgent bulk work (cheaper).
- Agent memory and RAG over company documents with `pgvector`.
- MCP servers as a standard way to add tools.
- Model choice per step in the builder; a third tier for hard reasoning.

## 9. Outcome (as delivered)

### What exists

- **Tables** (migration `0007_agent_runtime`): `provider_keys` (a company's sealed key per provider, its last characters, who saved it) and `model_calls` (per call: agent, task, step, purpose, provider, model, whose key, outcome, tokens in and out, cache reads and writes, cost, time taken, the request and the answer, the provider's request id). Both under row-level security.
- **The runtime** (`apps/api/src/opsdesk_api/runtime/`): `chat.py`, `providers/claude.py`, `providers/openai.py`, `providers/gemini.py`, `registry.py`, `router.py`, `guard.py`, `tools.py`, `agent.py`.
- **API:** `GET /providers`, `PUT /providers/{provider}/key`, `DELETE /providers/{provider}/key` (the two that write need `settings.edit`; the key is in the request once and in no answer).
- **Settings:** `OPSDESK_ANTHROPIC_API_KEY`, `OPSDESK_OPENAI_API_KEY`, `OPSDESK_GEMINI_API_KEY`, `OPSDESK_SECRETS_KEY`, `OPSDESK_AI_MODELS`, `OPSDESK_AI_BASE_URLS`, `OPSDESK_AI_TIMEOUT_SECONDS`, `OPSDESK_AI_ATTEMPTS`, `OPSDESK_AI_MAX_CONCURRENT`, `OPSDESK_AI_USD_INR`. All are in `apps/api/.env.example`.
- **What runs for real:** an action reads the task and reports a line, rows for the task's table, the outcome of a check and a result. A message is drafted into the task's result. A condition picks its branch from the workflow's question, the company's approval rules and what the task holds. Each can look up the company's other tasks, except a condition.
- **What still stands in:** notifications and loops write "Not run". No step reaches anything outside Opsdesk, so the standard workflow's "Save the result" step asks the model and is told there is nowhere to save to.
- **Web app:** Settings, AI providers shows for each provider "Ready for agents." or what is missing. A company that pays its providers itself enters, replaces and removes its key there. Other windows follow over `settings.*` events. A task's result keeps its line breaks. Fixed on the way: the Settings page scrolled sideways on a phone.
- **Tests:** 698 pytest tests (99% coverage), 225 Vitest tests, 15 Playwright tests. New: the adapters at HTTP level, the keys and their encryption, the router (retries, waits, the second model, the record), the agent's steps with a scripted model (what it is told, what it may look up, what its answer becomes, an instruction hidden in a task's text), the engine with a scripted model, and end to end with the stand-in. `just ci` passes locally.

Playwright starts the stand-in model (port 8012) next to Temporal, the worker and the API. The test environment empties every provider key and gives Claude a key that opens only the stand-in, so a key in a developer's `.env` is never spent by a test.

### Not verified

- **No call to a real provider has been made.** There is no provider key on the development machine. What is checked: the requests each SDK sends and the answers it reads, against the providers' documented formats, and the whole path against the stand-in. The first real run needs `OPSDESK_ANTHROPIC_API_KEY` in `apps/api/.env` and a restart of `just worker`.
- **The evals have not been run**, for the same reason. `just evals` is skipped without a key.
- **Model ids and prices** in `registry.py` were read from the providers' pages on 8 December 2026 and are not checked by any test.

### Left open for later phases

- **Connections** (Phases 12 and 13). Agents cannot read a mailbox, a sheet or the books, and cannot send. Until then the "Save the result" step costs a model call that can only say what is missing.
- **Documents** (Phase 11). A task names the files it came with; the model cannot open them.
- **"Send after approval"** still asks before the message is written, so the person approves without seeing the draft (Phase 12, with sending).
- **Chat** (Phase 10). Agents still answer with one fixed line.
- **A screen for the record of model calls.** The rows are there; nothing shows them, and nothing deletes old ones. Retention needs a decision before real customers (Phase 17).
- **A key is not tried when it is saved.** A wrong key shows on the first task: "Claude did not accept this company's API key."
- **Limits.** A worker makes four calls at a time; there is no limit per company or per agent, and the monthly action limit in Settings is not enforced (Phase 15).
- **KMS** for the server's secrets key (Phase 18).
- **A snapshot of the agent's instructions per task.** A task keeps its workflow version; the agent's purpose and description are read when each step runs.
- **Smaller things:** OpenAI and Gemini are not told how much effort a step is worth (Claude is); the step's activity has no heartbeat timeout, so a worker that dies mid-call is noticed only when the activity's 10 minutes are over; refusals are handled by trying the second model from our side, not by the provider's own fallback feature.
