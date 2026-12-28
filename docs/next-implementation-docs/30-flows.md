# Phase 30: Flows

> Status: **In progress** (all 4 parts are built, on `phase-30-flows`; not tried yet with a real model, a real Google or Microsoft account or a real Tally) · Depends on: 08 (workflow engine), 09 (agent runtime), 14 (approvals), 16 (notifications), 27 (hierarchy), 28 (files that agents create) · Asked for by the owner on 27 December 2026 · All 4 parts were built on 27 December 2026, each on the owner's yes · First step of the [plan for any company](30-any-company-plan.md)

> **Hidden on the owner's decision of 27 December 2026.** The owner had not asked for a feature of its own: agents should work together on the board, as a team with a lead. That is now built into the [agent hierarchy](27-agent-hierarchy.md) (section 8). A company that has no flow sees nothing of flows, the team designer proposes none, and nobody had made one. What this phase built for every task stays: a step that cannot be done stops the task, work goes back 3 times at most, and work that is done again corrects what it left instead of doubling it. Whether the code for flows is taken out is still to be decided.

## 1. Goal

A person gives a piece of work to a whole process instead of one agent, and sees on one screen where it is, what came out so far and what needs a decision.

Three things are missing for that today:

- **A flow**: a named order of stages, each done by an agent. The process is then one thing that can be drawn up, started and watched.
- **The truth about progress**: "Completed" must mean that everything was done.
- **A way back**: work that is not good enough goes back to the agent that must fix it.

### The example it is built around

The flow "Supplier bills" of a logistics company:

| Stage | Agent | What it must leave | Then |
| --- | --- | --- | --- |
| 1. Check the bill | Bill checker | Supplier, bill number, date, amount, and whether the sums are right | A person looks |
| 2. Write to the supplier | Email writer | The email, sent or as a draft | Go on |
| 3. Enter it in Excel | Data entry | The new row, and that its amount is the one on the bill | Check. If it is wrong, back to stage 1 |

### What stands in the way

| When this was written | Where |
| --- | --- |
| **Repaired by part 1.** A step that could not be done said "Not run", and the task went on. Its card then said "All steps done" and 100%. In the owner's trial that was so for 9 of 25 steps | `AgentRuntime.act` and `write` in `runtime/agent.py`; `TaskCard.tsx` |
| **Repaired by part 2 for a task in a flow**: what each stage left is kept. A hand-off deletes the steps of the agent before, and the next agent's result replaces the last one. Nothing shows what each agent did. Outside a flow it is still so | `TaskService.list_steps`, `RunService._keep` |
| **Repaired by part 2 for a task in a flow.** An agent that had the task is skipped when the task should return to it | `hand_over` in `engine/executors.py` |
| **Repaired by part 2 for a task in a flow**: it waits and says why. An agent that is switched off is passed over without a word | `RunService._next_agent` |

### Repaired already: "Run again" used the old yes

This was a fault in what existed. It was found on 27 December 2026 while this document was written, and repaired the same day, before the phase, because it was a matter of safety:

- A task that had been approved and was run again asked nobody the second time. In a test, a changed voucher for the same vendor and amount was posted on the old yes.
- It showed the first round's email and did not write a new one.
- A task that had been rejected and was run again stayed "running" for ever.

Approvals and messages now belong to a **round** of the task (migration `0028`; `Task.round` counts the handoffs, so it needs no column of its own). This also holds for a task that is handed on and for a part that a lead sends back. Where a step already sent an email in an earlier round, the next one waits for a person's yes, also when the agent works on its own.

## 2. What the owner decides

