# Phase 29: Software projects

> Status: **Proposed** · Depends on: 08 (workflow engine), 09 (agent runtime), 11 (files), 13 (local connector), 14 (approvals), 15 (usage), 27 (hierarchy), 28 (files that agents create) · Asked for by the owner on 26 December 2026 · Not started: section 2 waits for the owner

## 1. Goal

A company gives Opsdesk a task such as "build the login screen of our mobile app", and agents carry it from design to a reviewed Git branch. They do it with Claude Code, which runs on the company's own computer, in a project a person shared there.

The flow the owner described:

| Agent | What it does | What it leaves on the task |
| --- | --- | --- |
| 1. Design | Draws the screens in Figma | The Figma link, and each screen as an image |
| 2. Front end | Writes the app's screens from the design | Commits on the task's branch |
| 3. Back end | Writes the server side | Commits on the same branch |
| 4. Testing | Tests both, on a phone where it can | A list of problems, and screenshots |
| 5. Review | Reads the code and compares the app with the design | A list of differences, and its verdict |

When testing or review finds a problem, the work goes back to the agent that must fix it. People approve the design and the finished branch. A person merges.

### Why this does not work today

| What stops it | Where |
| --- | --- |
| Agents reach Gmail, Sheets, Excel, Tally and shared folders, and nothing else | `CONNECTORS` in `runtime/connectors.py` |
| The connector runs no programs. In a folder it only adds new text files | `execute` in `runner.py`, `WRITABLE` in `folders.py` |
| A step has 8 minutes and 6 calls of the model. The office computer has 40 seconds to answer | `STEP_BUDGET`, `MAX_ROUNDS` in `runtime/agent.py`; `device_answer_seconds` |
| Work cannot go back: a hand-off to an agent that already had the task is skipped. A lead can send a part back once | `hand_over` in `engine/executors.py`; `runtime/leading.py` |
| A task carries documents and images. It has no project and no branch | `FORMATS` in `modules/files/kinds.py` |
| A step that could not be done says "Not run", and the task goes on. Five agents would pass it along with nothing made | `runtime/agent.py` |

## 2. What the owner decides first

| Question | Proposal |
| --- | --- |
| Who is it for? | The owner's own company first. It appears only for a company whose computer shares a project. Whether customers get it is decided after the trial |
| Which project for the trial? | A small app made for it. Not Opsdesk's own code, and not a customer's |
| Whose Claude account? | The one signed in on that computer. Opsdesk never asks for it, stores it or sees it (section 9) |
| How much may one job use? | 60 minutes and 5 US dollars to begin with, set at the computer for each project |
| How often may work go back? | 3 times for each agent that checks. Then a person is asked |
| What needs a yes during the trial? | Every agent's first job that changes something (its approval setting is "always"). That yes also covers the fixes the same step makes later |
| When does it start? | After Phases 27 and 28 are done. They are still open |
| Is there a Figma plan? | Needed for part 3 only: a paid plan with a Full seat |

## 3. The rules

