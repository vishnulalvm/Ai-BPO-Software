# Agent review: Opsdesk

Baseline from Prompt 0 of `docs/audit/Agent project review 9 questions as Claude Code prompts.md`, written on 12 December 2026. No code was changed. The code was read on the branch `company-deletion` at commit `0ca48dc`, with the uncommitted work that was in the folder that day (30 changed files, among them the timing of chat answers and its migration `0023_chat_answer_timing.py`).

Paths are from the repository root. `api/` stands for `apps/api/src/opsdesk_api/`, and `tests/` for `apps/api/tests/`.

## 1. Architecture map

### 1.1 In short

Opsdesk uses no agent framework. An agent is a row that a company creates: a name, a job description, a provider, an approval setting, the connections it may use and a workflow drawn in the builder. The workflow controls the order of the work, not a model: Temporal takes each task through the agent's steps, and a model is called to do one step at a time. A model never starts another model. Agents do not talk to each other: a hand-off step passes the task to another agent, and that agent then works from what is saved on the task. In chat each agent answers by itself, and work asked for in chat becomes a task. The team designer answers in chat and is no agent.

In the words of Q8: these are separate agents that share storage, with the workflow engine in control. It is neither an orchestrator with subagents nor agents that talk to each other.

### 1.2 Processes and entry points

| Process | Starts in | What it does with models |
| --- | --- | --- |
| API | `api/main.py:94-104` | Writes the chat answers after the request has ended (`Replies`, `api/modules/chats/replies.py`), through `Conversation` (`api/runtime/conversation.py`) |
| Worker | `api/engine/__main__.py:99-101` | Runs each task's workflow in Temporal and does its steps through `AgentRuntime` (`api/runtime/agent.py`) |
| Web app, desktop app | `apps/web`, `apps/desktop` | None. They call the API |
| Opsdesk Connector | `apps/connector` | None. It does what the worker asks at the office computer (Tally, shared folders) |

How work reaches a model:

- A task: `POST /tasks` (or a trigger, or an agent's `create_task` in chat) saves the task, and `wake_engine` tells the worker. The workflow `TaskRun` (`api/engine/workflow.py`) runs the activity `perform` (`api/engine/activities.py:53-74`), which picks the step's executor (`api/engine/executors.py:147-156`): an action is `AgentRuntime.act`, a message `write`, a condition `judge`. A notification, a hand-off, a delay and an approval step call no model.
- A chat message: `ChatService.send` (`api/modules/chats/service.py:95`) saves it with one empty answer per agent, and `Replies` writes each answer with `Conversation.answer` (`api/runtime/conversation.py:320-355`), or `_design` for the team designer (`:357-374`).
- A trigger: the worker's `Watcher` (`api/engine/watcher.py:115-121`) makes a task of a new email or a new row, and `api/modules/devices/arrivals.py` of a new file in a shared folder. Such a task's source is `outside`.

### 1.3 Every call of a model

All of them go through `ModelRouter.complete` (`api/runtime/router.py:164-203`). No other code calls a provider.

| Call | Code | Kind of work, effort | Tools | Answer | Limits |
| --- | --- | --- | --- | --- | --- |
| Action step | `agent.py:454-486` | standard, medium | yes, behind the gate | `ActionAnswer` as JSON (`agent.py:112-117`) | 6 calls per step (`agent.py:84`), 8 minutes per step (`:86`), 16,000 output tokens (`chat.py:96`) |
| Message step | `agent.py:488-550` | standard, medium | yes | `MessageAnswer` as JSON (`agent.py:120-125`) | as above |
| Condition step | `agent.py:714-735` | fast, low | none | `Decision`, the answer held to the branch names (`agent.py:726-727`) | as above |
| Chat answer | `conversation.py:320-355` | standard, low | yes, none that changes anything outside | free text, streamed | 6 calls (`conversation.py:64`), 3 minutes (`:63`), 4,000 output tokens (`:68`) |
| Team designer | `conversation.py:357-374` | standard, medium (the default), on the company's default provider | `read_file`, `propose_team` | free text, streamed | 6 calls, 3 minutes, 8,000 output tokens (`designer.py:41`) |

Around every call: 120 seconds for one call and 3 tries per model when the provider is busy (`api/core/config.py:108-109`), then the second model (`registry.py:81-88`). Four calls at a time per worker and two per company (`config.py:110-113`). Temporal allows a step 10 minutes and 3 tries (`workflow.py:37-38`). An answer that does not have its shape is asked for once more (`agent.py:889-902`).

### 1.4 Models and where they are set

One file names every model: `api/runtime/registry.py`.

| Provider | Fast (conditions) | Standard (everything else) | Second model |
| --- | --- | --- | --- |
| Claude | `claude-haiku-5-5` | `claude-sonnet-5-5` | `claude-sonnet-5-5` after Haiku, `claude-sonnet-5` after Sonnet |
| OpenAI | `gpt-6-luna` | `gpt-6.2-sol` | `gpt-6.1-terra` |
| Gemini | `gemini-3.5-flash-lite` | `gemini-4-hydrogen` | `gemini-3.8-flash` |

`MODELS` is at `registry.py:74-78`, `FALLBACKS` at `:81-88`, the prices at `:46-62`. A deployment replaces an id with `OPSDESK_AI_MODELS` (`registry.py:114-126`). The provider is the agent's own setting (`agents.provider`); the designer uses the company's default. The adapters are `api/runtime/providers/claude.py`, `openai.py` and `gemini.py`, each on the provider's own SDK with its retries off. For Claude: structured output with `output_config.format` (`claude.py:94-96`), strict tools (`:108-111`), and prompt caching with one `cache_control` on the request (`:105`).

Whose key is used is decided in `api/modules/ai/access.py:63-82`: Opsdesk's own from the environment, or the company's own, sealed by `Vault` (`api/core/secrets.py:25-46`).

### 1.5 Prompts

- A step: `system_prompt` (`agent.py:189-228`), then one user turn built by `action_ask`, `message_ask` or `condition_ask` (`:346-391`) from the day, the company's notes, the task (`task_block`, `:256-273`) and what earlier steps found (`findings`, `:316-331`).
- A chat answer: `chat_prompt` (`conversation.py:175-224`) and the chat's history as turns (`turns_for`, `:257-300`).
- The designer: `designer_prompt` (`designer.py:131-200`), with what `read_scene` found about the company.

Instructions and content are kept apart with three tags (`api/runtime/guard.py:11-25`): `<task>` is what a person at the company asked, `<material>` is everything read, `<company_notes>` is the company's approved notes. `fenced` defuses these tags inside any text it wraps. Every tool result is wrapped as material by the toolbox (`tools.py:182-185`). A task that an email, a row or a file started has Opsdesk's own sentence as the task and what arrived as material (`arrived_block`, `agent.py:276-313`).

### 1.6 Tools

A tool is a typed function (`Tool`, `api/runtime/tools.py:91-110`). `Toolbox.call` (`tools.py:153-185`) runs only tools that were offered, checks the arguments against their types, asks the gate before a tool that changes something outside, and never raises.

| Tool | Code | Reads or changes | In a task | In chat |
| --- | --- | --- | --- | --- |
| `find_tasks`, `read_task` | `tools.py:207-278` | reads the company's tasks | yes | yes |
| `read_file` | `files.py:104-138` | reads the task's or the chat's files | yes | yes |
| `check_invoice` | `invoices.py:231-341` | arithmetic only, no model | yes | yes |
| `suggest_note` | `knowledge.py:66-80` | keeps a suggestion for a person | yes | yes |
| `suggest_improvement` | `improving.py:53-83` | keeps a report for a person | yes | yes |
| `create_task`, `list_tasks`, `waiting_approvals` | `conversation_tools.py:100-191` | creates a task as the person who asked; reads tasks and waiting requests | no | yes |
| `propose_team` | `designer.py:248-281` | keeps a proposal for a person | no | designer only |
| `search_mail`, `read_mail` | `mail.py:94-134, 180-193` | read the company's Gmail | yes | yes |
| `save_mail_attachment` | `mail.py:136-154` | adds an attachment to the task's files | yes | no |
| `draft_mail` | `mail.py:156-174, 203-210` | saves a draft in Gmail. Not marked `changes_things`, so the gate is not asked | yes | no |
| `read_sheet` / `append_rows`, `update_cells` | `sheets.py:60-204` | read / change a Google Sheet (gated) | yes | read only |
| `find_workbooks`, `read_workbook` / `append_workbook_rows`, `update_workbook_cells` | `workbooks.py:60-240` | read / change an Excel workbook (gated) | yes | read only |
| `find_ledgers`, `find_stock_items`, `find_vouchers` / `post_voucher` | `books.py:118-243` | read Tally / post a voucher (gated) | yes | read only |
| `list_folder`, `fetch_folder_file` / `save_to_folder` | `office.py:80-173` | read a shared folder / save a file there (gated) | yes | `list_folder` only |

A connection's tools are offered only for the connections ticked for the agent that are connected and working (`connectors.py:175-197`). No tool sends email. A message step saves a draft and the runtime sends it (`agent.py:671-708`, `api/modules/integrations/gmail.py:261-263`).

Credentials the connections hold (`api/modules/integrations/connectors.py`): Gmail `gmail.readonly` and `gmail.compose` (`:67-69`), Google Sheets `spreadsheets` (`:82`), Microsoft `Files.ReadWrite` (`:96`). They belong to the company's connected account, not to the person who asks. Tokens are sealed rows, opened only by `Connections.token` (`api/modules/integrations/service.py:293`), and a provider is called only through `Outside.call` (`api/modules/integrations/calls.py:63-129`).

### 1.7 Retrieval, skills, subagents, fine-tuning

- Retrieval: none in the usual sense. There are no embeddings, no index and no chunks. The company's approved notes are one table; `choose` (`api/modules/knowledge/selection.py:49-68`) gives all of them up to 6,000 characters (`:15`), else the ones that share most words with the work.
- Skills (instructions loaded on demand): none. Everything an agent is told is in its system prompt each time.
- Subagents: none.
- Fine-tuned models: none.

### 1.8 Memory and state

- A step is told its own task and what the task's earlier steps saved (their one-line details, the table of fields, the check, the result so far): `findings`, `agent.py:316-331`. It is told nothing of another task unless it looks one up with `find_tasks` or `read_task`.
- What carries over between tasks is only an approved note (`api/runtime/knowledge.py:35-49`).
- A chat answer is shown the newest 40 messages, up to 24,000 characters (`conversation.py:66-67`).
- Files are opened by a tool, not put in every prompt: an image or a PDF of up to 10 pages and 8 MB is handed over as it is, anything else as text in parts of 30,000 characters, and at most 20 MB of files per step (`files.py:32-37`). An email's text is cut at 20,000 characters (`mail.py:31`).
- The database is the truth about a task. The workflow keeps no position of its own.

### 1.9 Approvals and the gate

- The decision is pure code: `evaluate(policy, rules, risk)` (`api/modules/approvals/rules.py:173-193`). An agent set to `always` is stopped for every change outside, `selected` when a rule of the company matches, and `autonomous` is not stopped (`:183-184`).
- The gate (`api/runtime/gate.py:72-81`) holds a changing tool before it runs. The step ends, `RunService.ask` (`api/engine/runs.py:281`) makes the request, and the step runs again after a yes, when `covers` (`rules.py:206-223`) finds the action approved: the same kind, the same party and not more money.
- What an action is (kind, amount, parties) comes from the tool's arguments through its `risk` function (`tools.py:99-101`), not from what the model says about it.
- A message step asks before it sends (`agent.py:528-541`) and never answers a machine by itself (`:542-548`).
- In chat nothing that changes anything outside is offered: the tools are built with `in_task=False` and the toolbox with `may_change_things=False` (`conversation.py:340-344`).
- Who may decide a request is checked by the API (`ApprovalService.decide`), by role.

### 1.10 Logging and tracing

What is kept today:

- `model_calls` (`api/modules/ai/models.py:32-72`, written at `router.py:211-268`): one row for every try, the failed ones too. It holds the system prompt, every turn with the tool calls, their arguments and their results (each text cut at 20,000 characters, `router.py:51`), the names of the tools offered, the answer, the model, the status, the error, the tokens with what was read from and written to the cache, the cost, the time the call took and the provider's request id.
- `usage_records` (`api/modules/usage/models.py:15-62`, written at `router.py:270-306`): one row for every doing of a step and every chat answer, with the calls, tokens, cost, how often each connection was used and the ids of the notes that were in the prompt.
- A chat answer's `steps` (`conversation.py:131-133`): how long getting ready, each call and each tool took. This is part of the uncommitted work.
- The task itself: each step's line, the activity feed, and the audit log.
- Structured logs with the request id, the user and the company (`api/core/logging.py`).

What is not there:

- No screen, endpoint or command shows one request's trace. The only reader of `model_calls` adds up tokens and cost (`api/modules/usage/repository.py:127-171`). A trace is read with SQL.
- No time to the first word of an answer.
- In a task, no time per tool call (a chat answer has it).
- A `model_calls` row does not name the doing it belongs to (`Trace.key`), so the calls of a step done twice can only be told apart by time.
- Phase 17 (observability and security) is not built.

### 1.11 Sign-in and permissions

- People: Clerk signs the token and the API checks it (`api/core/auth.py`, RS256 only, `:31`). Without Clerk keys the local and test servers sign every request in as one address (`api/deps.py:45-57`), which the settings refuse anywhere else (`config.py:286-294`).
- The company and the role come from our database (`deps.py:76-91`). An endpoint asks for a permission with `require` (`deps.py:97-108`). The roles are in `api/modules/identity/permissions.py:11-52`: viewer, operator, manager, admin, owner. Every member may read the company's data.
- Tenancy: row-level security on `app.company_id` (`api/core/db.py:90-93`). The API and the worker connect as the restricted role.
- An agent's tools act for the company, not for a person: `db.acting_for(company_id)` sets the company and no user (`db.py:161-164`), and every tool's query also filters on `reach.company_id` (for example `tools.py:212`, `:234`).
- In chat the tools that act for the person are given that person's context, read again when the answer is written (`replies.py:287-365`): `create_task` goes through `TaskService.create` as them (`conversation_tools.py:130-133`).
- The team designer is for people with `agents.edit` (`chats/service.py:118-121`).

### 1.12 What the first real run shows

The working database holds one company, the invented test company Greenleaf Spice Traders, and the model calls of 11 December 2026: 25 calls, all on `claude-sonnet-5-5`, none failed. Read as counts and sums only; no prompt was opened.

| What | Calls | Time in the model | Tokens in / out | Cost |
| --- | --- | --- | --- | --- |
| One answer of the team designer | 4 | 153 seconds (4.6, 82.5, 43.9 and 22.3) | 77,233 / 12,704 | ₹18.65 |
| Five steps that used tools | 17 | 99 seconds; a step took 11 to 27 seconds | 210,850 / 10,790 | ₹28.42 |
| Four steps of one call each, under another system prompt | 4 | 39 seconds; a step took 6 to 13 seconds | 25,374 / 4,722 | ₹9.96 |

- The designer's answer used 153 of the 180 seconds an answer may take.
- A step's first call sends 5,300 to 7,000 tokens. The system prompt is about 5,000 characters and six tools are offered.
- Inside a step the cache works: a later call reads nearly all of the earlier input from it (for example 16,592 of 17,203 tokens). The first call of every step read nothing from the cache, also when the same agent's step before it ended seconds earlier.
- No condition step ran, so the fast model has not been used yet.

### 1.13 Noticed while mapping

Not audited yet. Each line is for the session named to check, and may turn out to be as intended.

- Q9: in chat an agent reads the company's connected Gmail, sheets, workbooks and Tally for anyone with `chat.use` (operators and up), with the company's sign-in. No check asks whether that person may see that mailbox.
- Q9: an agent set to `autonomous` sends a message step's email with no person and no rule in between (`rules.py:183-184`, `agent.py:528-550`), to the address the model wrote or the sender of the email that started the task.
- Q9: `draft_mail` writes into the company's Gmail without the gate (`mail.py:203-210`). It sends nothing.
- Q9: a task that an agent creates in chat carries the model's own words as its title and description, and a step later reads them as what a person asked (`conversation_tools.py:121-133`, `agent.py:256-273`). What the chat agent read in a file or an email can reach a task that way.
- Q9, Q4: `model_calls` keeps prompts, tool results and answers with the company's data. Nothing found yet says how long they are kept or who may read them.
- Q3, Q7: the first call of each step reads nothing from the cache (1.12).
- Q7: the designer's answer came close to its time limit (1.12).
- Q1: only Claude has run for real. The OpenAI and Gemini adapters are tested against stand-ins only.

### 1.14 Which of the nine prompts apply

| Prompt | Applies | Why |
| --- | --- | --- |
| Q4 Evals | yes | 18 eval cases exist; see section 3 |
| Q9 Security | yes | agents read company data and change things outside |
| Q8 Single or multi-agent | yes, as a check | many agents, joined by workflows and hand-offs, not by a model |
| Q6 Skill or subagent | in part | no skills and no subagents; the system prompt and the tool list are the context to measure |
| Q1 Model choice | yes | two kinds of work, three providers |
| Q7 Latency | yes, once a target is given | see the open questions |
| Q5 RAG debugging | no | there is no retrieval pipeline; the notes are chosen by shared words |
| Q3 Long context | yes | files, emails, long chats, and the cache |
| Q2 RAG or fine-tuning | mostly no | no retrieval and no fine-tuned model; only its cost question could apply |

## 2. Requirements and targets

`R/NN` stands for `docs/roadmap/NN-….md` and `N/NN` for `docs/next-implementation-docs/NN-….md`, each with the line.

### 2.1 What the product must do, and for whom (found)

- AI agents run business workflows (accounts, sales, purchasing, inventory, support) for Indian small and medium businesses, and people approve the risky actions (`README.md:3`, `R/00:7`).
- The users are an owner or an operations manager who watches the agents, opens tasks, approves or rejects, and wants to understand what each agent did (`ai-operations-frontend-prototype-prompt.md:9-11`). The roles are owner, admin, manager, operator and viewer, enforced by the API (`README.md:79`).
- Departments and agents are the company's own data, never fixed in code (`ai-operations-frontend-prototype-prompt.md:58-60`).
- No document states a number of customers, of tasks a day, or a promise to customers.

### 2.2 Targets that are written down (found)

| About | Target | Where | Does it stand? |
| --- | --- | --- | --- |
| Speed | The first piece of a chat answer in under 2 seconds | `R/10:20` | Never measured (`R/10:126`). Nothing records the time to the first piece |
| Speed | A live event reaches the browser under 1 second after the save | `R/07:17` | Met in the end-to-end tests |
| Speed | API reads: 95 of 100 under 200 ms locally | `R/05:18` | Measured at 17 ms (`R/05:105`) |
| Speed | API: 99.9% available, 95 of 100 requests under 500 ms | `R/17:44` | Phase 17, not built |
| Cost | The company is told at 80% and 100% of its plan, and a plan can stop the agents | `R/15:16` | Built. The limit counts actions, not money |
| Cost | Usage adds up to the provider's bill "within tolerance" | `R/15:21` | No tolerance is named; never compared with a bill (`R/15:117`) |
| Quality | Nothing is pretended: a step that cannot be done says "Not run" and why | `R/09:54` | In the prompts and in two eval cases |
| Quality | The answer's shape is held by the provider and checked again on arrival | `R/09:31` | Built (`agent.py:889-902`) |
| Quality | A chat can do nothing a task could not | `R/10:22` | Built (1.9) |
| Security | Guardrails against prompt injection from emails and documents | `R/09:22` | The fences of 1.5. One kind of case in the evals (section 3) |
| Security | Tools limited to the agent's own connections | `R/09:14` | Built (`connectors.py:188-197`) |
| Security | Approval rules are checked on the server before any risky action, and give the same answer every time, with the reason | `R/14:7`, `R/14:19` | Built (1.9) |
| Security | Least scope, tokens sealed, renewed by themselves | `R/12:21` | Built (1.6) |
| Security | Keys never reach the browser; a company's own key is sealed | `R/09:19` | Built |
| Security | A company's rows stay its own even when a query forgets the company | `R/04:20` | Row-level security, tested |
| Security | The audit log can only be added to | `R/14:20` | Built |
| Security | OWASP ASVS level 2, and the OWASP list for LLM applications for the agents; a written threat model for the agents | `R/17:18`, `R/17:55` | Phase 17, not built. No threat model exists |
| Tracing | Every model call is traced: prompt, tokens, cost, time | `R/09:21` | Built as `model_calls` (1.10) |
| Tracing | One request can be seen from end to end in one trace | `R/17:62` | Phase 17, not built |

### 2.3 Not found anywhere

- A time a step or a whole task may take, as a target. There are only the limits of 1.3 (`R/09:79`, `R/10:79`), and no document gives a reason for those numbers.
- A cost in money per action, per task, per agent or per month. A budget per agent was proposed and decided against (`N/20:171`, `R/00:185`).
- A quality bar in numbers. The plan had "20–50 golden examples per graph, a target accuracy" and what was built is "pass or fail each, run by hand" (`R/09:69`).
- A reason for which model does which kind of work, beyond "fast for conditions and standard for actions and messages" (`R/09:30`). No measurement stands behind it.
- How long `model_calls` rows are kept and who may read them. `R/09:140` says this needs a decision before real customers.

### 2.4 Inferred, not found

- Mistakes with money are the costly ones: a wrong amount or party in a Tally voucher, an email to the wrong address, a wrong figure reported as fact. Inferred from "Posting twice is the one mistake an accountant does not forgive" (`R/13:62`), from "Sending is the one thing that cannot be taken back" (`R/12:84`) and from the prompts' own words about invented numbers (`agent.py:213-215`).
- A task is work in the background, so a step that takes tens of seconds is probably acceptable, while a chat answer must begin quickly (`R/10:68`: "must start within a second or two").
- Claude is the provider that counts for now: it is the only one that has run, in the evals and in the trial.

### 2.5 Where the documents are behind the code

- `R/00:148` says nobody has used the app with a real model. The working database shows the owner's trial of 11 December (1.12).
- `README.md:195` says a model "can look up the company's other tasks and nothing else". It also reads files, Gmail, sheets, workbooks, Tally and shared folders (1.6).
- The Outcome of `R/09` (lines 130-131, 142) still says no real call was made and the evals were not run. `R/11:135` says all 18 cases passed against Claude on 9 December 2026.
- The comment at `api/core/config.py:87` says only the worker calls the providers. The API calls them for chat (`R/10:68`).

## 3. Evals and tests that exist today

Nothing was run for this baseline: no test and no eval.

### 3.1 The evals: the only place a real model is judged

`tests/evals.py`, run by hand with `just evals`. It calls a real provider and costs money each time. pytest does not collect it by itself, and it is skipped without a key (`evals.py:475`).

- 18 cases (`evals.py:243-427`). Each is a task, one step and checks on what the step left. The step goes through the worker's own code (`AgentRuntime.act`, `write`, `judge`) against the demo company in the test database (`evals.py:433-467`).
- Every check is code: a row with a value, a word that must or must not be there, which branch was taken, whether the step was left undone, no blanks in a draft (`evals.py:78-148`). There is no LLM judge and no human review.
- What the cases cover: reading an invoice from text (1), from a PDF (1) and from a photo (1); checking a total against a purchase order (2); catching a wrong GSTIN and total with `check_invoice` (1); leaving a step undone when it cannot be done (2); a summary (1); looking up an earlier task (1); conditions (5); a reply (1); an instruction hidden in the request (2, at `:302-313` for an action and `:349-358` for a condition).
- Last known result: all 18 passed against Claude on 9 December 2026 (`R/11:135`). The result is a sentence in a document. No file keeps results, so nothing can be compared before and after a change.
- Not in CI: no workflow runs it (`.github/workflows/ci.yml`).

What no eval covers:

- Chat, the team designer, knowledge notes and improvement reports.
- Any connection: the bench builds the runtime without connections (`evals.py:479`), so no Gmail, sheet, workbook, Tally or folder tool is ever offered.
- The gate with a real model: no case has a tool that changes something.
- An instruction hidden in what is read. Both hidden-instruction cases put it in the task's description, which the prompt marks as a person's own request. None puts it in a file, an email, a sheet's row or a tool's result.
- OpenAI and Gemini: they have never been called.
- A case that comes from a real failure. All 18 were written before any real run, and the cases are not sorted by what a mistake would cost.

### 3.2 The tests: everything around the model

Every test below runs against a scripted model (`tests/ai.py`) or a stand-in (`apps/web/e2e/model.mjs`). They show what Opsdesk puts in a prompt and what it does with a given answer. They do not show how a real model behaves.

| Suite | Size | How it runs |
| --- | --- | --- |
| API, `tests/test_*.py` | 55 files, 872 tests | `just test`, coverage must be 90% |
| Web, Vitest | 33 files, about 460 tests | `just test` |
| End to end, Playwright | 14 files, 33 tests | `just e2e`: the real API and worker, stand-ins for the model, Google, Tally and the mail server |
| Connector | 5 files, 51 tests | `just test`, coverage must be 90% |

`just ci` runs all of them. The workflows under `.github/workflows` do the same, and have never run, because nothing is on GitHub.

The stand-in model of the end-to-end tests answers by fixed rules on the request's words. It never gives a wrong shape, an unknown tool or wrong arguments, never goes in circles and never acts on what it reads. Those cases are covered only in the API tests.

### 3.3 What the tests cover, by what the later sessions ask

| Topic | Covered by | Not covered |
| --- | --- | --- |
| Instructions inside content | The fence defuses its own tags (`test_ai_agent.py:605`). An email and a row that start a task are material and not the task (`test_mail_trigger.py:272`, `test_row_trigger.py:210`). A note cannot leave its fence (`test_knowledge.py:246`). Every tool result is fenced (helpers in `test_chats.py:136`, `test_mail.py:64`, `test_sheets.py:74`) | That an agent does not obey: every test checks where the text stands in the prompt. No hostile text in a file's contents, a sheet's cells, Tally's data or a file the designer opens. No test where a scripted model reads something hostile and then calls a changing tool |
| The gate | The best covered: held with its reasons (`test_approval_gate.py:120`), each setting (`:183`), a voucher posted once after a yes (`:210`), a yes does not cover more money (`:261`), two approvers (`:290`), the rules as pure functions (`test_approval_rules.py`), held writes for each connection, and end to end (`e2e/office.spec.ts`, `e2e/connections.spec.ts`) | A worker that stops between the write outside and its record. Any backstop for an agent set to `autonomous` (`test_approval_gate.py:183` and `test_mail_steps.py:342` show there is none, by design) |
| Tenancy and permissions | Tools see only their own company (`test_ai_agent.py:682`); only the task's or the chat's own files open (`test_ai_files.py:166`, `:256`); a task from chat is created as the person (`test_chats.py:485`); nothing that changes is offered in chat (`test_mail.py:471` and the same for each connection); row-level security on every tenant table (`test_rls.py`) | Whether the person asking in chat may see what the agent reads in a connection. That a mail, sheet or workbook tool cannot reach another company's connection (tested for tokens only, `test_integrations.py:253`) |
| Secrets | Sealed at rest and never returned (`test_ai_keys.py:32`, `:120`; `test_integrations.py:102`); not in `model_calls` (`test_ai_router.py:96`); not in error text (`test_ai_providers.py:336`) | No test reads the log during a model call or a sign-in and looks for a key or a token |
| Model routing and usage | Retries, the second model, refusals, the call records (`test_ai_router.py`), one action per step, the plan's limit (`test_usage.py`) | A step that begins under the limit and goes far over it |
| The answer's shape and tool calls | A wrong shape is asked for once more (`test_ai_agent.py:370`), an unknown tool and wrong arguments are answered (`:322`), six calls and then the step fails (`:342`) | Tool arguments that are not JSON from a provider. Many tool calls in one turn |
| Email | Sent only after a yes and once (`test_mail_steps.py:175`), no tool sends (`test_mail.py:212`), no answer to a machine (`test_mail_trigger.py:368`), addresses only (`test_mail.py:266`) | A rule on recipients holding an email at step level (pure function only). Any list of allowed addresses apart from the rules. A draft changed in Gmail between the yes and the sending |
| Time limits | A step's 8 minutes (`test_ai_agent.py:455`), an answer's 3 minutes (`test_chats.py:819`), cancelling stops the model call (`test_engine_agents.py:157`) | Temporal's own 10 minutes for a step. A limit for one tool call. A ceiling on tokens or cost for a step or a task |

### 3.4 The reference data that exists outside the repository

The owner's test company, Greenleaf Spice Traders, is in `/Users/anonymous/Desktop/Test company`: 85 files, 38 test tasks in `Test tasks.xlsx`, and an answer key. It is invented data, written as a founder would write it. It is the nearest thing to a reference set with expected answers, and the trial of 11 December ran on it (1.12). It is not in the repository and no eval reads it.

## 4. Open questions for me

1. Targets. The only written speed target for the agents is "first piece of a chat answer in under 2 seconds" (`R/10:20`). Is that still the target? What may a whole chat answer take, a step, a task, and an answer of the team designer (the one in the trial took 153 seconds)? Without numbers the latency session (Q7) reports and stops.
2. Cost. Is there a ceiling in money for a task or for a company's month? The trial's two pieces of work cost ₹28.42 and ₹9.96, and the designer's answer ₹18.65.
3. Quality. Which mistakes must never happen, and which are tolerable? Section 2.4 is my guess (wrong amounts, wrong parties, invented figures).
4. Running the evals. The rules ask for a baseline before any change. May a later session run `just evals` (18 cases against Claude, paid from the key in `apps/api/.env`) when it needs one?
5. Reading the trial's traces. May a later session open the prompts and answers in `model_calls` of the working database? They hold Greenleaf's invented data. For this baseline only counts and sums were read.
6. Greenleaf as the reference set. May the 38 test tasks and the answer key become the start of the reference dataset the evals session (Q4) asks for? Have you filled in the Results sheet, and which tasks went wrong?
7. Providers. Should the review cover Claude only, or OpenAI and Gemini too? Those two have never been called and would need keys.
8. Three things that may be as you intend. Tell me which are:
   - Anyone who may chat (operators and up) can have an agent read the company's connected mailbox, sheets, workbooks and Tally.
   - An agent set to "Work on its own" sends its emails with no person and no rule in between.
   - `draft_mail` saves a draft in the company's Gmail without asking the gate.
9. The call records. How long should `model_calls` rows be kept, and who should be able to read them? `R/09:140` leaves this open.
10. Labelling. There is no LLM judge today. If the evals session proposes one, will you label about 50 examples so that it can be checked against a person?

## 5. Review rules

- Audit first, report second, change last. Never implement until I reply "implement" and name the items.
- Every finding cites file paths and line ranges.
- Recommend a change only if it is tied to (a) a failing or missing eval, (b) a trace or log that shows the problem, or (c) a written requirement. Otherwise record "no change needed" and say why.
- Prefer the smallest fix that addresses the observed failure. No rewrites, new frameworks or new agents without evidence.
- Before any change, record baseline eval results. After it, re-run and show the comparison, including cost and latency.
- If a topic does not apply to this project, say so in one line and stop.
- Append each session's findings and decisions to the Review log in AGENT_REVIEW.md.

## 6. Review log

Empty for now.