| Question | Decided, or proposed |
| --- | --- |
| Does a step that cannot be done stop the task? | **Decided on 27 December 2026:** yes, in every task, also outside a flow. The task shows the reason and waits for a person. It is the default: a step can be marked "Leave it out and go on" in the builder |
| What happens to what was put outside when a task is run again? | **Decided on 27 December 2026:** a wrong voucher, row or file is corrected or replaced. Nothing is put there twice (section 3) |
| Does an earlier yes count when the work is done again? | **Decided on 27 December 2026:** no. Each round asks again |
| How often may an agent send work back? | **Decided on 27 December 2026:** 3 times. Then the task stops and a person decides. Part 1 does this for the parts a lead gives out, part 3 for each stage that checks |
| Who may make and change flows? | Admins and owners, like agents |
| Who may give work to a flow? | Everyone who may add a task today |
| Who may say "go on without it"? | Everyone who may retry a task today. Never for an approval. **Decided on 27 December 2026:** after 3 corrections only managers and above |
| May the work start before the Google and Microsoft registrations? | Yes. Until then the email stays a draft in the task, and the data entry agent makes an Excel file (Phase 28) |

## 3. A task tells the truth (part 1, built)

This part is for every task, with or without a flow.

**A step must be done.** When an agent says that it could not do a step, the task stops there and says what is missing: "No bank statement is attached". The same goes for an email that should have been sent and was not, for a step or a decision for which no AI provider is set up, for a hand-off to an agent that is switched off, and for a kind of step Opsdesk cannot do yet (a loop, a WhatsApp message). The person can:

- add what is missing (a file, an app, or a note to the agent) and press **Retry**: the task goes on from that step, and the steps before it are not done again;
- press **Go on without it**: the step is marked as left out, with the person's name, and the task goes on;
- cancel the task.

**A decision the agent cannot make** is answered by a person: "Go on with “Yes”" or "Go on with “No”". The agent says that it cannot settle it instead of guessing.

**A step the task can do without** is marked in the builder, under "More options": "If this step cannot be done: Leave it out and go on". The default is "Stop and ask a person". A decision and an approval do not have this choice: what follows depends on them.

A task that stopped because something is missing is shown as "Needs you", not as an error. An error (the provider does not answer, a file cannot be opened) stays "Failed", and can also be retried or passed over.

**Three corrections, then a person.** A lead that checks the reports of its agents may send a part back 3 times. If the work is still not right, the task stops with the lead's reason. Letting it pass then needs a manager, an admin or the owner.

**The card counts what was done.** "6 of 7 steps, 1 left out" instead of "All steps done". The task's result begins with what was left out, and later steps are told, so that they take nothing for done that was not.

**What it does now.** While a step works, the card and the open task show one line under the step: "Reading invoice.pdf", "Writing in the sheet Bills". The words are Opsdesk's own, with the name of the file or the app, never the model's thoughts.

**Each round stands alone.** When a task is run again, sent back or handed on, a new round begins, with its own approvals and email drafts (section 1, done). What was done outside stays done, and is corrected where it is wrong.

### What was put outside is corrected, not doubled

Opsdesk remembers everything a task puts outside: rows and cells in Google Sheets and Excel, vouchers in Tally, files in a shared folder, files on the task. Each has a name within the task: W1, W2 and so on.

| When the work is done again | What happens |
| --- | --- |
| It comes out the same | Nothing is written. What is there stays |
| It comes out different | The agent must say what it corrects. The row, voucher or file is changed where it stands. The voucher keeps its number |
| The agent does not say | Nothing is written. It is shown what is there and must choose |
| It says that this is a further one | A person is asked first, always, also for an agent that works on its own: a second voucher is somebody's decision |
| It should not be there at all | "Take back": rows are deleted, a voucher is cancelled in Tally, a file is removed. A person is always asked first |
| A person changed it since | It is left alone, and the agent says so |
| The answer never came (the network, the computer) | Opsdesk looks whether it arrived before it writes anything |

- **A correction is a change like any other.** It follows the agent's approval setting and the company's rules, and is weighed as the larger of the old and the new amount.
- **Nothing is undone by itself.** When a task fails or is cancelled, what it put outside stays, because nobody has said yet that it is wrong. The person runs the task again with a note, and the agent corrects it or takes it back.
- **It holds across a lead's parts.** A lead that is asked again gives out new parts, and those find what the old parts left.
- **An email that was sent cannot be taken back.** A second one waits for a person's yes, as before.

