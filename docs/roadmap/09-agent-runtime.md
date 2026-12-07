# Phase 09: AI agent runtime (LangGraph + model providers)

> Status: **Proposed** · Depends on: 08 · Estimated effort: 1–2 weeks

## 1. Goal

`action` and `message` nodes are executed by an AI agent that reasons, calls permitted tools, returns structured output and respects the agent's provider, prompt and approval policy.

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
| Agent framework | **LangGraph** (graph per node type: extract, validate, draft, decide) |
| Model clients | `langchain-anthropic`, `langchain-openai`, `langchain-google-genai` via `init_chat_model`; or **LiteLLM** as a unified gateway if more providers are needed |
| Default models | Claude family (configurable IDs, e.g. `claude-sonnet-5-5` for most steps, `claude-haiku-5-5` for cheap classification, `claude-opus-5-5` for hard reasoning). Never hard-code IDs; keep a model registry table |
| Structured output | Pydantic schemas with provider-native structured output / tool calling |
| Tracing | **Langfuse** (cloud free tier to save local RAM) or LangSmith; OpenTelemetry GenAI conventions |
| Secrets | Envelope encryption: data key per company, master key in KMS (AWS KMS / GCP KMS); `cryptography` Fernet/AES-GCM locally |
| Evals | **promptfoo** or pytest-based golden datasets |

## 4. Architecture

```
Temporal activity execute_node(task, node)
  → AgentRuntime.run(agent_config, node_config, context)
       ├─ ModelRouter: provider + model + key (managed | BYOK) + fallback
       ├─ ToolRegistry: only tools the agent is allowed; each tool = typed function calling connectors
       ├─ LangGraph graph: plan → act (tool calls) → verify → produce structured result
       ├─ Guardrails: untrusted content wrapped & labelled; side-effect tools require approval per policy
       └─ Usage meter: tokens/cost → usage_records (Phase 15)
  → result {fields, output, validation, requires_approval?, events[]}
```

- **Side effects never happen inside the LLM loop directly** when policy requires approval: the agent proposes an action; the workflow's approval node gates it; execution happens after the signal.
- Prompt caching (Anthropic) for long system prompts and tool definitions to cut cost.
- Context: task input, attachments (Phase 11), relevant company data; memory via `pgvector` later.

## 5. Implementation steps

1. Model registry + provider settings + key storage (encrypted) + Settings UI for BYOK key entry (write-only field).
2. `ModelRouter` with retries, timeouts, fallback; unit tests with fake models.
3. Tool interface (`name`, Pydantic args, `run(ctx)`, `side_effect: bool`) + registry; start with internal tools (lookup task, company data) and stubs for connectors.
4. First LangGraph graphs: **document extraction** (invoice → fields), **draft message**, **classify/route**.
5. Integrate into `execute_node` activity; map results to steps, fields, validation.
6. Langfuse tracing; cost calculation.
7. Prompt-injection defences: system prompt rules, content delimiting, tool allow-list, output schema validation.
8. Eval suite with 20–50 golden examples per graph; run in CI on demand (costs money: manual trigger).

## 6. Testing and definition of done

- Unit tests with deterministic fake chat models.
- Recorded-response tests (VCR-style) for provider adapters.
- Evals meet target accuracy (e.g., ≥ 95% field accuracy on sample invoices).
- E2E demo: "Post invoice" workflow extracts fields from a sample PDF, requests approval, completes.

## 7. Dependencies and prerequisites

- Phase 08 engine; Phase 11 for document inputs (can start with text inputs).
- API keys for at least one provider (Anthropic recommended).

## 8. Scalability and extensions

- Dedicated Temporal task queue for LLM activities; concurrency limits per provider and per tenant (rate limits).
- Batch API for non-urgent bulk work (cheaper).
- Agent memory and RAG over company documents with `pgvector`.
- MCP servers as a standard way to add tools.
- Fine-grained model choice per node in the builder.
