import type { Agent, AgentHue, AgentStatus, ApprovalPolicy, ModelProvider, Priority, Task, TaskStatus } from "../types";

export const OPEN_STATUSES: TaskStatus[] = ["queued", "running", "waiting_approval", "paused", "failed"];

export const isOpen = (task: Task) => OPEN_STATUSES.includes(task.status);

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

const STATUS_ORDER: TaskStatus[] = [
  "waiting_approval",
  "failed",
  "running",
  "paused",
  "queued",
  "completed",
  "rejected",
  "cancelled",
];

export function byBoardOrder(a: Task, b: Task) {
  const diff = STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status);
  return diff !== 0 ? diff : b.updatedAt.localeCompare(a.updatedAt);
}

export const PRIORITY_LABEL: Record<Priority, string> = { low: "Low", medium: "Medium", high: "High", urgent: "Urgent" };
export const PRIORITY_RANK: Record<Priority, number> = { urgent: 0, high: 1, medium: 2, low: 3 };

export const PROVIDER_LABEL: Record<ModelProvider, string> = { claude: "Claude", openai: "OpenAI", gemini: "Gemini" };

export const POLICY_LABEL: Record<ApprovalPolicy, string> = {
  always: "Always require approval",
  selected: "Approval for selected actions",
  autonomous: "Autonomous for permitted low-risk actions",
};

export const POLICY_HELP: Record<ApprovalPolicy, string> = {
  always: "Every action that changes something outside the workspace waits for a person.",
  selected: "Only actions that match an approval rule wait for a person.",
  autonomous: "Runs low-risk actions on its own. Anything outside its permitted list still asks first.",
};

export const HUES: Record<AgentHue, { fg: string; bg: string; label: string }> = {
  indigo: { fg: "#3d35b0", bg: "#ebe9f9", label: "Indigo" },
  teal: { fg: "#0f6661", bg: "#dcefec", label: "Teal" },
  amber: { fg: "#855000", bg: "#f8ecd4", label: "Amber" },
  green: { fg: "#2b6628", bg: "#e2efdf", label: "Green" },
  plum: { fg: "#75308c", bg: "#f0e3f5", label: "Plum" },
  rose: { fg: "#9c2b4e", bg: "#f7e3e9", label: "Rose" },
  blue: { fg: "#1c588f", bg: "#dfeaf5", label: "Blue" },
  slate: { fg: "#434d59", bg: "#e6e8ea", label: "Slate" },
};