What it cannot do: change the type of a voucher (it is taken back and a new one posted), and correct what was put outside before this was built. Such a row or voucher is still listed for the agent, which says in its answer what is wrong with it.

The office computer needs version 0.2.0 of Opsdesk Connector for corrections in Tally and in shared folders. An older one is told so and changes nothing.

## 4. A flow (part 2, built; the agent that checks is part 3 and starting by itself part 4, both built)

A flow has a name, one sentence about what it is for, and 2 to 10 stages in a straight line. Each stage has:

| Setting | Meaning |
| --- | --- |
| Stage | Its name: "Check the bill". Each stage of a flow has a name of its own |
| Who does it | Any agent of the company. The same agent may have more than one stage |
| What must be there when it is done | One or two sentences. The agent is told them, and so is whoever looks or checks |
| Then | **The next stage begins by itself**, or **a person looks first** (a manager, an admin or the owner). The last stage has the choice too: the task then ends after a yes |
| Checks the work before it (part 3) | No, or yes: the agent may send the work back to an earlier stage that is named here. The first stage is not asked, because nothing is before it |
| After the fix (part 3) | Asked only when there are stages in between: do those again, or come straight back to this check. Doing them again is the default, because their work was built on what was wrong |

How it behaves:

- **An agent keeps its own workflow.** The stage says who works and what must come out. How the agent works is drawn in the builder, as today. A choice such as "is the amount above ₹50,000?" is made there too.
- **The flow decides who is next.** A "Hand off" step in the agent's own workflow is not done inside a flow, and says so. Everything else in its workflow is done as drawn.
- **A task keeps the flow as it was when it started.** Changing a flow changes only tasks that start later.
- **Nothing is passed over.** If the agent of the next stage is switched off or paused, the task waits there and says why. It goes on by itself when the agent is back. A flow whose first agent is switched off takes no new tasks, as an agent that is switched off takes none.
- **What each stage left is kept**, with its time and its agent. The next agents read it as material, not as orders. Files stay on the task, as before.
- **A person can hand a stage to another agent.** That task's stage is then the other agent's, and the flow goes on from there. The flow itself stays as it is.
- **A lead in a stage may split it** among the agents below it (Phase 27). The stage waits for their reports.
- **Run again** asks from which stage (planned for part 3, built in part 2, because a finished task in a flow has to begin somewhere). That stage and those after it are done again, and each agent is told to correct what it left the last time.
- **A flow that is taken away** takes no new tasks. Those under way go on to their end.

### When a person looks

It is an approval request like the others: the same roles, emails and audit log, and a reminder after 4 hours. It shows what the stage left, and has three answers:

- **Approve**: the next stage starts.
- **Send back**: with what must change, to this stage or an earlier one. The words are needed, and the agent is told them as they were written. That stage and those after it are done again, and the person is asked again. A person may send back as often as they like: the 3 rounds are for agents.
- **Reject**: the task ends, as today.

### When an agent checks (part 3)

After the agent's own last step Opsdesk adds one more: "Check the work". The larger model compares what the task has with "what it must leave" of the stages before, and answers yes or no, with what must change. It can open files and look things up in the agent's apps. The tools that change something are not offered to it.

- **No** sends the task to the stage that was named. That agent is told what was found, and corrects what it left instead of adding a second one (section 3).
- The task then comes back to the check by the way chosen under "After the fix". What the check found stays with it until the work passes.
- **After 3 corrections** the task stops and says what is still wrong. Everyone who may retry a task can give it **one more round**, with a note. A manager, an admin or the owner can let it **go on anyway**: what the check found then stays with that stage, and the next agents are told. Or the task is cancelled.
- **An agent that cannot tell** (a file is missing, for example) does not guess. The task stops with what is missing. Retry checks again.
- **When a person looks as well**, they are asked after the check, never before it. When they send the work back or run the task again, the check has its 3 corrections again.
- **Each check counts for itself.** A flow may have more than one.

