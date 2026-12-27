import { ArrowLeft, ArrowRight, Check, CornerDownRight, Network, Plus, Waypoints, X } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { fromTeamPlan, toTeamPlan } from "../api/adapt";
import { createTeam, updateTeamPlan } from "../api/writes";
import { EmptyState } from "../components/Common";
import { Button, IconButton } from "../components/ui/Button";
import { Field, Select, Switch, Textarea, TextInput } from "../components/ui/Fields";
import { ApiError, client, errorMessage, unwrap } from "../lib/api";
import { AFTER_STAGE, LEAVES_MAX, MIN_STAGES, STAGE_NAME_MAX } from "../lib/flows";
import { cn, pluralize } from "../lib/format";
import { canMove, isLoose, LEVEL_LABEL, move, outline, placesOf, type Place } from "../lib/hierarchy";
import { href } from "../lib/route";
import { POLICY_HELP, POLICY_LABEL } from "../lib/selectors";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type {
  Agent,
  ApprovalPolicy,
  Approver,
  Integration,
  IntegrationKind,
  ProposedAgent,
  ProposedFlow,
  ProposedStage,
  TeamPlan,
} from "../types";

/** The server's limits (`modules/teams/schemas.py`). */
const MAX_STEPS = 6;
const JOB_MAX = 1000;
const NAME_MAX = 60;
const STEP_TITLE_MAX = 60;
const STEP_TEXT_MAX = 600;

/** What agents can work in (`USABLE` in the API's `runtime/designer.py`). */
const USABLE: IntegrationKind[] = ["gmail", "sheets", "excel", "tally", "folders"];

type Loaded = { state: "loading" } | { state: "failed"; message: string; missing: boolean } | { state: "ready"; plan: TeamPlan };

async function fetchPlan(planId: string): Promise<Loaded> {
  try {
    const plan = await unwrap(client.GET("/api/v1/team-plans/{plan_id}", { params: { path: { plan_id: planId } } }));
    return { state: "ready", plan: toTeamPlan(plan) };
  } catch (failure) {
    return { state: "failed", message: errorMessage(failure), missing: failure instanceof ApiError && failure.status === 404 };
  }
}

/** What keeps a team from being saved, as a sentence. The server checks the same. */
function problemIn(agents: ProposedAgent[]): string | null {
  const names = agents.map((agent) => agent.name.trim().toLowerCase());
  for (const agent of agents) {
    const name = agent.name.trim();
    if (name.length < 2) return "Give every agent a name of at least 2 characters.";
    if (names.filter((other) => other === name.toLowerCase()).length > 1)
      return `Two agents are called ${name}. Give each agent its own name.`;
    if (!agent.department.trim()) return `Choose a department for ${name}.`;
    if (!agent.job.trim()) return `Describe what ${name} is for.`;
    if (agent.steps.length === 0) return `Give ${name} at least one step.`;
    if (agent.steps.some((step) => step.title.trim().length < 2)) return `Give every step of ${name} a title.`;
  }
  return null;
}

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** The stages of the flow that will be made: those whose agent is not left out. None when that is too few for a flow. */
function stagesLeft(flow: ProposedFlow | undefined, agents: ProposedAgent[]): ProposedStage[] {
  if (!flow?.include) return [];
  const left = flow.stages.filter((stage) => agents.some((agent) => agent.include && same(agent.name, stage.agent)));
  return left.length >= MIN_STAGES ? left : [];
}

/** What keeps the flow from being made, as a sentence. The server checks the same. */
function flowProblem(flow: ProposedFlow | undefined): string | null {
  if (!flow?.include) return null;
  if (!flow.name.trim()) return "Give the flow a name.";
  const names = flow.stages.map((stage) => stage.name.trim().toLowerCase());
  for (const [index, stage] of flow.stages.entries()) {
    if (!names[index]) return "Give every stage of the flow a name.";
    if (names.indexOf(names[index]) !== index) return `Two stages are called ${stage.name.trim()}. Give each one its own name.`;
    if (!stage.leaves.trim()) return `Say what must be there when “${stage.name.trim()}” is done.`;
  }
  return null;
}
const keyOf = (index: number) => `new-${index + 1}`;

/**
 * The company's chart with this team in it, as the server will save it (`_chart` in `modules/teams/service.py`).
 * `problem`: what keeps it from being so. An agent that reports to one that is left out works alone.
 */
