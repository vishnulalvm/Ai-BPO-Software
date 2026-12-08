# Phase 08: Workflow engine (Temporal)

> Status: **Done** · Depends on: 06, 07 · Estimated effort: 1–2 weeks

## 1. Goal

Workflows drawn in the Agent Builder actually run: durable, retryable, pausable, waiting on human approval when needed. Every task is one Temporal workflow execution whose progress drives the UI.

## 2. Requirements

**Functional**
- Interpret the builder graph node kinds: `trigger`, `action`, `condition`, `approval`, `message`, `notification`, `delay`, `loop`, and `handoff` (the builder has had it since Phase 06).
- Task actions reach the run: pause, resume, cancel, retry (a new run from the failed step), hand off.
- Approval node blocks until a decision or its timeout policy ("Remind after 4 hours", "Reject after 1 day").
- Triggers: manual (UI/chat), schedule, webhook/event (email, file, sheet row — wired in Phases 12–13).
- Step progress, events and outputs persisted to `task_steps`/`task_events` and streamed.

**Non-functional**
- Survives worker restarts and deploys mid-execution.
- Deterministic workflow code; all side effects in activities.
- Running tasks keep the workflow version they started with.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Engine | **Temporal** — `temporal server start-dev` locally (`just temporal`), **Temporal Cloud** or self-hosted in prod |
| SDK | **temporalio** Python SDK (1.37) |
| Worker | The package `opsdesk_api.engine` inside `apps/api`, run as a second process: `python -m opsdesk_api.engine` (`just worker`). Same code and image as the API, another command (D1) |
| From the API to Temporal | A note in the database, written in the transaction of the change; the worker delivers it (D2). The API has no Temporal client |
| Conditions | The first branch, until an agent can judge the rule (D6). No expression language |

## 4. Architecture

```
A person's action (create, pause, resume, cancel, retry, hand off, approve, reject)
  API, one transaction:  change the task  +  Journal.record (activity line, event)  +  task_signals row
                                                                  │ commit ─▶ NOTIFY opsdesk_engine
Worker process (python -m opsdesk_api.engine)
  Dispatcher   claim the notes ─▶ Temporal: signal-with-start "TaskRun", id task-<task id> ─▶ delete the notes
               every 20 s: hand out the repeating tasks that are due      every round: heartbeat (GET /engine)
  TaskRun      one execution per task. Deterministic: it decides and waits, nothing else
     begin ─▶ loop:  read the task (View)  ─▶  rebuild the walk through the plan from the task's list of steps
                     paused / held        ─▶  wait for a wake
                     waiting_approval     ─▶  wait for a wake, a reminder timer or the expiry timer
                     approval step        ─▶  ask (activity: approval request, event)
                     delay step           ─▶  durable timer
                     other steps          ─▶  perform (activity: the step's executor)  ─▶  move (activity)
  Activities   one short transaction each, as the API's database role with the company's RLS context:
               lock the task, check the run still owns it and the task is where the run thinks, write, answer
               with the task as it now is
```

- **Graph interpreter** (one generic workflow), not generated code per graph. Saved workflow versions are immutable.
- **The database is the truth, the workflow follows.** A person's action changes the task's row at once, in the API. The wake only says "look again". The workflow keeps no position of its own, so a run can be lost, restarted or replaced and the task goes on from its list of steps.
- Activities have explicit timeouts and retry policies: database writes are tried until they pass; a step's work three times, then the task is `failed`; `StepFailedError` (a reason for people) is not retried.
- The workflow runs in the SDK's sandbox. `plan.py` and `messages.py` are pure and imported into it.

### Decision changes (made while building)

