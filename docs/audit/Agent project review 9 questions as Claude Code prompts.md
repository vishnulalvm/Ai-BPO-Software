# Agent project review: 9 questions as Claude Code prompts

Dec 11, 2026 · @Livo Dev

## How to use these prompts

Each prompt makes Claude Code audit your existing agent project first and change code only when there is evidence the change is needed. The source is a video on nine AI engineering interview questions; each section below merges its three answer levels into one answer, then gives the prompt.

1. Run Prompt 0 once. It maps your project and writes `AGENT_REVIEW.md`, which every later prompt reads.
2. Run one question prompt per Claude Code session, in the order given in the last section.
3. Read the audit report before you reply. Nothing is implemented until you type `implement` and name the items.
4. Skip any prompt whose topic your project does not use. Each prompt also checks this itself and stops early.

The prompts are written without knowledge of your codebase. Prompt 0 is where Claude Code learns your stack, requirements and existing evals.

## What matters most

Five ideas run through all nine questions. If your project gets these right, most of the individual answers follow.

1. **Product evals come first.** Every decision (model, RAG, latency fix, agent design) is checked against evals built on your own product's data, not public benchmarks.
2. **Diagnose before you fix.** Read full traces, find the actual failure or bottleneck, apply the smallest fix, then re-run the evals.
3. **Add complexity only on evidence.** Prompting and retrieval before fine-tuning. One agent before many. One baseline model before constant switching.
4. **Context is a budget.** Load instructions only when needed, isolate heavy work in subagents, and do not assume a model uses everything that fits in its window.
5. **Security lives in code outside the model.** Assume the model can be manipulated and make sure the attack still fails.

## Prompt 0 · Baseline audit and review rules

This prompt changes no code. It produces the project map and the rules that keep every later session from making changes your evals and requirements do not call for.

```text
You are reviewing an existing AI agent project. Do not change any code in this session.

1. Read the codebase and map how the agent system works: entry points, each agent and its role, the models used and where they are configured, tools and external APIs, any retrieval/RAG pipeline, any skills or subagents, memory and state, logging and tracing, existing tests and evals, and how authentication and permissions are handled.

2. Find the stated requirements: README, docs, config, comments, issue files. List what the product must do, for whom, and any latency, cost, quality or security targets. Mark anything you inferred rather than found.

3. Write AGENT_REVIEW.md at the repo root with these sections:
   - Architecture map (with file paths)
   - Requirements and targets (found vs inferred)
   - Evals and tests that exist today, and what they cover
   - Open questions for me
   - Review rules (copy the rules below exactly)
   - Review log (empty for now)

Review rules, to apply in every later review session:
- Audit first, report second, change last. Never implement until I reply "implement" and name the items.
- Every finding cites file paths and line ranges.
- Recommend a change only if it is tied to (a) a failing or missing eval, (b) a trace or log that shows the problem, or (c) a written requirement. Otherwise record "no change needed" and say why.
- Prefer the smallest fix that addresses the observed failure. No rewrites, new frameworks or new agents without evidence.
- Before any change, record baseline eval results. After it, re-run and show the comparison, including cost and latency.
- If a topic does not apply to this project, say so in one line and stop.
- Append each session's findings and decisions to the Review log in AGENT_REVIEW.md.

Finish by asking me the open questions.
```

## Q1 · Choosing the model

Pick the model with evals on your own product, settle on a baseline, and revisit only when evals or cost and latency targets fail.

- **Level 1, the dimensions.** Shortlist on quality, cost and latency, then context window and task strengths (coding, reasoning, multimodal), then hosting: open-weight models give control and keep data in-house but you run them; API models need less infrastructure. Public leaderboards help narrow the list.
- **Level 2, product evals.** Leaderboards measure general ability, not your users. Build a reference dataset of representative inputs, expected outputs or behaviours and scoring criteria, then run the shortlisted models on it and compare quality, real serving cost and speed.
- **Level 3, judgment.** Chasing every new release stalls the build. Choose a baseline that passes and move on, growing the dataset with production failures. Route simple steps to a smaller model and hard reasoning to a stronger one. Switching is not free: prompts, tool calls and structured outputs behave differently, so regression-test first. Often the failure is in the context, tools or harness, not the model.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: model selection.

