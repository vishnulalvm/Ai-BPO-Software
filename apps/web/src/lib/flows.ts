/**
 * Flows as the screens show them: where each task is, whom it waits for, and what an edit of a flow does. Pure.
 *
 * A stage's place in the work is on the task (`stages`); how the work in the present one goes is the task's
 * status. What a cell says is worked out here from the two, so it can never disagree with the board.
 */
import type { Agent, Approver, Flow, FlowStage, Integration, IntegrationKind, StageCheck, Task, TaskStage } from "../types";
import { isOpen, needsHelp, needsPerson } from "./selectors";

/** The least and the most stages a flow has. The server checks the same (`modules/flows/schemas.py`). */
export const MIN_STAGES = 2;
export const MAX_STAGES = 10;
export const STAGE_NAME_MAX = 80;
export const LEAVES_MAX = 500;
/** How often a check may send work back before a person decides (`modules/tasks/enums.py`). */
export const MOST_CORRECTIONS = 3;

// Where a task stands

/** The stage the task is in. A task that is over has none, unless it ended in the middle. */
export const stageNow = (task: Task): TaskStage | undefined => task.stages?.find((stage) => stage.state === "current");

/** "Stage 2 of 3: Write to the supplier". Nothing for a task that goes through no flow, or is through it. */
export function stageWords(task: Task): string {
  const here = stageNow(task);
  return here && task.stages ? `Stage ${here.position + 1} of ${task.stages.length}: ${here.name}` : "";
}

/**
 * `waiting`: not its turn yet. `queued`: its turn, not begun. `working`. `you`: a person decides or adds something.
 * `stopped`: an error. `paused`. `done`. `ended`: the task was rejected or cancelled there.
 */
export type CellKind = "waiting" | "queued" | "working" | "you" | "stopped" | "paused" | "done" | "ended";

export interface Cell {
  kind: CellKind;
  /** What the cell says first: "Working", "Waiting for you". */
  words: string;
  /** Under it: what the agent does now, why it stopped, or what the stage left. */
  detail?: string;
  /** When what it says began. */
  since?: string;
  /** The round, from the second one on: the work came back to this stage. */
  round?: number;
}

const OFF = "Waits: the agent is switched off";

/** What one stage of one task says. `agents`: to say why a stage that should have begun has not. */
export function cellOf(task: Task, stage: TaskStage, agents: Agent[]): Cell {
  const round = stage.round > 1 ? stage.round : undefined;
  if (stage.state === "done") return { kind: "done", words: "Done", detail: stage.result, since: stage.finishedAt, round };
  // Its check found something wrong, and that is being corrected.
  if (stage.state === "waiting" && stage.wrong) {
    return { kind: "waiting", words: `Sent it back, ${stage.sentBack} of ${MOST_CORRECTIONS}`, detail: stage.wrong };
  }
  if (stage.state === "waiting") {
    // It was done once, and what it was built on is being corrected.
    return stage.round > 0
      ? { kind: "waiting", words: "To be done again", detail: undefined, round: undefined }
      : { kind: "waiting", words: "Not begun" };
  }
  const step = task.steps.find((one) => one.state === "current" || one.state === "failed");
  switch (task.status) {
    case "running":
      return { kind: "working", words: "Working", detail: step?.doing ?? step?.label, since: stage.startedAt, round };
    case "waiting_approval":
      return { kind: "you", words: "Waiting for a decision", detail: task.output, since: task.updatedAt, round };
    case "failed":
      return needsHelp(task)
        ? { kind: "you", words: "Needs you", detail: task.failure, since: task.updatedAt, round }
        : { kind: "stopped", words: "Stopped", detail: task.failure, since: task.updatedAt, round };
    case "paused":
      return { kind: "paused", words: "Paused", since: task.updatedAt, round };
    case "rejected":
      return { kind: "ended", words: "Rejected", since: task.updatedAt, round };
    case "cancelled":
      return { kind: "ended", words: "Cancelled", since: task.updatedAt, round };
    default: {
      const agent = agents.find((one) => one.id === stage.agentId);
      if (agent && !agent.enabled) return { kind: "queued", words: OFF, since: task.updatedAt, round };
      if (agent?.paused) return { kind: "queued", words: "Waits: the agent is paused", since: task.updatedAt, round };
      return { kind: "queued", words: "In the queue", since: task.updatedAt, round };
    }
  }
}