| # | Planned | Built | Why |
| --- | --- | --- | --- |
| D1 | `apps/worker` and a shared `packages/core` | The engine is a package in `apps/api`, started as a second process | The worker needs the API's models, repositories, services and `Journal`. Moving them to a third package is a large rename with no gain today; one package and two commands gives the same deployment (two processes that scale apart). Split it when the worker needs dependencies the API must not carry |
| D2 | The API calls Temporal: `start_workflow` on create, signals on actions | The API writes a `task_signals` row in the same transaction; the worker's dispatcher (`LISTEN` plus a 5-second look) does signal-with-start and deletes the row | A database change and a call to Temporal cannot be made atomic. With the note, a change is never saved without its wake and never woken without being saved, a request does not wait for Temporal, and the API works while Temporal is down: the notes wait. The same pattern as the event outbox of Phase 07 |
| D3 | Signals carry the action (`approve(decision, by, comment)`, `pause`, `resume`); cancel is Temporal cancellation; retry is a reset | One signal, `wake`, with no content. The action is already in the database; the workflow reads the task | Two places that both hold the task's state can disagree. With one, a signal can arrive twice, late or not at all (the periodic look covers it) and the result is the same. Retry starts a new execution that goes on from the task's steps |
| D4 | — | **Fencing:** `tasks.temporal_run_id` names the execution that owns the task. Every write of another execution is refused | Two executions can exist for a moment (a retry while the old one ends, a run started twice). Only one may write |
| D5 | Tasks keep the workflow version they were created with | A task takes the agent's active workflow when it **starts** (and again when it is handed to another agent), and keeps it from then on | A task can wait in the queue for days; starting it on a workflow that was replaced meanwhile helps nobody. An agent without a saved workflow runs `standard_graph()`, the same flow the builder draws for it |
| D6 | Conditions evaluated with JSONLogic or CEL | A condition takes its first branch and says so in its step ("Took “Yes”: checks cannot be judged yet") | The builder's rule is a sentence ("Amount over ₹50,000"), not an expression. Judging it is the agent's job (Phase 09). An expression language would need a different builder |
| D7 | The compiler rejects graphs it cannot run | A plan is always made: each step runs once at most, several next steps run from top to bottom (each with what follows it), a path that leads nowhere ends. Saving a workflow now refuses a connection back to an earlier step and a delay without a usable time | Workflows saved before these rules must still run, and a run must never stop because of how a graph is drawn |
| D8 | Stub activities that log and succeed | Executors per kind of step (`executors.py`). Those that need a tool, a model or delivery write "Not run: …" under the step and go on; a finished task with such steps says so in its output | Nothing is pretended: the screen shows which steps did real work. Phases 09, 12, 13 and 16 replace one executor each |
| D9 | Temporal Schedules for repeating tasks | The dispatcher's clock: every 20 seconds it asks the database which companies have a schedule that is due (`due_schedule_companies()`) and runs `ScheduleService.run_due` for each. `POST /schedules/run-due` is gone | The schedules, their rules and "run once however often it is asked" are already in the database. A second copy in Temporal would have to be kept in step on every edit |
| D10 | Pause as a signal | Pause is a status. A paused task finishes the step that is at work, keeps what it did, and does not start the next one; a step's work is not interrupted and not done twice | The step may have changed something outside. Cancel does not wait for the step |
| D11 | — | **Pace:** `OPSDESK_ENGINE_STEP_SECONDS` (2 in local development, 0 elsewhere) is waited before each step that stands in for real work | Without it a run is over before the board has drawn it. It is the worker's setting and visible as such; the browser pretends nothing |
| D12 | — | **Heartbeat:** the dispatcher writes `engine_status.seen_at` each round; `GET /api/v1/engine` answers `{running}`; the web app says "Agents are not working right now." when it is false | A queued task with no worker running looks exactly like a slow agent |
| D13 | Replay tests against recorded histories | Not built. See "Left open" | There are no histories from production yet, and the workflow holds no state that a code change could contradict (D3): what a replay would protect is small today |

Other rules that were settled:

- **Agents that cannot work.** A task of a paused or switched-off agent is not started: its execution waits (`held`). Resuming the agent wakes its queued tasks. A task that is already under way goes on.
- **Handoff.** A handoff step gives the task to its agent, unless that agent is missing, switched off, or already had the task (no circles): then the step is skipped and says why. After the last step, the chain a person chose (`task.route`) is followed. The next agent's workflow starts from the top, in a fresh execution (continue-as-new).
- **Delays** are durable timers. A pause does not stop the clock: a task resumed after the time is over goes on at once.
- **Approvals.** "Remind after 4 hours" writes a line in the task's log and the activity feed every 4 hours; "Reject after 1 day" rejects the request and the task. A message set to "Send after approval" asks first. Who may decide is still any member with `approvals.decide` (the step's "approver" is Phase 14).
- **Tasks from before the engine** have steps that name no workflow step. They run down their own list. Seeded tasks that are drawn as running are left alone until someone acts on them.
- **The engine's name.** What an agent does is logged under the agent's name; `EngineContext` stands in for a person in `Journal` and the services.

## 5. Implementation steps

1. Temporal CLI (`brew install temporal`); `just temporal` runs the dev server, its own screen at :8233; `just worker` runs the worker.
2. Migration `0006_workflow_engine`: notes, the step a row belongs to, the owning execution, the heartbeat.
3. `engine/plan.py`: graph to plan, and the walk through it. Unit tested, pure.
4. `engine/workflow.py` (`TaskRun`), `engine/runs.py` and `engine/activities.py`, `engine/executors.py`.
5. API wiring: every action leaves a note; approvals and task actions change the status only and the run follows.
6. `engine/dispatcher.py`: notes to Temporal, the clock, the heartbeat. `engine/__main__.py`: the process.
7. Web: the browser stops asking for due tasks; the notice when no worker runs.
8. Replace executors with real ones (Phase 09 agent runtime, 12/13 connectors, 16 notifications).

## 6. Testing and definition of done

- Temporal's **time-skipping test server** with a worker in the test process, against the test database: approval, rejection, reminder, expiry, pause and resume, cancel, failure and retry, delay, handoff, a lost execution.
- The workflow alone, with scripted activities in place of the database.
- E2E: create a task from the UI for an agent whose workflow asks for approval → it starts by itself → the request appears → approve → it completes; in two windows, live.

## 7. Dependencies and prerequisites

- Phases 06 (mutations, outbox) and 07 (SSE).
- Temporal CLI. The Python SDK downloads its time-skipping test server on the first test run and keeps it.