Audit:
1. List every model call in the code: which model, where it is configured, what the step does (routing, extraction, planning, generation, judging) and typical input and output size.
2. Check whether model names are hard-coded in many places or set in one config, and whether one model is used for every step.
3. Check whether a product eval set exists that can compare models on this product's own tasks. If not, record that as the blocker and point to the evals review.
4. For each step, use traces and eval results to judge whether failures come from the model itself or from the prompt, context, tools or harness around it.

Best approach to compare against:
- Model choice is decided by product evals on our own data. Public leaderboards only shortlist.
- One baseline model that meets requirements, then stop switching. Revisit only when evals or a cost or latency target fails.
- Bounded steps (routing, classification, extraction) can use a smaller, cheaper model; hard reasoning keeps the stronger one.
- Any model swap needs a regression run, because prompts, tool calling and structured outputs can behave differently.

Report a table: step, current model, evidence of fit, recommendation (keep / test smaller / test stronger / fix harness instead). Propose a model change only where evals or a cost or latency target support it. Wait for my go-ahead before changing anything.
```

## Q2 · RAG versus fine-tuning

Start with a capable model, good prompting and retrieval; fine-tune only for a proven, repeated failure or to move a simple high-volume task onto a cheaper model.

- **Level 1, definitions.** RAG gives the model external information at answer time. Fine-tuning changes the model's weights through training. Frequently changing data points to RAG; a consistent style or a specialised task points to fine-tuning.
- **Level 2, trade-offs.** RAG updates without retraining but fails when the right evidence is not retrieved. Fine-tuning needs high-quality examples, and each behaviour change means new data and another training run. The two can be combined: retrieval for current facts, a tuned model for procedure.
- **Level 3, judgment.** Fine-tuning is rarely the first step. It needs a specific failure pattern, enough good examples and a baseline to beat, and a poorly trained model can overfit. Diagnose with evals: missing evidence means fix retrieval; correct evidence with repeated task failure is a fine-tuning candidate. Test on a held-out set, never the training examples. The other valid reason is cost: a small tuned model can match a large one on a simple, repetitive task.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: RAG versus fine-tuning.

Applies only if this project uses retrieval, uses a fine-tuned model, or has a recurring quality or cost problem that either could solve. If none is true, say so and stop.

Audit:
1. Describe how knowledge reaches the model today: static prompt text, retrieval, tool lookups, a fine-tuned model, or a mix. Cite the code.
2. Identify what knowledge changes often (must not be baked into prompts or weights) and what behaviour must be consistent (style, procedure, classification labels).
3. From evals and traces, sort recurring failures into: (a) needed evidence was missing from context, (b) evidence was present but the task was still done wrong, (c) other.
4. Find high-volume, simple steps running on a large model where evals already pass.

Best approach to compare against:
- Order of attempts: capable model, better prompting, retrieval and context engineering, and only then fine-tuning.
- Type (a) failures are retrieval problems. Type (b) failures that repeat, with enough good examples available, are the only fine-tuning candidates for quality.
- Fine-tuning for cost is valid when a small model could do a simple, repetitive step that a large model does today.
- Any fine-tune needs a baseline to beat and a held-out evaluation set separate from the training examples.

Report the failure breakdown with examples, then a recommendation per failure type. Do not propose fine-tuning unless the evidence above exists; if it does not, say what cheaper fix to try first. Wait for my go-ahead before changing anything.
```

## Q3 · Long context versus retrieval

A large context window tells you what fits, not what the model will use; compare long context and retrieval on the same questions before choosing.

- **Level 1, the options.** For a large document set, either retrieve the relevant parts with RAG, or count the tokens and pass everything if it fits.
- **Level 2, when each fits.** Questions that connect information across many documents favour long context. Focused questions about a few sections favour retrieval. RAG needs an index and retrieval infrastructure and can miss evidence. Long context skips that pipeline but resending hundreds of thousands of tokens is expensive. Prompt caching cuts that cost when many questions hit the same documents: keep the document prefix stable and put the changing question after it. Caching changes cost, not answer quality.
- **Level 3, judgment.** Models can miss evidence buried mid-prompt, a known effect called lost in the middle. Test with questions whose evidence sits at the start, middle and end of the material, and run both approaches on the same set.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: long context versus retrieval, and prompt caching.

Applies only if this project sends large documents, long histories or big tool results to the model. If it does not, say so and stop.