function chartOf(team: ProposedAgent[], company: Agent[]): { places: Place[]; problem: string | null } {
  let places: Place[] = [
    ...placesOf(company),
    ...team.flatMap((agent, index): Place[] =>
      agent.include
        ? [
            {
              key: keyOf(index),
              level: agent.level,
              bossKey: null,
              newAgent: { name: agent.name.trim(), departmentId: "", description: "" },
            },
          ]
        : [],
    ),
  ];
  let problem: string | null = null;
  team.forEach((agent, index) => {
    const to = agent.reportsTo;
    if (!agent.include || !to) return;
    const boss = team.findIndex((other) => same(other.name, to));
    if (boss >= 0 && !team[boss]?.include) return;
    const key = boss >= 0 ? keyOf(boss) : company.find((other) => same(other.name, to))?.id;
    if (!key) problem ??= `${agent.name} reports to ${to}, which is neither in this team nor an agent of the company.`;
    else if (!canMove(places, keyOf(index), key))
      problem ??= `${agent.name} cannot report to ${to}: a hierarchy has three levels at most, and no circles.`;
    else places = move(places, keyOf(index), key);
  });
  return { places, problem };
}

/** Who will report to whom once the team is created. */
function Chart({ places, company, starts }: { places: Place[]; company: Agent[]; starts: boolean }) {
  // Only the branches that this team is part of: the rest of the company's chart does not change.
  const lines = outline(places);
  const tops: { place: Place; depth: number }[][] = [];
  for (const line of lines) {
    if (line.depth === 0) tops.push([line]);
    else tops.at(-1)?.push(line);
  }
  const shown = tops.filter((branch) => branch.some(({ place }) => place.newAgent)).flat();
  const alone = places.filter((place) => place.newAgent && isLoose(places, place)).map((place) => place.newAgent?.name);
  return (
    <section aria-label="Who reports to whom" className="mt-8 rounded-2xl border border-line bg-surface p-5 shadow-card">
      <h2 className="flex items-center gap-2 text-heading">
        <Network className="size-4 text-ink-2" aria-hidden="true" />
        Who reports to whom
      </h2>
      <p className="mt-1 max-w-[65ch] text-caption text-ink-2">
        A lead or manager splits a task among the agents below it, checks their reports and gives you one result.
        {starts && " Creating this team switches the agent hierarchy on."}
      </p>
      <ul className="mt-4 space-y-2">
        {shown.map(({ place, depth }) => (
          <li key={place.key} className="flex min-w-0 items-center gap-2 text-body" style={{ paddingInlineStart: `${depth * 1.5}rem` }}>
            {depth > 0 && <CornerDownRight className="size-4 shrink-0 text-ink-3" aria-hidden="true" />}
            <span className="truncate text-ink">{place.newAgent?.name ?? company.find((agent) => agent.id === place.key)?.name}</span>
            <span className="shrink-0 text-caption text-ink-2">
              {LEVEL_LABEL[place.level]}
              {!place.newAgent && ", already in the company"}
            </span>
          </li>
        ))}
      </ul>
      {alone.length > 0 && <p className="mt-3 text-caption text-ink-2">Works alone: {alone.join(", ")}</p>}
    </section>
  );
}

interface FlowCardProps {
  flow: ProposedFlow;
  agents: ProposedAgent[];
  onChange: (change: Partial<ProposedFlow>) => void;
}

