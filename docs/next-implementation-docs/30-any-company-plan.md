# Plan: Opsdesk for any company

> Status: **Proposed** · Asked for by the owner on 27 December 2026 · This is a plan over several phases (29 to 33, then 04, 17, 18, 25 and 19). Each new phase gets its own document when the owner says yes to it. Nothing here is built.

## 1. Where this goes

Today Opsdesk does a company's back-office work with agents of its own. The owner wants it to be the place from which any company runs its AI agents, whatever the work is and wherever the agent runs.

It then has three jobs:

- **Delegate.** A person gives a task to an agent or to a team of agents.
- **Connect.** Each agent gets the tools, folders and programs it needs, and no more.
- **Watch.** A person sees who works on what, how far it is, what came out, and what needs a decision.

The work itself is done by one of three kinds of worker:

| Worker | Example | State |
| --- | --- | --- |
| An Opsdesk agent: an AI model with the company's apps | Check a bill, write an email, fill in a sheet | Built |
| A program on the company's own computer | Claude Code writes the front end in a project folder | Designed in [Phase 29](29-software-projects.md) |
| An AI service on the internet | Higgsfield makes a video | Missing: Phase 31 below |

## 2. What is there already

Nothing has to be thrown away. These parts do not depend on the kind of company:

- Agents with a workflow drawn on a canvas, hand-offs from one agent to the next, and a hierarchy in which a lead splits a task.
- The engine that carries a task through its steps and survives a restart.
- Approval rules checked on the server, and an audit log that cannot be changed unseen.
- The board, the open task, live updates, notifications, usage and limits.
- Chat, the Opsdesk assistant, the team designer, and notes that teach the agents.
- A desktop app, built for macOS, and a connector for the office computer.

## 3. What blocks it

The most important first.

| # | What blocks it | Where | Solved in |
| --- | --- | --- | --- |
| 1 | **"Completed" is not always true.** A step that could not be done says "Not run", and the task goes on. In the owner's trial, all 5 finished tasks show 100% and "All steps done", but 9 of their 25 steps were not done. In one task it was 5 of 7 | `runtime/agent.py`, `RunService._complete`, `TaskCard.tsx` | 30 |
| 2 | **The process is nowhere as one thing.** "Design, front end, back end, testing" exists only as hand-off steps inside each agent, or as a list typed for one task. No screen shows it whole | `tasks.route`, `hand_over` in `engine/executors.py` | 30 |
| 3 | **Work cannot go back.** An agent that already had the task is skipped, so testing cannot return it to the front end | `hand_over` in `engine/executors.py` | 30 |
| 4 | **A person cannot see what an agent does now.** A task shows its current step, which may take 8 minutes, and nothing within it | `runtime/agent.py` | 30 |
| 5 | **Every app is written into the code.** There are seven kinds, two of them (ERP, CRM) only labels. A new app means changes in the database, the API, the runtime and the screens. An agent can use one connection of each kind | `IntegrationKind`, `CONNECTORS` and `links` in `runtime/connectors.py` | 31 |
| 6 | **No MCP and no internet search** | Nothing in the code | 31 |
| 7 | **No long jobs outside.** A step has 8 minutes and 6 calls of the model, and the office computer has 40 seconds to answer. A video or a coding job takes longer | `STEP_BUDGET`, `MAX_ROUNDS`, `device_answer_seconds` | 29, 31 |
| 8 | **No program can be run on a computer** | `apps/connector` | 29 |
| 9 | **No video, audio, zip or code files**, and 25 MB for each file | `modules/files/kinds.py`, `files_max_mb` | 32 |
| 10 | **Folders are narrow.** No subfolders, no changing a file, and every agent with the folders connection reaches every shared folder. One computer for a company | `runtime/office.py`, `UniqueConstraint("company_id")` on `devices` | 32 |
| 11 | **It speaks as a back office in India.** Four prompts say "back-office work", every agent is told about GST invoices, and the screens know only rupees. The database already has a currency for each company | `agent.py`, `conversation.py`, `assistant.py` and `designer.py` in `runtime`; `types.ts`, `lib/format.ts` | 33 |
| 12 | **Approval rules know bookkeeping only**: a posting, a payment, an email, a sheet, a file. Not "publish", "deploy" or "spend credits" | `ActionKind` | 29, 31, 33 |
| 13 | **It runs on one Mac, with no real sign-in.** A phone or a second company cannot reach it | Phases 04, 17 and 18 are open | Online |
| 14 | **No phone app, and no Windows app yet** | Phase 25 is proposed; the Windows build was never run | 25, 19 |

## 4. The three examples

### Logistics: bill checker, email, Excel

| Step | Possible today? | What is missing |
| --- | --- | --- |
| Check the bill | Yes. Agents read the file, and the sums of a GST invoice are checked by plain arithmetic | |
| Send the email | Built, tried only against a stand-in | The owner registers Opsdesk with Google |
| Enter the data in Excel | Built, tried only against a stand-in | The owner registers Opsdesk with Microsoft |

This one is the nearest. It needs Phase 30 and the two registrations, and no new connection.

### Software: design to deployment