Audit:
1. Find every place where large content enters a prompt. For each, estimate token size, how often it is sent, and whether the same content is resent across calls.
2. Check prompt structure: is stable content (system prompt, documents, tool definitions) placed first and the changing part (the user question) last? Is the provider's prompt caching enabled where supported, and does anything in the prefix change per call and break the cache?
3. Classify the questions asked of that content: cross-document synthesis, or focused lookups in a few sections.
4. Check whether evals include questions whose evidence sits at the start, middle and end of long inputs.

Best approach to compare against:
- Cross-document synthesis can justify long context. Focused lookups are usually cheaper and more reliable with retrieval.
- Repeated questions over the same material should use prompt caching with a stable prefix. Caching lowers cost only; it does not improve answers.
- Fitting in the window does not mean the model uses it. Position-based evals are needed before trusting long context.
- When both are viable, decide by running both on the same eval questions and comparing quality, cost and latency.

Report: a table of large-context call sites with size, frequency, cache status and question type, then recommendations. Add position-based eval cases only if long context is in use and they are missing. Wait for my go-ahead before changing anything.
```

## Q4 · Evals for free-form output

Build evals from the failures you observe in real traces, and calibrate any LLM judge against human labels before trusting it. This is the foundation the other eight reviews depend on.

- **Level 1, the methods.** Three ways to evaluate: code checks (valid JSON, required fields, formatting), LLM judges for open-ended output, and human review. Human review does not scale, so most products use code checks and judges, with people handling the cases that need judgment.
- **Level 2, what to build.** Start from logging, tracing and error analysis. Assemble a reference dataset of roughly 50 to 60 examples: normal requests, messy real ones, failures already seen, and cases where a mistake is costly. Inspect full traces (input, what was retrieved, which tools and models ran, output), find recurring failure patterns, and write targeted evals for those patterns.
- **Level 3, judgment.** The evals themselves need evaluating. A well-written judge prompt is not proof the judge is right. Calibrate it against examples labelled by humans, ideally domain experts, and measure agreement. Several LLM judges agreeing with each other does not mean they agree with people.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: product evals. This review is the foundation for all the others.

Audit:
1. Tracing: can I see, for one request, the full trace: input, retrieved context, every model and tool call with arguments and results, final output, latency and token cost per step? List what is missing.
2. Reference dataset: does one exist? How many examples, and does it cover normal requests, messy real-world requests, known past failures and high-consequence cases?
3. Existing evals: list each one, its type (code check, LLM judge, human review) and which observed failure it targets. Flag evals not tied to any observed failure, and observed failures with no eval.
4. LLM judges: for each, is there a set of human-labelled examples and a measured agreement rate? If not, the judge is uncalibrated.
5. Check whether evals run automatically (CI or a single command) and whether results are stored for before/after comparison.

Best approach to compare against:
- Evals are derived from error analysis of real traces, not invented criteria.
- Use code checks wherever the property is deterministic (schema, required fields, tool-call arguments). Use LLM judges only for open-ended properties, with narrow, clearly defined criteria.
- A starting reference set of about 50 to 60 examples, expanded with every production failure.
- Every LLM judge is calibrated against human labels, and agreement is reported.

Report gaps in priority order. Then, with my go-ahead, do only what is missing:
- Add tracing fields that are absent.
- If there is no reference dataset, draft one from existing logs and test cases and mark every example "needs human review". Do not invent expected outputs you cannot justify from the code or docs; ask me instead.
- Add code-check evals for deterministic properties first.
- For each LLM judge, create a labelling file for me to fill in so agreement can be measured.
```

## Q5 · Debugging wrong RAG answers

Separate retrieval from generation, measure recall and precision, decide which one your product cannot afford to get wrong, and apply the cheapest fix first.

- **Level 1, isolate the stage.** RAG has two stages. Look at the chunks actually passed to the model: if a person could answer from them, retrieval worked and generation is the problem. If not, the evidence never reached the model.
- **Level 2, the metrics.** Context recall asks whether all the needed evidence was retrieved. Context precision asks how much of what was retrieved is relevant. Low recall means missing chunks; low precision means noise that distracts the model. They pull against each other: fetching more chunks raises recall and can lower precision.
- **Level 3, judgment.** Which metric matters depends on the product. Where missing one key passage is costly (legal research), favour recall: check filters, fetch more candidates, then try query expansion or hybrid search. Where noise causes wrong answers (a specific policy question), favour precision: tighten filters and add reranking. Fix the simplest thing first, re-run evals, and confirm nothing else got worse. A filter fix is small; re-chunking means re-indexing everything. Do not adopt agentic, graph or corrective RAG before diagnosing.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: retrieval quality.

