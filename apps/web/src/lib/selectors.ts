import type { Agent, AgentHue, AgentStatus, ApprovalPolicy, LinkedTask, ModelProvider, Priority, Task, TaskStatus } from "../types";

export const OPEN_STATUSES: TaskStatus[] = ["queued", "running", "waiting_approval", "paused", "failed"];

/** Finished for good. There can be many, so the board loads the newest and asks for older ones on request. */
export const CLOSED_STATUSES: TaskStatus[] = ["completed", "rejected", "cancelled"];

export const isOpen = (task: Task) => OPEN_STATUSES.includes(task.status);

/** It stopped because of something a person can add or decide, not because of an error. */
export const needsHelp = (task: Task) => task.status === "failed" && task.stopped !== undefined;

/** It goes no further until a person decides something or adds what is missing. */
export const needsPerson = (task: Task) => task.status === "waiting_approval" || needsHelp(task);

/** How far a task is, in steps. A step that was left out is not done. */
export function stepsOf(task: Task) {
  const total = task.steps.length;
  const leftOut = task.steps.filter((step) => step.state === "skipped").length;
  const finished = task.status === "completed";
  const done = finished ? total - leftOut : task.steps.filter((step) => step.state === "done").length;
  // The bar shows how far the task came: past a step that was left out, too.
  const percent = finished ? 100 : total ? Math.round(((done + leftOut) / total) * 100) : task.progress;
  return { done, leftOut, total, percent };
}

/** "All steps done", or how many were and how many the task went on without. */
export function stepsWords(task: Task) {
  const { done, leftOut, total } = stepsOf(task);
  if (leftOut) return `${done} of ${total} steps, ${leftOut} left out`;
  return done === total ? "All steps done" : `${done} of ${total} steps`;
}

/** What to call a task in front of people: "ACC-7842", never a database id when a reference exists. */
export const taskRef = (task: Pick<Task, "id" | "ref">) => task.ref ?? task.id;

/** Agent status is derived so it can never disagree with the task list. */
export function agentStatus(agent: Agent, tasks: Task[]): AgentStatus {
  if (!agent.enabled) return "disabled";
  if (agent.paused) return "paused";
  const mine = tasks.filter((t) => t.agentId === agent.id);
  if (mine.some((t) => t.status === "failed")) return "attention";
  if (mine.some((t) => t.status === "running")) return "working";
  if (mine.some(isOpen)) return "ready";
  return "idle";
}

export const AGENT_STATUS_LABEL: Record<AgentStatus, string> = {
  working: "Working",
  ready: "Online",
  idle: "Idle",
  paused: "Paused",
  attention: "Needs attention",
  disabled: "Disabled",
};

export const AGENT_STATUS_HELP: Record<AgentStatus, string> = {
  working: "Running at least one task right now.",
  ready: "Online with tasks queued or waiting for a person.",
  idle: "Online with nothing to do.",
  paused: "Paused by a person. Queued tasks wait until it is resumed.",
  attention: "A task stopped and needs someone to look at it.",
  disabled: "Switched off. It takes no new tasks.",
};

/** What the status of a task that needs a person is called, in place of the one for an error. */
export const NEEDS_YOU = "Needs you";

const STATUS_ORDER: TaskStatus[] = ["waiting_approval", "failed", "running", "paused", "queued", "completed", "rejected", "cancelled"];

export function byBoardOrder(a: Task, b: Task) {
  const diff = STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status);
  return diff !== 0 ? diff : b.updatedAt.localeCompare(a.updatedAt);
}

export const PRIORITY_LABEL: Record<Priority, string> = { low: "Low", medium: "Medium", high: "High", urgent: "Urgent" };
export const PRIORITY_RANK: Record<Priority, number> = { urgent: 0, high: 1, medium: 2, low: 3 };

export const PROVIDER_LABEL: Record<ModelProvider, string> = { claude: "Claude", openai: "OpenAI", gemini: "Gemini" };

export const POLICY_LABEL: Record<ApprovalPolicy, string> = {
  always: "Ask before every change",
  selected: "Ask when a rule matches",
  autonomous: "Work on its own",
};