/** "Checks the work before it. What is wrong goes back to “Check the bill”." Empty for a stage that does not. */
export function checkWords(stage: Pick<FlowStage, "checks">, stages: readonly Pick<FlowStage, "name">[]): string {
  const to = stage.checks && stages[stage.checks.backTo];
  return to ? `Checks the work before it. What is wrong goes back to “${to.name}”.` : "";
}

/** Where a stopped task may be sent once more: its check sent the work back there as often as an agent may. */
export function onceMoreTo(task: Task): TaskStage | undefined {
  const check = task.stopped === "rounds" ? stageNow(task) : undefined;
  if (!check?.wrong || check.sentBack < MOST_CORRECTIONS) return undefined;
  return task.stages?.find((stage) => stage.position === check.checks?.backTo);
}

/** How long something goes on: "less than a minute", "4 min", "2 h 10 min", "3 days". */
export function lasting(since: string, now: number): string {
  const minutes = Math.floor((now - Date.parse(since)) / 60_000);
  if (!Number.isFinite(minutes) || minutes < 1) return "less than a minute";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 day" : `${days} days`;
}

/** What waits for a person comes first, then what stopped, what works, and what waits its turn. */
const rank = (task: Task) => (needsPerson(task) ? 0 : task.status === "failed" ? 1 : task.status === "running" ? 2 : 3);

export const byUrgency = (a: Task, b: Task) => rank(a) - rank(b) || b.updatedAt.localeCompare(a.updatedAt);

/** Tasks that go through the same stages, so that they stand under the same columns. */
export interface Lane {
  stages: Pick<TaskStage, "name" | "agentId">[];
  tasks: Task[];
  /** The flow was changed, or taken away, after these tasks started: they go on as they were. */
  before: boolean;
}

const shape = (stages: readonly Pick<FlowStage, "name">[]) => stages.map((stage) => stage.name).join("\n");

/** A flow's tasks under its stages, and those that started before it was changed under the ones they have. */
export function lanesOf(flow: Pick<Flow, "stages"> | undefined, tasks: Task[]): Lane[] {
  const lanes = new Map<string, Lane>();
  if (flow) lanes.set(shape(flow.stages), { stages: flow.stages, tasks: [], before: false });
  for (const task of [...tasks].sort(byUrgency)) {
    const stages = task.stages ?? [];
    const key = shape(stages);
    const lane = lanes.get(key) ?? { stages, tasks: [], before: true };
    lane.tasks.push(task);
    lanes.set(key, lane);
  }
  return [...lanes.values()];
}

/** A flow that can be looked at: one that stands, or one that was taken away and still has tasks under way. */
export interface Shown {
  id: string;
  name: string;
  flow?: Flow;
  needYou: number;
  working: number;
  open: number;
}

export function shownFlows(flows: Flow[], tasks: Task[]): Shown[] {
  const standing = new Set(flows.map((flow) => flow.id));
  const gone = new Map<string, string>();
  for (const task of tasks) if (task.flow && isOpen(task) && !standing.has(task.flow.id)) gone.set(task.flow.id, task.flow.name);
  return [...flows.map((flow) => ({ id: flow.id, name: flow.name, flow })), ...[...gone].map(([id, name]) => ({ id, name }))].map(
    (shown) => {
      const open = tasks.filter((task) => task.flow?.id === shown.id && isOpen(task));
      return {
        ...shown,
        needYou: open.filter((task) => needsPerson(task) || task.status === "failed").length,
        working: open.filter((task) => task.status === "running").length,
        open: open.length,
      };
    },
  );
}

