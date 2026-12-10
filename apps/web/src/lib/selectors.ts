import type { Agent, AgentHue, AgentStatus, ApprovalPolicy, ModelProvider, Priority, Task, TaskStatus } from "../types";

export const OPEN_STATUSES: TaskStatus[] = ["queued", "running", "waiting_approval", "paused", "failed"];

/** Finished for good. There can be many, so the board loads the newest and asks for older ones on request. */
export const CLOSED_STATUSES: TaskStatus[] = ["completed", "rejected", "cancelled"];

export const isOpen = (task: Task) => OPEN_STATUSES.includes(task.status);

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
  attention: "A task failed and needs someone to look at it.",
  disabled: "Switched off. It takes no new tasks.",
};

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