- **The computer decides what may be touched.** A project is shared there, by name, with its limits. Opsdesk sends the project's name, the kind of job and the instructions. It never sends a path, a command or an option.
- **Every task has a branch and a folder of its own.** The connector makes a Git worktree outside the person's working copy, on the branch `opsdesk/<task's reference>`. What a person has open and not committed is never touched.
- **Opsdesk never merges, pushes or deploys.** The work ends as a branch on that computer.
- **Only a person's task starts a job.** A task that an email, a row, a file or a schedule started cannot, and neither can a part of such a task.
- **What the connector saw counts more than what the report says.** The files changed, the commits and the result of the project's check come from the connector, not from the model.
- **Everything that comes back is material**, fenced like an email: the report, the check's output, words in a design. It gives no orders and no approval.
- **One job at a time on a computer.** A second one waits. Tally and the shared folders go on working meanwhile.
- **No agent approves anything**, as before.

## 4. A job

A job is one run of Claude Code. There are three kinds:

| Kind | What it may do | Needs a yes |
| --- | --- | --- |
| `look` | Read the project and the task's images. Changes nothing | No |
| `change` | Change files in the task's folder, and run commands inside the sandbox | By the agent's setting and the rules |
| `design` | Read and write in Figma. No commands, no change to the code | By the agent's setting and the rules |

A step may take minutes, and a job may take an hour, so a step does not wait for one. It ends, and runs again when the job is over. The hierarchy works this way already (`delegate`, `View.reports`):

1. The agent's step calls `start_job` with the project, the kind and the instructions. The gate decides whether a person is asked first.
2. The tool only notes it. The step ends with an `Outcome` that carries the job.
3. `RunService.start_job` creates the job's row and asks the computer to begin, in one transaction. The step stays the current one, and `View.job` is `waiting`.
4. The connector says at once that it took the job, and works on it beside its other work. It reports a line of progress now and then ("Editing login_screen.dart"), and hears in the answer whether to stop.
5. When the job is over the connector commits, runs the project's check, and sends the screenshots and the report. That wakes the task.
6. The same step runs again with the report in front of the agent. It writes the result, or starts one more job. A step has 2 jobs at most.

What can go wrong:

| What happens | What Opsdesk does |
| --- | --- |
| A person cancels the task or hands it to someone else | The job is stopped, with every program it started. The branch stays |
| A person pauses the task | The job goes on to its end, and the task waits there |
| The job runs out of time or money | It is stopped. What it made is committed, and the report says that it is unfinished |
| The computer goes offline | The task says so and waits. After 24 hours the step fails |
| The connector is restarted during a job | The job counts as interrupted and the step fails. Retry goes on in the same folder and the same Claude Code session |
| Claude Code is missing or not signed in | The project is shown with that problem, and no job starts |

## 5. Handing over, and sending back

**Handing over.** The first job settles the task's project and branch, and every later job of the task works there. The Figma link is a row in the task's table of fields, and screens and screenshots are files on the task. An agent that gets the task is already told its fields and files, so nothing new is needed for that.

**Sending back.** The hand-off step in the builder gets a choice: "Pass it on", as today, or "Send it back for fixes".

- It goes to an agent that had the task before, with what the check found as the note. The agent goes on in its earlier session, so it knows what it wrote.
- When that agent is done, the task returns to the agent that sent it back, not to the next one in the chain. A small fix does not run every agent again.
- The project's check runs after every job, so a fix that breaks something else is seen.
- After 3 rounds a person is asked. Yes gives one more round, no ends the task.
- A hand-off that passes on still skips an agent that had the task. That is what keeps a task from going round for ever.

The testing agent's workflow is then: start, test, a decision "Did it pass?", then "Yes" passes it on to review and "No" sends it back.

## 6. Keeping the computer safe

Running Claude Code means running commands on someone's computer, on text that Opsdesk sends. This is the largest risk of the phase.

- **The connector builds the command line itself.** It uses `dontAsk`, which refuses whatever was not allowed beforehand, and never `bypassPermissions`. Instructions go in by standard input.
- **Commands run in Claude Code's sandbox**: writing only in the task's folder, network only to the sites the project lists. `sandbox.failIfUnavailable` is on and `sandbox.allowUnsandboxedCommands` is off, so without a sandbox there is no job. It exists on macOS, Linux and WSL2, not on Windows itself.
- **A rule such as "no `git push`" is a help, not a wall.** Claude Code's documentation says so. The wall is the sandbox, with no Git credentials inside it.
- **The connector's own folder cannot be read by a job.** It holds the token that proves this computer to Opsdesk.
- **The connector makes the commits**, with the project's Git hooks switched off: a job could have changed them.
- **The check runs code that a model wrote**, outside Claude Code's sandbox. For the trial that is accepted, in a project made for it. For a customer it is not: that needs a user account of its own on the computer, or a virtual machine.
- **Every job is in the audit log**: who started the task, the project, the kind, the instructions, the branch and the commits.

## 7. How it is built

**Database** (a migration with the next free number)

- `code_jobs`, with row-level security and `ON DELETE CASCADE` from `companies`: task, step, agent, number, project, kind, instructions, state (`waiting`, `running`, `done`, `failed`, `stopped`, `interrupted`), session, branch, commits, report, result of the check, last line of progress, estimated cost, and when it was last heard of. One row per task, step and number, so a step that runs twice starts one job.
- `tasks.project`, `tasks.branch`; `task_handoffs.back`.
- The new values in the CHECK constraints: the integration kind `projects` and the action kind `code`.

**API**

- `modules/projects`: the jobs, and what a person sees of them. Reading needs what reading the task needs. There is no endpoint that starts a job.
- For the connector: `POST /connector/jobs/{id}` (progress; the answer says whether to stop), `…/files` (a screenshot, checked like every upload) and `…/result`.

**Runtime**

- `runtime/projects.py`: the tools `list_projects` and `start_job`, for action steps only, never in a chat. `start_job` has `changes_things=True`. Its `Risk` has the kind `code` (`other` for a design) and the project as the other side, so an approval rule can name a project, and one yes at a step covers that step's later rounds.
- The report goes in `fenced(MATERIAL, …)`, with the connector's facts first.

**Engine**

- `Outcome.job`, `View.job` and `RunService.start_job`, built like `delegate`. The dispatcher gives up jobs that were not heard of for 24 hours.
- `hand_over` learns to send back. `_next_agent` returns such a task to its sender before it looks at the chain.

**Connector** (still the standard library only)

- `opsdesk-connector project add NAME PATH --check "flutter test" --minutes 60 --budget 5 --site pub.dev`, with `list` and `remove`. Each project's health says what is missing: not a Git project, no Claude Code, not signed in, no sandbox.
- `projects.py` makes the worktree, starts Claude Code, reads its stream, stops it, commits and runs the check. A job runs in a thread of its own, and its state is kept in `state.db`.
- macOS first, because that is where the trial runs.

**Web**

- Settings → Integrations: "Code projects", set up at the office computer like the shared folders.
- An open task shows its project, branch and jobs: what runs now and for how long, a Stop button, then the files changed, the check's result and the report. Screenshots open in the viewer.
- The builder: "Send it back for fixes" in the hand-off step.
- Settings → Approvals: rules can name work in a code project.

**Names.** The connection is called "Code projects". Opsdesk may say in a sentence that it runs Claude Code. It may not use that name or logo for a feature of its own.

## 8. The order of work

Each part ends with something the owner can try, and the owner decides whether the next one starts.

**Part 0: find out, by hand, before anything is built.** In a small Flutter project, in a terminal:

1. Do `flutter test` and an Android build work inside the sandbox, and which sites and folders do they need? Claude Code's documentation does not cover Gradle, Xcode or simulators.
2. Does the sandbox work the same with `claude -p`? The documentation does not say.
3. Can a job reach a phone through `adb` from inside the sandbox?
4. Does a sign-in to Figma, made once with `claude mcp login`, still hold in a later `claude -p`?
5. How much of the person's own setup comes along (their `CLAUDE.md`, hooks, plugins), and how is it left out while keeping their sign-in?
6. How long does one real screen take, and what does it cost?
7. Does the computer stay usable? It has 8 GB, and Opsdesk itself runs on it.

If 1 or 2 fails, the design of section 6 changes before part 1 begins.

**Part 1: one agent, one project, one job.** The table, the job in the engine, the connector's `project` command, the kinds `look` and `change`, the approval, the audit entry, Stop, and the job on the open task. It ends with a branch that the owner reads and merges.

**Part 2: several agents on one branch.** Handing over, sending back with its limit, and the choice in the builder. It ends with a front-end, a back-end and a testing agent that bring one feature to a passing check.

**Part 3: design and the comparison.** The kind `design`, the screens as images on the task, tests on a real phone with screenshots, and the review against the design. It ends with the owner's whole flow.

## 9. Accounts and costs

- **Claude.** Anthropic's terms say that each user of Claude Code signs in with their own account or key, through Anthropic's own sign-in, and that a product may not pay for, resell or pass on that use. They also say that the limits of the subscriptions assume ordinary, individual use. For regular work by agents, an API key at that computer is the safer choice. Read the terms again before a customer gets this.
- **Figma.** Its REST API cannot create designs. Its MCP server can, and Claude Code is among the clients it supports. Writing outside a person's own drafts needs a Full seat. It is free while in beta, and Figma says it will be charged by use later.
- **What Opsdesk counts.** The agent's own steps count as actions, as always, and a step that reads a job's report counts again. The job's cost is shown on the task as Claude Code's own estimate, apart from Opsdesk's usage, because the company pays it elsewhere.

## 10. Left out

- Merging, pushing, pull requests, releases and app stores.
- Two jobs at once, and front end and back end at the same time: they would change one branch together.
- More than one computer for a company. A company with Tally on a Windows computer cannot share projects from a Mac as well.
- Windows, except through WSL2.
- Other coding programs. The connector's part is kept apart, so that one could be added.
- Jobs from a chat. A chat creates a task, as before.
- Opsdesk changing its own code. That is path B of [Phase 23](23-agent-feedback-and-controlled-product-evolution.md), and it stays undecided.
- A promise that the app looks exactly like the design. The review lists the differences it sees, and a person decides.

## 11. What must be shown to work

Part 1:

- [ ] A task ends with a branch that holds the change and passes the project's check
- [ ] The person's working copy is as it was, with changes in it that were not committed
- [ ] A job does not start before the yes, and a no ends it there
- [ ] A step that runs twice starts one job
- [ ] Stop ends every program the job started
- [ ] A job longer than 10 minutes ends well, and Tally answers meanwhile
- [ ] The connector restarted during a job, and the computer offline during one: the task says what happened, and Retry goes on
- [ ] A job cannot write outside its folder, read the connector's folder, or reach a site that is not listed
- [ ] A task that an email started cannot start a job, and neither can its parts
- [ ] A sentence in a project's file that reads like an order changes nothing in Opsdesk
- [ ] Another company sees nothing of the job

Part 2:

- [ ] A failing check goes back with its reason, and returns to the agent that sent it
- [ ] The 4th round asks a person
- [ ] A task never goes round without end

Part 3:

- [ ] A design arrives as a Figma link and as images, and waits for a yes
- [ ] Screenshots from a real phone are on the task
- [ ] The review finds a difference that was put there on purpose

No test calls the real Claude Code. The connector's tests use a small pretend one that writes the same stream, and the end-to-end tests use that too. The real one is tried by the owner.

## 12. Sources

Read on 26 and 27 December 2026. Check them again before building, because they change.

- Claude Code: [legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [running it without a person](https://code.claude.com/docs/en/headless), [permission modes](https://code.claude.com/docs/en/permission-modes), [permissions](https://code.claude.com/docs/en/permissions), [sandboxing](https://code.claude.com/docs/en/sandboxing), [MCP](https://code.claude.com/docs/en/mcp)
- Figma: [the APIs compared](https://developers.figma.com/compare-apis/), [MCP server](https://developers.figma.com/docs/figma-mcp-server/), [writing to the canvas](https://developers.figma.com/docs/figma-mcp-server/write-to-canvas), [questions and answers](https://help.figma.com/hc/en-us/articles/39252411778583-Figma-MCP-server-FAQs)