## 8. Scalability and extensions

- Scale workers horizontally: Temporal shares the runs, and dispatchers share the notes (`FOR UPDATE SKIP LOCKED`). Separate task queues per workload (LLM-heavy vs connector I/O) and per large tenant.
- The dispatcher's `LISTEN` needs a direct database connection, like the relay's (Phase 18).
- Child workflows for loops over many items; continue-as-new for long histories.
- Visual run replay in the builder (highlight current node): steps carry `node_id` for this.
- Marketplace of workflow templates per department.

## 9. Outcome (as delivered)

### What exists

- **Tables** (migration `0006_workflow_engine`): `task_signals` (the notes; row-level security; the API may only insert), `engine_status` (one row), `tasks.temporal_run_id`, `task_steps.node_id`, `approvals.node_id`, the functions `claim_task_signals(batch)`, `delete_task_signals(ids)` and `due_schedule_companies()`, and the trigger that notifies the worker. Tasks that were queued got a note.
- **The engine** (`apps/api/src/opsdesk_api/engine/`): `plan.py` (plan, walk, the standard workflow), `messages.py` (what crosses between workflow and activities), `workflow.py` (`TaskRun`), `runs.py` (`RunService`: begin, look, perform, move, ask, remind, expire, fail), `activities.py`, `executors.py`, `dispatcher.py`, `__main__.py`.
- **API changes:** creating a task lists the first steps of the agent's workflow and leaves a note; task actions, handoff and decisions change the status, leave a note, and no longer move steps themselves; `POST /schedules/run-due` is removed; `GET /api/v1/engine` is new; resuming an agent wakes its queued tasks; saving a workflow checks for circles and unusable delays.
- **What runs for real:** the order of steps and branches, approval steps with reminders and expiry, messages that wait for approval, delays, handoff steps and chosen chains, pause, resume, cancel, retry, failure after three tries, repeating tasks on the server's clock. Each step is written to the task and streamed (`task.updated`), with the progress and, before a delay, the time left.
- **What stands in:** actions, messages, notifications and loops write "Not run: …" and go on; conditions take the first branch.
- **Web app:** no `runDueSchedules`; `EngineNotice` under the header; the new-task dialog no longer says that tasks stay queued. Nothing else changed: the screens already follow `task.updated`, `approval.requested` and `approval.decided`.
- **Fixed on the way:** a pause now matches what the button says ("Stop after the current step"); a step at work does not hold the task's row lock, so pause and cancel answer at once.
- **Tests:** 571 pytest tests (99% coverage; the workflow runs in the sandbox and is counted): the plan and the walk (33), every scenario above through the API, the dispatcher, Temporal's test server and the test database (31), the dispatcher with Temporal away, with the database away and after its connection was killed, the worker process started and stopped by a signal, and the workflow with scripted answers (a write that changed nothing does not spin, a task at a step its plan does not have fails with the reason). 217 Vitest tests. 14 Playwright tests, three of them new: a task for the Accounts Agent starts by itself, stops for approval, and finishes once approved, in two windows without a reload; a paused task waits and goes on; the page says nothing while agents work. The test that approves a seeded request now waits for the agent to finish the task before it looks for it again. `just ci` passes locally.

Playwright starts a Temporal dev server (port 7243, in memory) and a worker next to the API, and begins the tests when the demo company's queued tasks have come to rest.

Not verified: the CI workflow on GitHub (nothing has been pushed; it now installs the Temporal CLI with Temporal's install script, and the API job downloads the SDK's test server), Temporal Cloud (`OPSDESK_TEMPORAL_API_KEY` turns TLS on; never tried), and a worker restart in the middle of a run by hand (the tests cover a terminated execution that is picked up again, and Temporal's own replay covers a restarted worker).

### Left open for later phases

- **No step does real work** (Phases 09, 12, 13, 16). Conditions take the first branch, loops repeat nothing.
- **The approver named on an approval step** is not used: any member who may decide can (Phase 14).
- **Webhook and event triggers** (Phases 12 and 13). The trigger step records how the task came about: by hand, by its schedule, from chat.
- **A lost execution is found only when someone acts on the task** (the wake starts a new one). A periodic check that every task under way has an execution is not built: Temporal does not lose executions in normal operation.
- **Long histories.** A request that is reminded every 4 hours adds about 10 events to its run each time. Temporal warns at about 10,000 events (some months of reminders) and ends a run at 51,200. Continue-as-new when Temporal suggests it; delays and reminder times must then be handed to the next execution.
- **Replay tests** against recorded histories, and `workflow.patched()` for changes to `TaskRun`, once there are runs in production to protect (D13).
- **One task queue, no limit per agent.** An agent runs all its tasks at once. Limits belong with the agent runtime (Phase 09), where a step costs money.
- **Cancel does not undo a step that is at work.** The run stops waiting for it and writes nothing; what the step already changed outside stays. Executors that change something outside must be safe to stop (Phase 09).
- **Retention in Temporal** is the server's default. The task's history that people see is in PostgreSQL.