export const POLICY_HELP: Record<ApprovalPolicy, string> = {
  always: "Everything the agent would post, pay, send or write outside Opsdesk waits for a person.",
  selected: "An action waits for a person when it matches one of the company's approval rules in Settings.",
  autonomous: "The approval rules do not stop it. It asks only where its workflow has an approval step or sends a message after approval.",
};

/**
 * Each agent's pastel colour.
 * pastel: fills such as icon tiles and progress bars. bg: lighter tint for chips. soft: large washes.
 * fg: a deep shade of the same colour, used only for icons and text so they stay readable on the pastel.
 */
export const HUES: Record<AgentHue, { fg: string; pastel: string; bg: string; soft: string; label: string }> = {
  indigo: { fg: "#4a44b0", pastel: "#bdb8f6", bg: "#e6e4fc", soft: "#f6f5ff", label: "Lavender blue" },
  teal: { fg: "#0b6e63", pastel: "#a3e2d6", bg: "#d9f4ee", soft: "#f1fbf9", label: "Mint teal" },
  amber: { fg: "#9a5300", pastel: "#fbd3a0", bg: "#feedd4", soft: "#fff9f0", label: "Peach" },
  green: { fg: "#1c7a3c", pastel: "#afe4bd", bg: "#dcf4e3", soft: "#f2fbf4", label: "Sage" },
  plum: { fg: "#7c35a8", pastel: "#ddbcf4", bg: "#f2e4fb", soft: "#fbf6fe", label: "Lilac" },
  rose: { fg: "#b02a52", pastel: "#f8b8c9", bg: "#fde3ea", soft: "#fff5f8", label: "Blush" },
  blue: { fg: "#2554b8", pastel: "#aecbfa", bg: "#dfeafe", soft: "#f3f7ff", label: "Sky" },
  slate: { fg: "#46546a", pastel: "#c8d0db", bg: "#e7ebf0", soft: "#f6f8fa", label: "Cloud" },
};

/** The longest name a task gets from what a person wrote. The board shows it on one or two lines. */
export const TASK_NAME_MAX = 90;
/** The most the server keeps of a task's details. */
export const TASK_DETAILS_MAX = 4000;

/**
 * A task's name and details from the one box a person writes in. The name is the one they gave, else the
 * first line, else the first sentence, else the start of the text cut at a word. The details are the rest,
 * or everything when the name is only a part of a line: the agent must get every word.
 */
export function taskWords(text: string, name = ""): { title: string; description: string } {
  const whole = text.trim();
  const given = name.trim();
  if (given) return { title: given, description: whole };
  const [first = "", ...rest] = whole.split("\n");
  const line = first.trim();
  if (line.length <= TASK_NAME_MAX) return { title: line, description: rest.join("\n").trim() };
  const sentence = /^(.+?)[.?!](?=\s)/.exec(line)?.[1];
  if (sentence && sentence.length <= TASK_NAME_MAX) return { title: sentence, description: whole };
  const start = line.slice(0, TASK_NAME_MAX);
  const space = start.lastIndexOf(" ");
  return { title: `${(space > TASK_NAME_MAX / 2 ? start.slice(0, space) : start).replace(/[\s,;:]+$/, "")}…`, description: whole };
}

/** Whether a part of a task is over for the lead that waits for it. A failed one is not: a person retries or cancels it. */
export const hasReported = (part: LinkedTask) => part.status === "completed" || part.status === "rejected" || part.status === "cancelled";

/**
 * What a part of a task still waits for, as a sentence: the agents whose results it needs. Empty once it can begin.
 * How those parts stand is read from the board, which hears of it first.
 */
export function waitWords(task: Task, tasks: Task[], agents: Agent[]): string {
  if (task.status !== "queued" || !task.buildsOn) return "";
  const left = task.buildsOn
    .map((on) => ({ ...on, status: tasks.find((one) => one.id === on.id)?.status ?? on.status }))
    .filter((on) => !hasReported(on));
  if (left.length === 0) return "";
  const nameOf = (on: LinkedTask) => agents.find((agent) => agent.id === on.agentId)?.name ?? on.ref;
  const names = [...new Set(left.map(nameOf))];
  const stopped = left.find((on) => on.status === "failed");
  const waits = `Waits for ${names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0]}`;
  if (!stopped) return waits;
  return names.length > 1 ? `${waits}. ${nameOf(stopped)} stopped` : `${waits}, which stopped`;
}