Applies only if this project has a retrieval/RAG pipeline. If it does not, say so and stop.

Audit:
1. Map the pipeline with file paths: ingestion, chunking, embedding model, index, query construction, filters, top-k, reranking, and how chunks are placed in the prompt.
2. Take the failing eval cases (or, if none exist, 10 to 20 realistic questions whose answers are known to be in the knowledge base). For each, log the retrieved chunks and classify the failure:
   - Retrieval failure: the chunks do not contain enough to answer.
   - Generation failure: the chunks contain the answer but the output is wrong.
3. Compute or estimate context recall and context precision on that set.
4. From the requirements, decide which matters more for this product: missing evidence (recall) or noisy context (precision). State the reasoning.

Best approach to compare against, in order of cost:
- Cheapest first: over-restrictive or wrong filters, top-k too low or too high, query construction bugs.
- Next: reranking for precision; query expansion or hybrid search for recall.
- Most expensive, last: chunking changes or a new embedding model, both of which require re-indexing.
- Change one thing at a time, re-run the evals, and confirm the other metric did not get worse.
- No architecture change (agentic, graph or corrective RAG) unless the diagnosis shows the simpler fixes cannot address the failure.

Report the failure breakdown with two or three concrete examples per category, the two metrics, and a ranked list of fixes starting with the cheapest. Implement only the first fix after my go-ahead, then show before and after eval results.
```

## Q6 · Skill versus subagent

Use a skill to give an agent knowledge it loads on demand; use a subagent when a task needs its own context or can run on a cheaper model, and only when the saving outweighs the coordination cost.

- **Level 1, definitions.** A skill supplies reusable instructions, knowledge and sometimes scripts to an existing agent. A subagent runs a delegated task separately and reports back. A skill teaches how to produce a financial report; a subagent goes off and researches the figures.
- **Level 2, the mechanisms.** Skills work by progressive disclosure: the agent sees only a name and description until it needs the detail, so the context stays small. Subagents work by context isolation: each has its own context window, spends it on intermediate work (dozens of searches, hundreds of pages) and returns a short result to the main agent.
- **Level 3, judgment.** A subagent can use a different model from the main agent, so bounded jobs like finding documents or extracting figures can run on a smaller model while planning stays on a stronger one. Subagents add model calls, coordination and handoffs where detail gets lost, so more of them is not automatically cheaper. Skills and subagents combine: a research subagent can load a skill for the approved method, which often beats creating another agent per speciality.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: skills versus subagents, and context budget.

Audit:
1. Measure what every agent carries in context before the user says anything: system prompt size, number and size of tool definitions, and any always-loaded instructions or reference text. Flag instruction blocks that are only relevant to some requests.
2. List every skill (or equivalent on-demand instruction file): its description, when it loads, and whether the description is specific enough for the agent to pick it correctly.
3. List every subagent: its task, model, tools, what it receives from the parent and what it returns. Flag subagents that return raw intermediate results instead of a compact summary, and handoffs where needed detail is dropped.
4. From traces, find tasks where the main agent's context fills with intermediate work (long searches, large file reads, many tool results).
5. For each subagent, check whether its task is bounded enough for a smaller model and what the evals say about quality there.

Best approach to compare against:
- Instructions needed only sometimes belong in a skill loaded on demand, not in the always-on prompt.
- A subagent is justified when a task generates heavy intermediate context, can run in parallel, or can run on a cheaper model. Otherwise a skill on the existing agent is simpler.
- Subagents return a compact, structured result. The handoff in both directions is explicit about what must be preserved.
- Each extra subagent adds calls and coordination. It must pay for itself in quality, cost or latency on the evals.
- A subagent can itself use skills; prefer that to adding one more specialised agent.

Report a table: component, current form (inline prompt / skill / subagent), problem observed with evidence, recommended form. Recommend converting anything only where traces or evals show context bloat, lost detail or unnecessary cost. Wait for my go-ahead before changing anything.
```

## Q7 · Reducing latency

Find where the time goes before changing anything, fix that bottleneck, and confirm with evals that the faster version still does the job.