| Step | Worker | Needs |
| --- | --- | --- |
| Design | Claude Code, writing in Figma | 29, part 3 |
| Front end, back end | Claude Code, in the project's folder | 29, parts 1 and 2 |
| Testing | Claude Code, with the project's own check | 29, part 2; on a phone, part 3 |
| Back to the front end when a test fails | | 30 |
| Deployment | An agent starts the company's own pipeline, such as GitHub Actions, after a yes | A new part 4 of Phase 29, or GitHub over MCP (31) |

Phase 29 ends at a branch that a person merges. That stays. A deployment agent starts a pipeline that exists already, and never holds the keys to production.

### AI video: trend to post

| Step | Worker | Needs |
| --- | --- | --- |
| Find what is trending | An Opsdesk agent with internet search | 31. A search finds what is written about trends. It does not give the platforms' own numbers |
| Write the script | An Opsdesk agent | Possible today |
| Make the video | Higgsfield, over MCP | 31, and 32 to keep the file in Opsdesk |
| Review | A person watches it in Opsdesk | 32. Opsdesk cannot show a video to a model |
| Post it | A person, with the file and the text ready | Posting by an agent comes later: each platform must approve the app first |

What the platforms ask before an app may post:

- **TikTok** shows posts from an app it has not audited only privately, and its guidelines turn down a tool that only posts to accounts its own team manages.
- **Instagram** needs a professional account, and Meta's app review before the app posts for other people's accounts.
- **YouTube** kept uploads from unverified projects private. Its revision history says that this ended on 2 November 2026, while the reference page still says otherwise. Try it before relying on it.

## 5. The phases

### Phase 30: Flows

Its document is [30-flows.md](30-flows.md). Flows were built and then hidden on the owner's decision of 27 December 2026: agents work together through the [hierarchy](27-agent-hierarchy.md), where a lead says who goes first and who waits. In short, what was built:

- A **flow** is a named order of stages that a task goes through, each done by an agent, such as "check the bill, write to the supplier, enter it in Excel".
- Each stage says what it must leave behind, and whether a person looks before the next one starts.
- A stage may check the work and send it back, 3 times at most. Then a person decides.
- A step that cannot be done stops the task and says what is missing, instead of passing as done.
- One screen shows every task of a flow, stage by stage, with what each agent does now. What needs a person comes first.

### Phase 31: Any app, and the internet

**Apps over MCP.** MCP is the common way for AI programs to use other tools, and many services offer it. Opsdesk learns to use such a server, so that a new app no longer needs new code.

1. An admin adds a server by its address and signs in, or gives a key.
2. Opsdesk lists its tools. A person marks which ones only read. The others count as changes and go through the approval rules.
3. In the builder a person ticks which of them each agent may use, 20 at most.

What must change in the code: many connections of one kind (`links` keeps one), a tool described by a JSON schema (`Tool.args` is a Pydantic model now), and a new dependency, the official Python SDK (`mcp`). Its version 2 supports the current protocol and has a client that signs in.

**Waiting for a result.** A service that makes a video answers "started" and is ready minutes later. A step may then end with "look again in 5 minutes". The engine waits and runs the same step again, for 24 hours at most. This works for any service, with no code for each one.

**Internet search.** One switch for each agent, off at first. It uses the search of the agent's own AI provider. Every search costs money, so it is counted in Usage.

**To try by hand first:** does Higgsfield accept a program like Opsdesk as a client, how does it say that a video is ready, how long does the link live, and how many credits does one video take?

### Phase 29: Claude Code on the company's computer

As written, with three changes when this plan is agreed:

- Sending back moves to Phase 30.
- The table is called `jobs` and names its program, so that Codex or Gemini CLI can be added. Both can run without a person and report as they go.
- Part 4 is added: start a deployment pipeline after a yes.

Its part 0, seven checks by hand in a terminal, can be done at any time.

### Phase 32: Files and folders

- Video, audio and zip files with a limit of their own, sent straight to storage, and a player in the viewer.
- Opsdesk fetches a finished video from the service that made it, from that service's address only.
- A shared folder may include its subfolders, and an agent may change a file in it. The old version is kept.
- Which folders an agent sees, and whether it may change them, is set for each agent.
- More than one computer for a company, so that a designer's Mac and the accounts computer can both be connected.

### Phase 33: Not only back office

- Prompts that take the kind of work from the company's profile.
- The GST invoice check becomes an ability a person switches on for an agent.
- The company's own currency on every screen and in the approval rules.
- Approval rules that know "publish", "deploy" and "spend credits".
- Ready-made teams to start from: software, video, logistics, back office. A person picks one, changes it and creates it.

### Online, phone and Windows

- **Online** (04, 17 and 18): real sign-in with Clerk, the security work, and a server on the internet. A phone app and a second company both need it.
- **Phone** (25): see what runs, what waits and what failed; approve, retry, stop, chat; a notification for each request. Agents are not built there. The document proposes Expo, because the API's types are already in TypeScript.
- **Windows** (19): the workflow that builds it exists. The owner runs it on GitHub, and someone tries it on a Windows computer.

