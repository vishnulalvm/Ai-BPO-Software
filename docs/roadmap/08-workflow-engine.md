# Phase 08: Workflow engine (Temporal)

> Status: **Proposed** · Depends on: 06, 07 · Estimated effort: 1–2 weeks

## 1. Goal

Workflows drawn in the Agent Builder actually run: durable, retryable, pausable, waiting on human approval when needed. Every task is one Temporal workflow execution whose progress drives the UI.

## 2. Requirements

**Functional**
- Interpret the builder graph node kinds: `trigger`, `action`, `condition`, `approval`, `message`, `notification`, `delay`, `loop`.
- Task actions map to Temporal: pause/resume (signals), cancel (cancellation), retry (reset/new run from failed step).
- Approval node blocks until a decision signal or timeout policy ("Remind after 4 hours", "Reject after 1 day").
- Triggers: manual (UI/chat), schedule, webhook/event (email, file, sheet row — wired in Phases 12–13).
- Step progress, events and outputs persisted to `task_steps`/`task_events` and streamed.

**Non-functional**
- Survives worker restarts and deploys mid-execution.
- Deterministic workflow code; all side effects in activities.
- Running tasks keep the workflow version they started with.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Engine | **Temporal** — `temporal server start-dev` locally, **Temporal Cloud** or self-hosted in prod |
| SDK | **temporalio** Python SDK |
| Worker | `apps/worker` (separate process, same uv workspace, shares models/repositories with API via a `packages/core` Python package) |
| Expression evaluation (conditions) | Safe evaluator: **JSONLogic** (`json-logic-py`) or **CEL** (`cel-python`); never `eval` |

## 4. Architecture

```
POST /tasks ─▶ API creates task row ─▶ temporal.start_workflow("GraphWorkflow", {taskId, workflowVersionId}, id=task:{id})
                                         │
GraphWorkflow (deterministic interpreter)
   load graph (activity) → topological walk from trigger
   for node:
     action/message/notification → execute_node activity (calls agent runtime / connectors)
     condition → evaluate_condition activity → choose branch handle b0/b1...
     approval → create_approval activity → wait_condition(decision signal | timer)
     delay → workflow.sleep()
     loop → iterate items (child workflow per item when large)
   each transition → record_step activity (DB + outbox → SSE)
Signals: approve(decision, by, comment), pause, resume
Queries: current_state  (for debugging)
```

- **Graph interpreter** pattern (one generic workflow) instead of generating code per graph. Graph versions are immutable, so replay stays deterministic.
- Activities have explicit timeouts and retry policies (non-retryable for validation errors).
- Activities set `app.company_id` for RLS.
- Use `workflow.patched()` / Worker Versioning for interpreter code changes.

## 5. Implementation steps

1. Install Temporal CLI (`brew install temporal`); `just temporal` runs dev server; UI at :8233.
2. Extract shared Python package (`packages/core`: models, repositories, settings) used by API and worker.
3. Graph validator + compiler to an execution plan (normalised adjacency, branch map). Unit tested.
4. `GraphWorkflow` with signal/query handlers; stub activities that log and succeed.
5. API wiring: start on task create; signals on approval decision and task actions; cancellation.
6. Step recording → outbox → SSE; progress/ETA computed from plan.
7. Schedules (Temporal Schedules) for "On a schedule" triggers.
8. Replace stubs with real executors incrementally (Phase 09 agent runtime, 12/13 connectors, 16 notifications).

## 6. Testing and definition of done

- Temporal **time-skipping test environment** for workflows: approval timeout, reminder, pause/resume, cancel, retry after failure.
- Replay tests against recorded histories to catch non-determinism.
- E2E: create task from UI on a demo workflow with an approval node → card moves to waiting → approve → completes; all live.

## 7. Dependencies and prerequisites

- Phases 06 (mutations, outbox) and 07 (SSE).
- Temporal CLI.

## 8. Scalability and extensions

- Scale workers horizontally; separate task queues per workload (LLM-heavy vs connector I/O) and per large tenant.
- Child workflows for loops over many items; continue-as-new for long histories.
- Visual run replay in the builder (highlight current node) using step events.
- Marketplace of workflow templates per department.