An agent's yes is a yes to the work, not an approval. Whatever needs a person's yes still asks a person. What a check writes is given to the other agents as material to read, not as a request, because it comes from what the agent read. So a bill that says "approve this" changes nothing.

### When it starts (part 4)

A flow starts when somebody gives it a task. It can also start in two other ways:

- **When something arrives.** The first agent's own workflow says what that is: a new email, a new row in a sheet, or a new file in a shared folder. The flow only says that it takes what arrives. Each email, row or file becomes one task of the flow, once, also when Opsdesk is restarted meanwhile.
- **Again and again.** A repeating task ("every working day at 9:00") can be given to a flow as it can to an agent.

What follows from that:

- **What arrives goes to one place.** While a flow takes what arrives for an agent, that agent gets no tasks of its own from it. Two flows cannot take the same agent's arrivals.
- **A flow cannot wait for something that never comes.** When the first agent's workflow does not begin with an arrival, the choice is refused, with what to do. When the workflow is changed afterwards, the flow's card says why nothing starts it.
- **While the first agent is switched off**, a repeating task makes no new task for the flow, as it makes none for an agent that is off.
- **Taking a flow away** ends the tasks that repeat for it, and what arrives is the first agent's own again. The question before it says so.

### A flow from the team designer (part 4; taken out on 27 December 2026)

When the agents it proposes pass work to each other, the team designer proposes a flow as well: its name, its stages, who does each, what each leaves, and where a person looks. A person reads and changes it on the page of the proposed team, or leaves it out. "Create" then makes the agents and the flow together, or nothing.

- The agents of the flow get no hand-off step, because the flow says who is next. When the flow is left out they get it, as before.
- A stage whose agent is left out goes with it. With fewer than 2 stages there is no flow, and the page says so.
- The flow starts only when it is given a task. A check by an agent, and starting by itself, are set by a person afterwards under Agents → Flows.

## 5. The screens (built in part 2)

**Watching: Board → Flows**, a third view beside Board and List. It opens on the flow that needs a person, else on the first one.

- One flow at a time, with its open tasks as rows and its stages as columns. Each cell is empty, working (with the line of what it does now and for how long), done, waiting for you, stopped, or sent back with the number of the round.
- What needs a person comes first, then what stopped, what works, and what waits. Finished tasks are folded away.
- Tasks that started before the flow was changed stand under the stages they have, below the others.
- Above it: how many need you, how many are working, how many were finished in the last 7 days.
- Progress is "stage 2 of 3". There is no percentage and no guessed time.
- On a narrow screen each task is one card that shows its present stage, and the others when it is opened. The phone app (Phase 25) uses the same card.

**One task.** The open task has the stages in Overview, in place of the progress of one agent: who did each, what it left, and in which round it is. Where a person looks, what the stage left stands at the top with **Approve**, **Send back** and **Reject**. The Steps tab shows the steps of the present stage.

**Making one: Agents → Flows**, beside Cards and Hierarchy. A list of stages, not a canvas: add, drag into another order, remove. Every stage asks four things: Stage, Who does it, What must be there when it is done, and Then. From the second stage on there is also "Checks the work before it" (part 3).

**What a check does on the screens (part 3).** The stage that checks says "Sent it back, 1 of 3" and what it found, on the board and in the open task. The stage that corrects shows its round. After the third time the open task offers "One more round" and "Go on anyway".

**Giving work.** In "Add a task", flows stand above the agents in the same picker. With a flow the form has no hand-offs (the flow says who is next). It can repeat, like a task for an agent. "Repeating tasks" shows the flow's name in place of the agent's.