- **Level 1, the usual fixes.** A smaller model, quantization, running operations in parallel. All reasonable, but offered before knowing what is slow.
- **Level 2, find the bottleneck.** Read the traces and split the total time across the model, retrieval, tool calls and external APIs. If a slow API takes half the time, a smaller model will not help. Then check the sequence: are all the model calls needed, can independent steps run concurrently, can a call be replaced by plain code? Re-run product evals after any change; faster with missing information is not an improvement.
- **Level 3, judgment.** Model latency has two parts. Time to first token rises with large inputs, prompt processing and queueing; reduce input or use prompt caching. Tokens per second governs how fast the rest arrives; a faster or smaller model, shorter constrained output, or lower reasoning effort helps there. Actual and perceived latency also differ: streaming lets the user start reading in a couple of seconds even if the full answer takes much longer.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: latency.

First check the requirements for a latency target. If there is none and no evidence users are affected, report current numbers, ask me for a target, and stop.

Audit:
1. Confirm per-step timing exists in traces: each model call (time to first token, total time, input and output tokens), each retrieval, each tool call and external API call. If it does not, adding that instrumentation is the only change to propose this session.
2. For the slowest representative requests, produce a time breakdown by step and name the single largest contributor.
3. Review the call sequence: which model calls are sequential but independent, which could be replaced by deterministic code, and which are redundant.
4. For model calls, separate time to first token from generation speed. Note oversized inputs, missing prompt caching, unnecessarily long outputs and reasoning settings.
5. Check whether responses are streamed to the user.

Best approach to compare against:
- Fix the measured bottleneck, not the assumed one. If an external API dominates, look at caching, batching, timeouts or parallel calls there before touching the model.
- High time to first token: reduce input size, use prompt caching with a stable prefix.
- Low tokens per second or long outputs: constrain output length and format, lower reasoning effort where supported, or test a faster model on that step.
- Independent steps run concurrently; steps that need no model become code.
- Stream output so perceived latency drops even when total time does not.
- After every change, re-run the product evals. A faster answer that fails evals is a regression.

Report the breakdown and a ranked list of fixes with expected saving per fix. Implement one fix at a time after my go-ahead, and show latency and eval results before and after.
```

## Q8 · Single agent versus multi-agent

Stay with one agent until it measurably breaks or the work truly needs to run in parallel; when you do split, use an orchestrator with subagents.

- **Level 1, definitions.** A single agent reasons, uses tools and completes several steps. A multi-agent system has agents coordinating toward a shared goal, exchanging information and shared context so that one agent's decisions shape what the others do. Several separate agents that only read and write the same database are multiple agents, not a multi-agent system.
- **Level 2, real necessity.** Two reasons justify the move: the work must run in parallel (researching ten companies at once), or evals show a single agent is overloaded by too many tools or distinct kinds of work. Neither proves multi-agent will perform better; they are the conditions for considering it.
- **Level 3, judgment.** Multi-agent systems bring shared context, disagreements, failure handling and the question of who controls the workflow, so they are an optimisation, not a starting point. Two patterns exist: hierarchical (an orchestrator directing subagents), which is the common one, and peer-to-peer, which is rare because it costs more and is harder to coordinate. Agents are not microservices: each has its own context and makes its own decisions, which adds non-determinism.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: single agent versus multi-agent architecture.

Audit:
1. Describe the current architecture precisely: how many agents, who calls whom, what context each has, and who controls the workflow. State whether it is a single agent, an orchestrator with subagents, peer-to-peer agents, or separate agents that only share storage.
2. For every agent beyond the first, find the reason it exists. Classify each as: needed for parallel work, needed because a single agent was shown to be overloaded, or no recorded evidence.
3. For each agent, count tools and distinct job types. From evals and traces, look for signs of overload: wrong tool selection, forgotten instructions, tasks abandoned midway.
4. Inspect every agent-to-agent handoff: what is passed, what is lost, what happens when a subagent fails, times out or returns something unexpected, and whether two agents can act on conflicting information.
5. Estimate the cost and latency overhead of coordination per request.

Best approach to compare against:
- One agent is the default. Add agents only for real parallelism or measured overload.
- When more than one agent is justified, use the hierarchical pattern: one orchestrator owns the workflow and the final answer; subagents do bounded tasks and report back.
- Avoid peer-to-peer agent conversations unless there is a specific, tested reason.
- Every handoff has a defined input and output, and every subagent failure has a defined fallback.
- Do not split by team-style roles the way services are split. Split only where context isolation, parallelism or a cheaper model pays off on the evals.

Report the architecture as it is, then per agent: keep, merge into another agent, or convert to a skill or tool, with evidence. If the project is single-agent and evals pass, the correct finding is "no change needed". Recommend splitting a single agent only if the overload evidence exists. Wait for my go-ahead before changing anything.
```