/**
 * Which flow to open the view on: the one that was there, unless it needs nobody and another one does. Asked when
 * the view is opened, not while it is on screen: a flow must not change under the person who reads it.
 */
export function flowToShow(shown: Shown[], was?: string | null): string | null {
  const last = shown.find((one) => one.id === was);
  if (last?.needYou) return last.id;
  return (shown.find((one) => one.needYou > 0) ?? last ?? shown[0])?.id ?? null;
}

/** How the task came to where it is, as a line of its history. `at`: which of its handoffs. */
export function moveWords(task: Task, at: number): string {
  const move = task.handoffs?.[at];
  if (!move) return "";
  const called = (position?: number) => task.stages?.find((stage) => stage.position === position)?.name;
  const name = called(move.stage);
  const before = task.handoffs?.[at - 1]?.stage ?? 0;
  if (move.by === "agent") return name === undefined ? "Passed on by the agent" : `“${called(before)}” sent it back to “${name}”`;
  if (name === undefined) return "Moved by a person";
  if (move.by === "flow") return `The flow went on with “${name}”`;
  return move.from !== move.to && before === move.stage ? `A person gave it the stage “${name}”` : `A person had “${name}” done again`;
}

// Making one

/** What keeps a flow's tasks waiting: the agents of its stages that are switched off. Empty when nothing does. */
export function offWords(stages: FlowStage[], agents: Agent[]): string {
  const off = (stage: FlowStage | undefined) => agents.find((agent) => agent.id === stage?.agentId && !agent.enabled);
  const first = off(stages[0]);
  // The first agent must be there to take the task; the later ones are waited for.
  if (first) return `${first.name} is switched off, so this flow takes no new tasks.`;
  const later = stages.find((stage) => off(stage));
  return later ? `Tasks wait at “${later.name}”: ${off(later)?.name} is switched off.` : "";
}

/**
 * What starts an agent's own workflow by itself, and the app it needs for it. The triggers are those of the
 * builder (`NODE_SPECS.trigger` in `lib/workflow.ts`); the server knows them as `ARRIVALS` (`engine/plan.py`).
 */
const ARRIVALS: Record<string, { when: string; app: string; kind: IntegrationKind }> = {
  "New email arrives": { when: "a new email arrives", app: "Gmail", kind: "gmail" },
  "New row in a sheet": { when: "a row is added to its sheet", app: "Google Sheets", kind: "sheets" },
  "New file in folder": { when: "a new file is put in its folder", app: "Local folders", kind: "folders" },
};

const arrivalOf = (agent: Agent | undefined) =>
  ARRIVALS[agent?.workflow?.nodes.find((node) => node.kind === "trigger")?.config.source ?? ""];

/** "a new email arrives": what would start a flow that begins with this agent. Nothing: only a person can. */
export const arrivesFor = (agent: Agent | undefined): string | undefined => arrivalOf(agent)?.when;

/**
 * What starts a flow by itself, or why nothing does although it should. Nothing for a flow that people give its
 * tasks. A flow must not say that it starts by itself while no email could reach it.
 */
export function startWords(
  flow: { stages: Pick<FlowStage, "agentId">[]; takesArrivals: boolean },
  agents: Agent[],
  integrations: Integration[],
): { words: string; trouble: boolean } | null {
  if (!flow.takesArrivals) return null;
  const agent = agents.find((one) => one.id === flow.stages[0]?.agentId);
  const arrival = arrivalOf(agent);
  const trouble = (why: string) => ({ words: `Nothing starts it by itself now: ${why}`, trouble: true });
  if (!agent) return trouble("its first stage has no agent.");
  if (!arrival) return trouble(`${agent.name} no longer starts when something arrives.`);
  const app = integrations.find((one) => one.kind === arrival.kind && agent.tools.includes(one.id));
  if (!app) return trouble(`${arrival.app} is not among the apps of ${agent.name}.`);
  if (app.status === "not_connected") return trouble(`${arrival.app} is not connected.`);
  if (app.status === "attention") return trouble(`${arrival.app} must be connected again.`);
  return { words: `Starts by itself when ${arrival.when} for ${agent.name}`, trouble: false };
}