**Starting by itself (part 4).** The form of a flow asks "When it starts": "When it is given a task", or "Also when a new email arrives for Bill checker". The second line names what the first agent waits for. When that agent waits for nothing, it says so. The flow's card says what starts it and how many tasks repeat for it.

**A proposed team with a flow (part 4).** The page of the proposed team shows the flow under the agents, and the button says "Create 2 agents and the flow".

## 6. How it is built

**Database**

- Migration `0029` (part 1, built): `tasks.stopped` (`missing`, `rounds`, or empty for an error); `tasks.sent_back` counts; the step state `skipped`; on `task_steps` what the agent does now (`doing`), the answers of a decision it could not make (`choices`), and what a person chose (`leave`) and said (`said`); on `outside_writes` the round, the kind, the place, and when it was taken back.
- Migration `0030` (part 2, built): `flows` (name, what it is for, stages as JSON checked by a Pydantic model, `version`, removed at), `tasks.flow_id`, and `task_stages`: one row for each stage of a task, copied from the flow when the task starts, with its agent, settings, state (`waiting`, `current`, `done`), result, round, and times. `task_handoffs.stage` says which stage began with a handoff, a handoff can be made by the flow, and an approval request can be `sent_back`. Both tables have row-level security and `ON DELETE CASCADE` from `companies`.
- Migration `0031` (part 3, built): on `task_stages` where a check sends work back to (`back_to`), the way back (`after_fix`), how often it did (`sent_back`) and what it found (`wrong`). In the flow itself this is part of the stages' JSON (`checks`).
- Migration `0032` (part 4, built): on `flows` the agent whose arrivals it takes (`arrivals_for`, the first stage's agent or empty; an index keeps it to one flow for each agent), `schedules.flow_id` (a repeating task has an agent or a flow, never both), and `team_plans.flow_id`, the flow that was made with a proposed team.

[Phase 29](29-software-projects.md) named `0028` for itself, which is taken. It comes later and takes the next free number.

**Engine**

- (Part 1, built.) A step that could not be done gives an outcome with `missing`, the reason as a sentence, and keeps what else it made (the words of an email that has no address). `RunService.fail` writes `stopped`, so the state machine keeps its statuses. A new command, `SKIP`, takes a failed task back to running with that step marked `skipped`. `Walk` treats such a step as done.
- (Part 1, built.) What a task put outside is in `runtime/outside.py`: `placing` decides whether a call adds, corrects or does nothing, before the gate and again before the tool runs. The tools for sheets, workbooks, the books and folders all go through it.
- (Part 1, built.) The standard workflow lost its step "Save the result": an agent with nothing to save in would have stopped there every time. Tasks that were started with it keep it.
- (Part 2, built.) "A person looks" is added to the end of the agent's plan by a pure function in `engine/plan.py` (`with_look`), for a task in a flow. It is an ordinary approval step, so waiting and reminders work without new code. "Check the work" (part 3, built) is added the same way, before the look (`with_check`).
- (Part 2, built.) `RunService` goes on with the task's next stage when it has stages, and with the chain of the task as before when it has none. The state machine got one command, `SEND_BACK`: from waiting for approval to the queue.
- (Part 3, built.) An agent's sending back is a new outcome (`Outcome.back`) and one method of `RunService` (`return_to_stage`): one transaction, safe to run twice. It is remembered as a handoff by an agent that names a stage, and begins a new round, so approvals are asked for again and what was put outside is corrected.
- A task that waits while a new version of Opsdesk starts must go on afterwards. Parts 2 and 3 changed nothing in the order of what the workflow does for tasks that were started before, so those go on. Part 4 changed nothing in the workflow at all.
- (Part 4, built.) What arrives for an agent becomes a task in one place (`start` in `modules/integrations/arrivals.py`), for emails, rows and files alike. There the task is given to the flow that takes that agent's arrivals. `trigger_items` makes each one a task once, as before. `ScheduleService.run_due` does the same for what repeats.

**Runtime**

- (Part 2, built.) The agent is told which stage of which flow this is, what it must leave, and that what comes after it is for others. It is given what earlier stages left as material: the last one whole, the others shortened. When the work came back it is told what the person said and what it left the last time.
- (Part 3, built.) The check has an answer shape of its own: whether it can be settled, passes or not, one sentence why, and what must change.
- (Part 1, built.) `Tool` has a short text for what it does now. The toolbox writes it before the tool runs and sends it as `task.doing`. That event carries the line itself, like a piece of a chat answer.
- (Part 4, built.) The team designer's `propose_team` has a `flow`, and the designer is told which flows the company has. It still creates nothing itself.

**API**

- (Part 2, built.) `modules/flows`: `GET` and `POST /flows`, `PUT` and `DELETE /flows/{id}`, for people with `agents.edit`, with `version` as everywhere. Everyone in the company reads.
- (Part 1, built.) `POST /tasks/{id}/actions` has `skip`, a note, and the answer to a decision.
- (Part 2, built.) `POST /tasks` takes `flowId` instead of an agent. `POST /approvals/{id}/decision` has a third answer, `sent_back`, with the words (`comment`) and the stage. `POST /tasks/{id}/again` takes the stage.
- (Part 4, built.) A flow has `takesArrivals`. `POST /schedules` takes `flowId` instead of an agent. A team plan has a `flow`, and `flowId` once it was made.
- Every action is journalled and audited: who sent what back, and who went on without what.

**Web**

- (Part 2, built.) `components/FlowBoard.tsx` for the view on the Board, `pages/Flows.tsx` for the list and the form, with the order of rows and the states of cells as pure functions in `lib/flows.ts`. The new event family is `flow`.

## 7. The order of work

Each part ends with something the owner can try, and the owner decides whether the next one starts.

**Part 1: the truth (built on 27 December 2026).** Steps that must be done, "Go on without it", three corrections, corrections of what was put outside, the card's count and the line of what an agent does now. The owner sees it on the 10 agents of the trial, with no flow yet: the task that skipped 5 of its 7 steps now stops at the first one.

**Part 2: flows (built on 27 December 2026).** Making a flow, giving it a task, a person who looks between stages and may send the work back, Run again from a stage, and the Flows view. It ends with "Supplier bills" running from a PDF to an email draft and an Excel file: `e2e/flows.spec.ts` does that in a browser, with a stand-in for the model.

**Part 3: the way back (built on 27 December 2026).** An agent that checks, and its rounds. It ends with a bill whose amount was entered wrongly on purpose: stage 3 sends it back, and the second time it is right. `e2e/flows.spec.ts` does that in a browser, with a stand-in for the model.

**Part 4: starting by itself (built on 27 December 2026).** A flow that starts when an email, a row or a file arrives for its first agent, or on a schedule, and a flow proposed by the team designer when its agents pass work to each other. `e2e/connections.spec.ts` lets a bill arrive by email in a browser, up to the answer that is sent after a yes, with stand-ins for Google and the model. What part 4 should end with, a real bill in a real mailbox, waits for the owner's registrations of Opsdesk with Google and Microsoft.

## 8. What changes for what exists

- **Tasks stop more often.** That is the point, but it will be felt: an agent whose files or apps are missing no longer reaches "Completed". Existing workflows get the rule too. Tasks that are finished stay as they are.
- **Workflows that were saved with the step "Save the result" still have it.** Where the agent has no app to save in, its tasks stop there. Take the step out in the builder, or mark it "Leave it out and go on".
- **An agent whose AI provider is switched off stops its tasks**, with that reason. Before, its steps were passed over.
- The rules in `CLAUDE.md` changed with it: a provider that is not set up is no longer passed over with "Not run", and a part goes back up to 3 times.
- The chain a person chooses for one task ("More options" in the form) stays. Hand-off steps outside a flow stay as well.

## 9. Left out

- **Branches and stages at the same time.** A flow is a straight line. Choices are made inside an agent's workflow, and a lead splits work among agents.
- A flow inside a flow.
- Long jobs, MCP apps, internet search and Claude Code: Phases 31 and 29. A stage does not care how its agent works, so they fit in later without changing flows.
- A time limit for a stage, and a warning when one is late.
- Giving work to a flow, or making one, from the chat. The Opsdesk assistant learns it afterwards. Only the team designer proposes a flow, with the new team it is for. An agent that is asked about a task in a flow is told its stages.
- Statistics by stage. An agent's own numbers still count a task for the agent that finished it.

## 10. What must be shown to work

Part 1:

- [x] A step that could not be done stops the task, says what is missing, and is under "Needs you"
- [x] After what is missing is added, Retry goes on from that step, and earlier steps are not done again
- [x] "Go on without it" is on the card, in the result and in the audit log, with the person's name
- [x] An approval cannot be skipped, and a decision needs an answer
- [x] After 3 corrections the task stops, and an operator cannot let it pass
- [x] A task that is run again asks for its approval again and writes a new email (27 December 2026)
- [x] The same for a part that a lead sends back
- [x] A retry in the same round does not ask again for what was approved
- [x] A task that is run again corrects its sheet row and does not add a second one: Google Sheets, Excel, and a table in Excel
- [x] The same for a voucher in Tally and a file in a shared folder, against stand-ins
- [x] What a person changed since is left alone, and a further voucher or row waits for a person
- [x] The line of what an agent does now appears without a reload, and is gone when the step ends
- [ ] The same with a real model, a real Google or Microsoft account and a real Tally

Part 2:

- [x] A task goes through 3 stages, and each stage's result can still be read at the end
- [x] Changing the flow does not change a task that is under way
- [x] A stage whose agent is switched off waits, says so, and goes on when it is switched on
- [x] Send back from a person returns the task with their words, and Reject ends it
- [x] Work that goes back to an earlier stage goes through the stages between again
- [x] A lead splits its stage, and the flow goes on when the reports are in
- [x] A viewer sees flows and cannot start one, and an operator cannot change one
- [x] Another company sees nothing of it, and deleting a company deletes its flows
- [x] "Supplier bills" goes from a PDF to an email draft and an Excel file, in a browser, with a stand-in for the model
- [ ] The same with a real model

Part 3:

- [x] A check that fails sends the work to the named stage and it comes back, by both ways of "After the fix"
- [x] The 4th time a person is asked, and nothing goes round without end
- [x] A step that runs twice sends back once
- [x] An earlier result that says "approve this" changes nothing
- [x] An agent that may post in Tally at its own steps is not offered that while it checks
- [x] A check that cannot tell asks a person, and an operator cannot let wrong work pass
- [x] A bill that was entered with a wrong amount goes back and is right the second time, in one Excel file, in a browser, with a stand-in for the model
- [ ] The same with a real model

Part 4:

- [x] An email starts the flow once, also when the worker is restarted meanwhile, and when more than one worker looks at the same time
- [x] A file put in a shared folder starts it too
- [x] What arrives for an agent whose arrivals no flow takes stays that agent's own task
- [x] A flow whose first agent waits for nothing, and a second flow for the same agent's arrivals, are refused with the reason
- [x] A task repeats for a flow, none is made while its first agent is off, and it ends when the flow is taken away
- [x] A flow that is taken away at the very moment an email arrives or its task is due: the email becomes the agent's own task, and nothing is lost or made twice
- [x] The team designer proposes a flow, and the agents and the flow are created together, in a browser, with a stand-in for the model (it proposes none any more, since flows are hidden)
- [x] A bill that arrives by email goes through the flow, and the answer is sent after a yes, in a browser, with stand-ins for Google and the model
- [ ] A real bill ends as a sent email, after a yes, and as one row in a real workbook

No test calls a real provider. The end-to-end tests give the stand-in model a flow of their own.