## Q9 · Securing the agent

Enforce permissions in application code, treat everything the agent reads as untrusted, and design so that a manipulated model still cannot complete a harmful action; then test that with simulated attacks.

- **Level 1, access control.** Apply least privilege. Authorise every request as the actual user, not as the agent's service account: the agent being able to read a record does not mean the person asking may see it. Enforce this in the application, never in the system prompt.
- **Level 2, prompt injection.** Access control is not enough, because content the agent is allowed to read (a web page, an email, a document) can contain instructions written to manipulate it. Keep trusted instructions separate from untrusted content the agent fetches.
- **Level 3, judgment.** Assume the model will sometimes be manipulated and make the attack fail anyway by enforcing security outside the LLM. Reading a confidential report and sending email are separate permissions; neither grants sending that report to an outside address. Before a sensitive tool call runs, independently check the user, the data, the action and the destination. Then test the implementation with security evals and red teaming. The enforcement layer is the final authority.

```text
Read AGENT_REVIEW.md and follow its Review rules.

Topic: agent security. This is a defensive review of our own system. Any attack simulation runs only against a local or test environment with test data, never production or real accounts.

Audit:
1. Inventory every tool and data source the agent can reach. For each: what it can read, what it can write or send, whose credentials it uses, and whether the action leaves the system (email, messages, HTTP requests, file uploads).
2. Authorisation: for each tool call, is the permission check done in application code using the identity of the end user who made the request, or does the agent act with a broad service account? Flag any rule that exists only as text in a prompt.
3. Least privilege: list credentials, scopes and tools that are broader than the feature needs.
4. Untrusted input: list every place where external content enters the model's context (web pages, emails, documents, tool results, user uploads, other agents' output). Check whether it is clearly separated from system instructions and whether anything treats it as instructions.
5. Risky combinations: find every path where one request can both read sensitive data and send data outside. Check for a code-level gate before the outbound action that validates user, data, action and destination, and for human approval on irreversible or external actions.
6. Check secrets handling: keys in code, prompts, logs or traces.
7. Check whether any security evals or injection test cases exist.

Best approach to compare against:
- Permissions are enforced in code outside the model, per end user, per tool call. The system prompt is never a security control.
- Read access and send access are separate permissions. Sending sensitive data to an external destination requires its own explicit check: an allow-list of destinations, data classification, or human approval.
- All fetched or user-supplied content is data, not instructions, and is marked as such in the prompt.
- The design assumes the model can be manipulated. A successful injection must still be stopped by the enforcement layer.
- Security is tested: a set of security eval cases simulates injection through each untrusted input channel and asserts that the blocked action did not happen.

Report findings ranked by severity (what an attacker could achieve, through which path), each with file references. Rank fixes: code-level authorisation and outbound gates first, least-privilege reductions second, prompt-level separation third. After my go-ahead, implement the top fix and add security eval cases that prove it holds. Do not weaken or remove any existing check.
```

## Run order and what to skip

Run evals and security first, because every other review needs evals to justify a change and security gaps are the costliest to leave open.

| Order | Prompt | Run it if | Why at this point |
| --- | --- | --- | --- |
| 1 | Prompt 0 · Baseline | Always | Creates the map and rules the others read |
| 2 | Q4 · Evals | Always | Without evals no other review can prove a change is needed |
| 3 | Q9 · Security | The agent touches private data or can act externally | Highest-consequence gaps |
| 4 | Q8 · Single vs multi-agent | Always | Settles the architecture before tuning parts of it |
| 5 | Q6 · Skill vs subagent | You use skills, subagents or large system prompts | Depends on the architecture decision |
| 6 | Q1 · Model choice | Always | Needs the eval set to compare models |
| 7 | Q7 · Latency | You have a latency target or slow responses | Needs tracing from Q4 |
| 8 | Q5 · RAG debugging | You have a retrieval pipeline | Needs failing eval cases |
| 9 | Q3 · Long context | You send large documents or long histories | Often surfaces during Q7 |
| 10 | Q2 · RAG vs fine-tuning | A failure keeps repeating, or a simple step costs too much | Last, since fine-tuning is the last resort |

One session per prompt keeps each audit focused. After each one, check the Review log in `AGENT_REVIEW.md` so decisions carry into the next session.

Some terms in the source transcript were mis-captioned; this doc reads "lease privilege" as least privilege and "document prefix table" as a stable document prefix.
