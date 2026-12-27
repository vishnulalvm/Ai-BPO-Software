# Phase 27: Agent hierarchy

> Status: **In progress** · Depends on: 08 (workflow engine), 09 (agent runtime), 14 (approvals), 15 (usage) · Asked for by the owner on 23 December 2026

## 1. Goal

Agents can work the way a company does. An agent does its job and reports to a lead or a manager. A lead or manager that gets a task splits it among the agents below it, checks what they report, and gives the person one result. The hierarchy is optional: while it is off, every agent works alone, as before.

## 2. What the owner decided

| Question | Decision |
| --- | --- |
| Who splits a task | The agent decides. A lead or manager gives parts away when parts of the work are its agents' jobs, and does small work itself |
| Which model does a part | The lead says for each part whether it is simple (smaller model) or difficult (larger model) |
| The first chart | Opsdesk suggests one from the agents and departments, with the leads and the manager that are missing. A person changes it and saves it. Nothing is created before that |

## 3. The rules

- Three levels: Manager, Lead, Agent. An agent reports to at most one other, of a higher level, so there are no circles. An agent with no place works alone.
- A task is split once, at one step, into 6 parts at most. A part can be split once more by the lead that gets it (manager, lead, agent), and no further.
- A part is a task of its own: on the board, with its agent's workflow, approval setting and log. It gets the lead's written instructions and the task's files, not the text of the main task.
- Parts run at the same time. The step of the main task waits until every part is completed, rejected or cancelled. A part that failed is not a report: a person retries or cancels it.
- The lead reads the reports and may send each part back 3 times at most (once, until Phase 30), with what must change. If it is still not usable and the work cannot be done without it, the main task stops with the reason, and a person looks at it.
- Cancelling the main task or handing it to another agent cancels the parts that are still open. Pausing it does not stop them.
- Approvals stay with people. No agent, whatever its level, approves anything.
- The person who started the main task is told when a part fails.

## 4. Which model

| Work | Model |
| --- | --- |
| A lead or manager at a step it could split, and when it reads the reports | Larger |
| A part called simple | Smaller, also when its agent has apps or the task has files |
| A part called difficult, and every part that was sent back | Larger |
| Messages | Larger, as before |

This changes one earlier rule: until now an agent with apps, or a task with files, always had the larger model. With `OPSDESK_AI_ECONOMY=false` everything goes to the larger one.

## 5. How it is built

- **Tables** (migration `0025`): `agents.level`, `agents.manager_id`; `company_settings.hierarchy`; `tasks.parent_id`, `parent_step`, `difficulty`, `sent_back`.
- **API** (`modules/hierarchy`): `GET /hierarchy/suggestion` and `POST /hierarchy`, which saves the whole chart, creates its new agents and switches the hierarchy on or off, in one transaction, for people with `agents.edit`. It is refused with 409 when an agent was added, removed or changed meanwhile. The suggestion follows rules (names and departments), not a model.
- **Runtime** (`runtime/leading.py`): the tools `delegate` and `send_back` are offered only at an action step, to an agent with others below it. They change nothing by themselves: the step ends with an outcome.
- **Engine** (`RunService.delegate`): creates the parts, or sends them back. The step stays the current one (`View.reports` is `waiting`), a part that ends wakes the main task, and the same step runs again with the reports in front of the agent.
- **Web**: "Set up hierarchy" on the Agents page, then a switch between Cards and Hierarchy (`pages/Hierarchy.tsx`; the rules of moving and the layout are `lib/hierarchy.ts`). An open task shows its parts, or the task it is a part of; a task's card says how many parts have reported.

## 6. From the chat

The owner asked for this on 23 December 2026: a person explains the company in the chat, and the hierarchy comes of it. Both ways only propose, like everything else in the chat.

- **A new team, from the team designer.** An agent it proposes has a `level` and a `reports_to` (an agent of the team, or one the company has). The page of the proposed team shows who will report to whom, and each agent's "Reports to" can be changed. Creating the team saves the chart with it and switches the hierarchy on; a team in which nobody reports to anybody leaves the hierarchy as it is.
- **The company's own agents, from the Opsdesk assistant.** `arrange_agents` proposes one change (`hierarchy.save`, migration `0026`): who reports to whom, 6 missing leads or managers at most, or switching the hierarchy off. The card names every move and shows the whole chart. Confirming is refused with 409 `stale-change` when an agent was added, removed or moved meanwhile.
- **Levels follow from the place.** Nobody who writes "put the bills agent under accounts" thinks about levels, so `modules/hierarchy/chart.py` sets them, by the rules of the screen, and refuses circles and a fourth level in a sentence.
- "Describe it in chat" on the hierarchy page opens the assistant beside the chart, which follows once a change is confirmed.

## 7. Left out

- Leads do not split work asked for in a chat. A chat creates a task as before, and the task is split.
- No budget for each lead, and no limit on cost for a split task. Every step of a part counts as an action of its own, so a split task uses more of the plan than one that is not split.
- The team designer places only the agents it proposes. To arrange agents the company has, a person asks the Opsdesk assistant or moves the cards.