/** The way of a task through the proposed agents, as a person changes it before it is made. */
function FlowCard({ flow, agents, onChange }: FlowCardProps) {
  const left = stagesLeft(flow, agents);
  const stage = (index: number, change: Partial<ProposedStage>) =>
    onChange({ stages: flow.stages.map((one, i) => (i === index ? { ...one, ...change } : one)) });
  return (
    <section
      aria-label="The flow"
      className={cn("mt-8 rounded-2xl border bg-surface shadow-card", flow.include ? "border-line" : "border-dashed border-line-2")}
    >
      <div className="flex items-center justify-between gap-4 border-b border-line px-5 py-3">
        <h2 className={cn("flex min-w-0 items-center gap-2 text-heading", !flow.include && "text-ink-3")}>
          <Waypoints className="size-4 shrink-0 text-ink-2" aria-hidden="true" />
          <span className="truncate">{flow.name.trim() || "Flow without a name"}</span>
        </h2>
        <label className="flex shrink-0 items-center gap-2 text-caption text-ink-2">
          {flow.include ? "Will be made" : "Left out"}
          <Switch checked={flow.include} onChange={(include) => onChange({ include })} label="Make the flow" />
        </label>
      </div>
      <div className="p-5">
        <p className="max-w-[65ch] text-caption text-ink-2">
          {!flow.include
            ? "Each agent passes its work on as it says below, or reports back."
            : left.length === 0
              ? `A flow has at least ${MIN_STAGES} stages, and too few of its agents are left. Only the agents will be created.`
              : "A flow takes one task through several agents, stage by stage. You give the task to the flow. The order, checks and what starts it can be changed later under Agents, Flows."}
        </p>
        {flow.include && (
          <>
            <Field label="Name of the flow" className="mt-5">
              {(id) => (
                <TextInput id={id} value={flow.name} maxLength={STAGE_NAME_MAX} onChange={(e) => onChange({ name: e.target.value })} />
              )}
            </Field>
            <ol className="mt-5 space-y-5">
              {flow.stages.map((one, index) => {
                const gone = !agents.some((agent) => agent.include && same(agent.name, one.agent));
                return (
                  <li key={index} aria-label={`Stage ${index + 1}`} className="flex items-start gap-3">
                    <span className="tnum mt-7 w-4 shrink-0 text-end text-caption text-ink-3">{index + 1}</span>
                    <div className={cn("grid min-w-0 flex-1 gap-3 sm:grid-cols-2", gone && "opacity-60")}>
                      <Field label="Stage">
                        {(id) => (
                          <TextInput
                            id={id}
                            value={one.name}
                            maxLength={STAGE_NAME_MAX}
                            onChange={(e) => stage(index, { name: e.target.value })}
                          />
                        )}
                      </Field>
                      <Field label="Who does it" hint={gone ? "This agent is left out, so the stage is left out too." : undefined}>
                        {(id) => (
                          <Select
                            id={id}
                            value={agents.find((agent) => same(agent.name, one.agent))?.name ?? one.agent}
                            onChange={(e) => stage(index, { agent: e.target.value })}
                          >
                            {agents
                              .filter((agent) => agent.name.trim() && (agent.include || same(agent.name, one.agent)))
                              .map((agent) => (
                                <option key={agent.name} value={agent.name}>
                                  {agent.name}
                                </option>
                              ))}
                          </Select>
                        )}
                      </Field>
                      <Field label="What must be there when it is done" className="sm:col-span-2">
                        {(id) => (
                          <Textarea
                            id={id}
                            rows={2}
                            className="min-h-14"
                            value={one.leaves}
                            maxLength={LEAVES_MAX}
                            onChange={(e) => stage(index, { leaves: e.target.value })}
                          />
                        )}
                      </Field>
                      <Field label="Then" className="sm:col-span-2">
                        {(id) => (
                          <Select
                            id={id}
                            value={one.looks ?? ""}
                            onChange={(e) => stage(index, { looks: (e.target.value || undefined) as Approver | undefined })}
                          >
                            {AFTER_STAGE.map((choice) => (
                              <option key={choice.value} value={choice.value}>
                                {choice.value === "" && index === flow.stages.length - 1 ? "The task is finished" : choice.label}
                              </option>
                            ))}
                          </Select>
                        )}
                      </Field>
                    </div>
                  </li>
                );
              })}
            </ol>
          </>
        )}
      </div>
    </section>
  );
}

interface AgentCardProps {
  agent: ProposedAgent;
  /** The name of the flow that it has a stage in, when that flow will be made. */
  flow?: string;
  /** The other agents of the team it could pass its work to. */
  others: string[];
  /** The company's own agents it could report to. */
  company: string[];
  departments: string[];
  connections: Integration[];
  onChange: (change: Partial<ProposedAgent>) => void;
}