/** What a flow does with the hand-off steps in an agent's own workflow. Empty when it has none. */
export function handoffWords(agent: Agent | undefined): string {
  return agent?.workflow?.nodes.some((node) => node.kind === "handoff")
    ? `${agent.name} hands its work to another agent in its own workflow. In a flow that step is left out: the next stage follows.`
    : "";
}

/** What follows a stage, as the choices of one list. */
export const AFTER_STAGE: { value: Approver | ""; label: string }[] = [
  { value: "", label: "The next stage begins by itself" },
  { value: "manager", label: "A manager, admin or owner looks first" },
  { value: "admin", label: "An admin or the owner looks first" },
  { value: "owner", label: "The owner looks first" },
];

/** What happens once the work is corrected. Asked only where stages stand between the check and the one it names. */
export const AFTER_FIX: { value: StageCheck["after"]; label: string }[] = [
  { value: "again", label: "The stages in between are done again" },
  { value: "straight", label: "It comes straight back to this check" },
];

/**
 * A stage in the form, with a key of its own so that it stays itself while it is moved. The stage its check sends
 * work back to is held by that key too, so it is still the same one when the order changes.
 */
export interface StageDraft extends Omit<FlowStage, "checks"> {
  key: string;
  checks?: { backTo: string; after: StageCheck["after"] };
}

export const draftsOf = (stages: FlowStage[]): StageDraft[] =>
  stages.map((stage, i) => ({
    ...stage,
    key: `saved-${i}`,
    checks: stage.checks && { ...stage.checks, backTo: `saved-${stage.checks.backTo}` },
  }));

/** The place of the stage that a check sends work back to. -1 when it is gone, or no longer before the check. */
export function backToOf(stages: StageDraft[], at: number): number {
  const to = stages.findIndex((stage) => stage.key === stages[at]?.checks?.backTo);
  return to < at ? to : -1;
}

/** The stages as they are saved. The first one has nothing before it to check. */
export const stagesOf = (drafts: StageDraft[]): FlowStage[] =>
  drafts.map(({ name, agentId, leaves, looks, checks }, i) => {
    const backTo = backToOf(drafts, i);
    return {
      name: name.trim(),
      agentId,
      leaves: leaves.trim(),
      looks,
      checks: checks && backTo >= 0 ? { backTo, after: backTo < i - 1 ? checks.after : "again" } : undefined,
    };
  });

/** What is wrong with a flow before it is sent: the stage's key and what to do. The server checks it again. */
export function problemsOf(name: string, stages: StageDraft[]): { name?: string; stages: Record<string, string> } {
  const problems: Record<string, string> = {};
  const seen = new Set<string>();
  for (const [i, stage] of stages.entries()) {
    const called = stage.name.trim();
    if (!called) problems[stage.key] = "Give this stage a name, for example “Check the bill”.";
    else if (seen.has(called.toLowerCase())) problems[stage.key] = "Another stage has this name. Choose a different one.";
    else if (!stage.agentId) problems[stage.key] = "Choose the agent that does this stage.";
    else if (!stage.leaves.trim()) problems[stage.key] = "Say what must be there when this stage is done.";
    else if (i > 0 && stage.checks && backToOf(stages, i) < 0) problems[stage.key] = "Choose the stage that wrong work goes back to.";
    seen.add(called.toLowerCase());
  }
  return { ...(name.trim() ? {} : { name: "Give the flow a name, for example “Supplier bills”." }), stages: problems };
}

/** The stages with one of them in the place of another. */
export function moveStage<T extends { key: string }>(stages: T[], key: string, overKey: string): T[] {
  const from = stages.findIndex((stage) => stage.key === key);
  const to = stages.findIndex((stage) => stage.key === overKey);
  if (from < 0 || to < 0 || from === to) return stages;
  const moved = [...stages];
  moved.splice(to, 0, ...moved.splice(from, 1));
  return moved;
}