## 6. What a person sets for each agent

One page, the most important first, the rest folded.

| Setting | Today | Then |
| --- | --- | --- |
| What it does, and its rules | Yes | The same |
| Apps | Five that work | Those, and any MCP server, tool by tool |
| Internet search | No | On or off |
| Folders | All shared ones, or none | Chosen ones, to read or to change |
| Code project | No | One or more, on a named computer |
| AI model | The provider only | Provider, and "best" or "economical" |
| Asking a person first | Always, by the rules, or never | The same |

## 7. Rules that come with it

- **A tool counts as a change until a person says it only reads.** What the MCP server says about its own tool is a hint, not proof.
- **A tool that changes is switched off.** When a server changes the description of a tool, a person looks at it again before agents use it.
- **Search and private data together are a risk.** A web page can carry hidden orders to send the company's data away. An agent that has both search and a mailbox or books gets a warning in the builder, and everything it changes outside needs a yes.
- **Opsdesk calls public `https` addresses only**, never one inside its own network.
- **Once means once.** For a tool that changes something, the call is written down before it is made. If the answer never came, a person is asked, and it is not repeated.
- **MCP servers that are programs** run only on the company's own computer, through Claude Code, never on Opsdesk's server.
- **No agent approves anything**, and no key goes through a chat, as before.

## 8. The order

One phase at a time. The owner tries each one before the next begins.

| Order | Phase | What the owner can try at the end | What it needs from the owner |
| --- | --- | --- | --- |
| 0 | Close 27 and 28 | Both with a real model | A look at them, and a yes |
| 1 | 30, Flows | The logistics flow from bill to sheet, seen on one screen | Registrations with Google and Microsoft |
| 2 | 31, Any app and the internet | A trend found, a script written, a video made | A Higgsfield account with credits |
| 3 | 29, Claude Code | A feature that goes from front end to testing, and back once | Part 0 by hand, and a small trial project |
| 4 | 32, Files and folders | The video watched and approved in Opsdesk | |
| 5 | 33, Not only back office | A new company that starts from a ready-made team | The words for each kind of company |
| 6 | 04, 17, 18, Online | Opsdesk opened from another computer, with a real sign-in | Clerk account, domain, hosting account |
| 7 | 25, Phone | A request approved from a phone | Apple and Google developer accounts |

**Why flows first:** all three examples need them, they cost no new account to build, and a screen for watching is worth little while "completed" can be wrong.

**What can move:** nothing in 2 to 5 needs the server online, so step 6 can come earlier if the phone matters more. The Windows build can be run at any time.

## 9. What the owner decides

| Question | Proposal |
| --- | --- |
| Who is it for first? | **Decided on 27 December 2026:** the owner's own company first, to test it. It is sold to customers later, so step 6 stays where it is |
| Do Opsdesk's own agents stay? | **Decided on 27 December 2026:** yes, both kinds. The bill checker and the script writer are such agents. Claude Code and Higgsfield are added beside them, on the same screen |
| Which example first? | Logistics, because it is nearly there. Then video, then software |
| Should a step that cannot be done stop the task? | Yes, unless it is marked "may be skipped" |
| May agents post or deploy? | Not at first. They prepare it, and a person does it. Later, always after a yes |
| Where does the server run? | One server in India for the first companies, and the larger set-up of Phase 18 when customers pay |
| Which phone first? | Android, then iPhone |
| What happens to Tally, GST and the rest? | They stay, as the ready-made team "back office" |

## 10. Left out

- Building agents on a phone.
- Two stages of a flow at the same time.
- A shop for agents or teams, payments and prices.
- Watching agents that Opsdesk did not start, such as a Claude Code window a person opened. Opsdesk sees only what was delegated through it.
- Offering Opsdesk's agents to other AI programs: that is [Phase 24](24-agent-specific-mcp-servers.md).

## 11. Sources

Read on 27 December 2026. Check them again before building, because they change.

- MCP: [signing in](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization), [Python SDK, what is new in version 2](https://py.sdk.modelcontextprotocol.io/whats-new/), [its release 2.4.0](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.4.0)
- Higgsfield: [its MCP server](https://higgsfield.ai/blog/Generate-AI-Videos-From-Claude-with-Higgsfield-MCP), [its API](https://higgsfield.ai/blog/generate-ai-videos-higgsfield-api)
- Internet search: [prices compared](https://www.digitalapplied.com/blog/web-search-apis-for-ai-agents-compared-2026), about 10 to 14 US dollars for 1,000 searches. This is not a provider's own page
- Other coding programs: [Codex](https://developers.openai.com/codex/noninteractive), [Gemini CLI](https://geminicli.com/docs/cli/headless.md)
- Posting: [TikTok](https://developers.tiktok.com/docs/en/content-sharing-guidelines), [Instagram](https://developers.facebook.com/docs/instagram-platform/content-publishing/), YouTube's [revision history](https://developers.google.com/youtube/data/revision_history?hl=en) and [reference](https://developers.google.com/youtube/v3/docs/videos/insert)
- Phone: [Expo's push notifications](https://docs.expo.dev/push-notifications/overview.md)