/** One proposed agent, as a person changes it before it is created. */
function AgentCard({ agent, flow, others, company, departments, connections, onChange }: AgentCardProps) {
  const listId = useId();
  const name = agent.name.trim() || "this agent";
  const step = (index: number, change: Partial<ProposedAgent["steps"][number]>) =>
    onChange({ steps: agent.steps.map((s, i) => (i === index ? { ...s, ...change } : s)) });

  return (
    <li className={cn("rounded-2xl border bg-surface shadow-card", agent.include ? "border-line" : "border-dashed border-line-2")}>
      <div className="flex items-center justify-between gap-4 border-b border-line px-5 py-3">
        <h2 className={cn("min-w-0 truncate text-heading", !agent.include && "text-ink-3")}>
          {agent.name.trim() || "Agent without a name"}
        </h2>
        <label className="flex shrink-0 items-center gap-2 text-caption text-ink-2">
          {agent.include ? "Will be created" : "Left out"}
          <Switch checked={agent.include} onChange={(include) => onChange({ include })} label={`Create ${name}`} />
        </label>
      </div>

      {agent.include && (
        <div className="space-y-6 p-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name">
              {(id) => <TextInput id={id} value={agent.name} maxLength={NAME_MAX} onChange={(e) => onChange({ name: e.target.value })} />}
            </Field>
            <Field
              label="Department"
              hint={departments.includes(agent.department.trim()) ? undefined : "New: it is added when the agents are created."}
            >
              {(id) => (
                <>
                  <TextInput
                    id={id}
                    list={listId}
                    value={agent.department}
                    maxLength={60}
                    onChange={(e) => onChange({ department: e.target.value })}
                  />
                  <datalist id={listId}>
                    {departments.map((department) => (
                      <option key={department} value={department} />
                    ))}
                  </datalist>
                </>
              )}
            </Field>
          </div>

          <Field label="What it is for" hint={`The agent is told this with every task. ${agent.job.length} of ${JOB_MAX} characters.`}>
            {(id) => (
              <Textarea id={id} rows={5} value={agent.job} maxLength={JOB_MAX} onChange={(e) => onChange({ job: e.target.value })} />
            )}
          </Field>

          <fieldset className="min-w-0">
            <legend className="text-label text-ink">Steps</legend>
            <p className="mt-1 text-caption text-ink-2">What it does for each task, in this order.</p>
            <ol className="mt-3 space-y-3">
              {agent.steps.map((s, index) => (
                <li key={index} className="flex items-start gap-3">
                  <span className="tnum mt-2 w-4 shrink-0 text-end text-caption text-ink-3">{index + 1}</span>
                  <div className="min-w-0 flex-1 space-y-2">
                    <TextInput
                      aria-label={`Step ${index + 1} of ${name}`}
                      value={s.title}
                      maxLength={STEP_TITLE_MAX}
                      placeholder="Check the invoice against the order"
                      onChange={(e) => step(index, { title: e.target.value })}
                    />
                    <Textarea
                      aria-label={`What ${name} does at step ${index + 1}`}
                      rows={2}
                      className="min-h-14"
                      value={s.instruction}
                      maxLength={STEP_TEXT_MAX}
                      onChange={(e) => step(index, { instruction: e.target.value })}
                    />
                  </div>
                  {agent.steps.length > 1 && (
                    <IconButton
                      label={`Remove step ${index + 1} of ${name}`}
                      onClick={() => onChange({ steps: agent.steps.filter((_, i) => i !== index) })}
                    >
                      <X className="size-4" />
                    </IconButton>
                  )}
                </li>
              ))}
            </ol>
            {agent.steps.length < MAX_STEPS && (
              <Button
                size="sm"
                className="ms-7 mt-3"
                icon={<Plus className="size-3.5" />}
                aria-label={`Add a step to ${name}`}
                onClick={() => onChange({ steps: [...agent.steps, { title: "", instruction: "" }] })}
              >
                Add a step
              </Button>
            )}
          </fieldset>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label="When it is done"
              hint={flow === undefined ? undefined : "A task that is given to this agent alone ends with its report."}
            >
              {(id) =>
                flow === undefined ? (
                  <Select id={id} value={agent.passesTo ?? ""} onChange={(e) => onChange({ passesTo: e.target.value || undefined })}>
                    <option value="">Report back to whoever started the task</option>
                    {others.map((other) => (
                      <option key={other} value={other}>
                        Pass the task to {other}
                      </option>
                    ))}
                  </Select>
                ) : (
                  // The hand-off it would have is not made: the flow would leave it out anyway.
                  <Select id={id} disabled value="flow">
                    <option value="flow">The flow {flow} says who is next</option>
                  </Select>
                )
              }
            </Field>
            <Field
              label="Reports to"
              hint={agent.reportsTo ? "Its lead gives it parts of a task and checks what it hands back." : undefined}
            >
              {(id) => (
                <Select id={id} value={agent.reportsTo ?? ""} onChange={(e) => onChange({ reportsTo: e.target.value || undefined })}>
                  <option value="">Nobody</option>
                  {/* What the designer wrote may differ in capitals, or name an agent that is gone: it is still shown. */}
                  {agent.reportsTo && ![...others, ...company].includes(agent.reportsTo) && (
                    <option value={agent.reportsTo}>{agent.reportsTo}</option>
                  )}
                  <optgroup label="In this team">
                    {others.map((other) => (
                      <option key={other} value={other}>
                        {other}
                      </option>
                    ))}
                  </optgroup>
                  {company.length > 0 && (
                    <optgroup label="Already in the company">
                      {company.map((other) => (
                        <option key={other} value={other}>
                          {other}
                        </option>
                      ))}
                    </optgroup>
                  )}
                </Select>
              )}
            </Field>
            <Field label="Approvals" hint={POLICY_HELP[agent.approval]}>
              {(id) => (
                <Select id={id} value={agent.approval} onChange={(e) => onChange({ approval: e.target.value as ApprovalPolicy })}>
                  {(Object.keys(POLICY_LABEL) as ApprovalPolicy[]).map((policy) => (
                    <option key={policy} value={policy}>
                      {POLICY_LABEL[policy]}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>

          {connections.length > 0 && (
            <fieldset className="min-w-0">
              <legend className="text-label text-ink">Connections it may use</legend>
              <div className="mt-2 flex flex-wrap gap-x-5 gap-y-2">
                {connections.map((connection) => {
                  const checked = agent.connections.includes(connection.kind);
                  return (
                    <label key={connection.id} className="flex items-center gap-2 text-body text-ink">
                      <input
                        type="checkbox"
                        className="size-4 accent-(--color-accent)"
                        checked={checked}
                        onChange={() =>
                          onChange({
                            connections: checked
                              ? agent.connections.filter((kind) => kind !== connection.kind)
                              : [...agent.connections, connection.kind],
                          })
                        }
                      />
                      {connection.name}
                      {connection.status === "not_connected" && <span className="text-caption text-ink-3">not connected yet</span>}
                    </label>
                  );
                })}
              </div>
            </fieldset>
          )}
        </div>
      )}
    </li>
  );
}

/** What the designer understood, took for granted and still wants to know. A person reads it; they change the agents. */
function Understood({ plan }: { plan: TeamPlan }) {
  if (!plan.summary && plan.assumptions.length === 0 && plan.questions.length === 0) return null;
  const list = (title: string, items: string[]) =>
    items.length > 0 && (
      <div>
        <h3 className="text-label text-ink">{title}</h3>
        <ul className="mt-2 list-disc space-y-1 ps-5 text-body text-ink-2">
          {items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
    );
  return (
    <section aria-label="What the team designer understood" className="max-w-[65ch] space-y-5">
      {plan.summary && <p className="text-body text-ink">{plan.summary}</p>}
      {list("It assumed", plan.assumptions)}
      {list("It still wants to know", plan.questions)}
    </section>
  );
}

/**
 * A team of agents that the team designer proposed in a chat: a person reads it, changes what does not
 * fit and creates the agents. Until then nothing of it exists.
 */
export function TeamPlanPage({ planId }: { planId: string | null }) {
  const canEdit = useCan("agents.edit");
  const departments = useStore((s) => s.company.departments);
  const integrations = useStore((s) => s.integrations);
  const company = useStore((s) => s.agents);
  const hierarchy = useStore((s) => s.settings.hierarchy);
  const toast = useStore((s) => s.toast);
  const reloadCompany = useStore((s) => s.reload);
  const [data, setData] = useState<Loaded>({ state: "loading" });
  /** A person's changes that are not saved, and the version of the plan they were made to. */
  const [edit, setEdit] = useState<{ base: number; agents: ProposedAgent[]; flow?: ProposedFlow } | null>(null);
  const [busy, setBusy] = useState<"saving" | "creating" | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  // The designer proposed again in the chat, or someone else changed the plan: read it again.
  const changedElsewhere = useStore((s) => s.teamPlanChanges);

  useEffect(() => {
    if (!planId || !canEdit) return;
    let stale = false;
    void fetchPlan(planId).then((result) => {
      if (!stale) setData(result);
    });
    return () => {
      stale = true;
    };
  }, [planId, canEdit, version, changedElsewhere]);

  const back = (plan?: TeamPlan) => (
    <a
      href={href(plan?.chatId ? `/chat/${plan.chatId}` : "/agents")}
      className="inline-flex items-center gap-1.5 text-caption text-ink-2 hover:text-ink"
    >
      <ArrowLeft className="size-3.5" />
      {plan?.chatId ? "Back to the chat" : "All agents"}
    </a>
  );

  const frame = (children: React.ReactNode) => (
    <div className="min-h-full bg-paper">
      <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6">{children}</div>
    </div>
  );

  if (!canEdit) {
    return frame(
      <EmptyState title="Only admins and owners can open a proposed team" body="Ask one of them to review it and create the agents." />,
    );
  }
  if (!planId || (data.state === "failed" && data.missing)) {
    return frame(
      <EmptyState
        title="This proposed team no longer exists"
        body="Ask the team designer for a new one in a chat."
        action={
          <a href={href("/chat?to=designer")} className="text-label text-accent hover:underline">
            Ask the team designer
          </a>
        }
      />,
    );
  }
  if (data.state === "loading") {
    return frame(
      <p role="status" className="text-body text-ink-2">
        Loading the proposed team…
      </p>,
    );
  }
  if (data.state === "failed") {
    return frame(
      <div role="alert" className="space-y-3">
        <p className="text-body text-ink-2">We couldn't load the proposed team. {data.message}</p>
        <Button onClick={() => setVersion((v) => v + 1)}>Try again</Button>
      </div>,
    );
  }

  const { plan } = data;

  if (plan.status === "created") {
    return frame(
      <>
        {back(plan)}
        <h1 className="mt-3 text-title">{pluralize(plan.created.length, "agent")} created from this team</h1>
        <p className="mt-1 max-w-[65ch] text-body text-ink-2">
          Each one starts when you give it a task, on the board or in a chat. Open an agent to change its workflow or its connections.
        </p>
        {hierarchy && plan.agents.some((agent) => agent.include && agent.reportsTo) && (
          <a href={href("/agents?view=hierarchy")} className="mt-3 inline-flex items-center gap-1.5 text-label text-accent hover:underline">
            <Network className="size-4" aria-hidden="true" />
            See who reports to whom
          </a>
        )}
        {plan.flowId && plan.flow && (
          <>
            <p className="mt-3 max-w-[65ch] text-body text-ink-2">The flow “{plan.flow.name}” takes a task through them.</p>
            <a href={href("/agents?view=flows")} className="mt-1 inline-flex items-center gap-1.5 text-label text-accent hover:underline">
              <Waypoints className="size-4" aria-hidden="true" />
              Open the flows
            </a>
          </>
        )}
        <ul className="mt-6 space-y-2">
          {plan.created.map((agent) => (
            <li key={agent.agentId}>
              <a
                href={href(`/agents/${agent.agentId}`)}
                className="flex items-center justify-between gap-3 rounded-xl border border-line bg-surface px-4 py-3 text-label shadow-card hover:border-line-2"
              >
                <span className="flex min-w-0 items-center gap-2">
                  <Check className="size-4 shrink-0 text-ok" aria-hidden="true" />
                  <span className="truncate">{agent.name}</span>
                </span>
                <span className="flex shrink-0 items-center gap-1 text-caption text-accent">
                  Open agent <ArrowRight className="size-3.5" />
                </span>
              </a>
            </li>
          ))}
        </ul>
      </>,
    );
  }

  const agents = edit?.agents ?? plan.agents;
  const flow = edit ? edit.flow : plan.flow;
  const stages = stagesLeft(flow, agents);
  const outdated = edit !== null && edit.base !== plan.version;
  const chosen = agents.filter((agent) => agent.include).length;
  const connections = integrations.filter((integration) => USABLE.includes(integration.kind));
  const chart = chartOf(agents, company);
  const arranged = agents.some((agent, index) => agent.include && chart.places.some((p) => p.key === keyOf(index) && p.bossKey));

  const change = (index: number, patch: Partial<ProposedAgent>) => {
    const before = agents[index];
    if (!before) return;
    const next = agents.map((agent, i) => {
      if (i === index) return { ...agent, ...patch };
      // An agent that passes its work to the one that was renamed, or reports to it, follows the new name.
      if (patch.name === undefined) return agent;
      return {
        ...agent,
        passesTo: agent.passesTo === before.name ? patch.name : agent.passesTo,
        reportsTo: agent.reportsTo === before.name ? patch.name : agent.reportsTo,
      };
    });
    const renamed = patch.name;
    const through =
      flow && renamed !== undefined
        ? { ...flow, stages: flow.stages.map((stage) => (same(stage.agent, before.name) ? { ...stage, agent: renamed } : stage)) }
        : flow;
    setEdit({ base: edit?.base ?? plan.version, agents: next, flow: through });
    setError("");
  };

  const changeFlow = (patch: Partial<ProposedFlow>) => {
    if (!flow) return;
    setEdit({ base: edit?.base ?? plan.version, agents, flow: { ...flow, ...patch } });
    setError("");
  };

  const explain = (failure: unknown) => {
    if (failure instanceof ApiError && failure.status === 409) setVersion((v) => v + 1);
    setError(errorMessage(failure));
  };

  /** Saves what was changed. Gives back the plan as it is stored, or null when it was not saved. */
  const save = async (): Promise<TeamPlan | null> => {
    if (!edit) return plan;
    const problem = problemIn(edit.agents.filter((agent) => agent.include)) ?? chart.problem ?? flowProblem(edit.flow);
    if (problem) {
      setError(problem);
      return null;
    }
    try {
      const proposal = fromTeamPlan(plan, edit.agents, edit.flow);
      const saved = toTeamPlan(await updateTeamPlan(plan.id, { version: edit.base, proposal }));
      setData({ state: "ready", plan: saved });
      setEdit(null);
      return saved;
    } catch (failure) {
      explain(failure);
      return null;
    }
  };

  const saveChanges = async () => {
    setBusy("saving");
    if (await save()) toast("Changes saved");
    setBusy(null);
  };

  const create = async () => {
    setBusy("creating");
    const current = await save();
    if (current) {
      try {
        const done = toTeamPlan(await createTeam(current.id, current.version));
        setData({ state: "ready", plan: done });
        toast(`${pluralize(done.created.length, "agent")}${done.flowId ? " and a flow" : ""} created`);
        // The company has new agents, and perhaps new departments.
        reloadCompany();
      } catch (failure) {
        explain(failure);
      }
    }
    setBusy(null);
  };

  return frame(
    <>
      {back(plan)}
      <h1 className="mt-3 text-title">Proposed team</h1>
      <p className="mt-1 max-w-[65ch] text-body text-ink-2">
        The team designer proposed {pluralize(plan.agents.length, "agent")}
        {plan.flow && " and a flow through them"}. Change what does not fit, leave out what you do not want, then create them. Nothing
        exists until you do.
      </p>

      <div className="mt-6">
        <Understood plan={plan} />
      </div>

      {outdated && (
        <div
          role="alert"
          className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warn/30 bg-warn-soft px-4 py-3"
        >
          <p className="text-body text-ink">This proposal was changed while you were editing. Load the newest version to go on.</p>
          <Button
            size="sm"
            onClick={() => {
              setEdit(null);
              setError("");
            }}
          >
            Load the newest version
          </Button>
        </div>
      )}

      {flow && <FlowCard flow={flow} agents={agents} onChange={changeFlow} />}

      {arranged && <Chart places={chart.places} company={company} starts={!hierarchy} />}

      <ul className="mt-8 space-y-4">
        {agents.map((agent, index) => (
          <AgentCard
            key={index}
            agent={agent}
            flow={stages.some((stage) => same(stage.agent, agent.name)) ? flow?.name.trim() : undefined}
            others={agents.filter((other, i) => i !== index && other.include && other.name.trim()).map((other) => other.name)}
            company={company.map((other) => other.name)}
            departments={departments.map((department) => department.name)}
            connections={connections}
            onChange={(patch) => change(index, patch)}
          />
        ))}
      </ul>

      <div className="sticky bottom-0 -mx-4 mt-8 border-t border-line bg-paper/95 px-4 py-3 backdrop-blur sm:-mx-6 sm:px-6">
        {error && (
          <p role="alert" className="mb-2 text-caption text-bad">
            {error}
          </p>
        )}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <p className="me-auto text-caption text-ink-2">
            {chosen === 0 ? "Choose at least one agent to create." : "New agents are switched on and wait for their first task."}
          </p>
          <Button disabled={!edit || outdated || busy !== null} onClick={() => void saveChanges()}>
            Save changes
          </Button>
          <Button variant="primary" disabled={chosen === 0 || outdated || busy !== null} onClick={() => void create()}>
            {busy === "creating" ? "Creating…" : `Create ${pluralize(chosen, "agent")}${stages.length > 0 ? " and the flow" : ""}`}
          </Button>
        </div>
      </div>
    </>,
  );
}
