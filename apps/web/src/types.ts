export type ID = string;

export interface Department {
  id: ID;
  name: string;
}

export interface Company {
  id: ID;
  name: string;
  industry: string;
  location: string;
  timezone: string;
  currency: "INR";
  departments: Department[];
  user: { name: string; role: string; email: string };
}

export type AgentIconKey = "calculator" | "trending" | "cart" | "package" | "users" | "headset" | "truck" | "file" | "megaphone" | "wrench";

export type AgentHue = "indigo" | "teal" | "amber" | "rose" | "green" | "blue" | "plum" | "slate";

export type ModelProvider = "claude" | "openai" | "gemini";

export type ApprovalPolicy = "always" | "selected" | "autonomous";

/** Derived from the agent's flags and its tasks, never stored. */
export type AgentStatus = "working" | "ready" | "idle" | "paused" | "attention" | "disabled";

export interface Agent {
  id: ID;
  name: string;
  departmentId: ID;
  description: string;
  purpose: string;
  icon: AgentIconKey;
  hue: AgentHue;
  enabled: boolean;
  paused: boolean;
  provider: ModelProvider;
  approvalPolicy: ApprovalPolicy;
  /** Start of this agent's task references: "ACC" gives ACC-7842. */
  taskPrefix?: string;
  /** Integration ids this agent may use. */
  tools: ID[];
  lastActivityAt: string;
  stats: { completedToday: number; succeeded7d: number; failed7d: number };
  /** The agent's steps, drawn on the builder canvas. Missing on older saved data; a default is generated. */
  workflow?: Workflow;
}

export type NodeKind = "trigger" | "action" | "condition" | "approval" | "message" | "notification" | "delay" | "loop" | "handoff";

export interface WorkflowNode {
  id: ID;
  kind: NodeKind;
  x: number;
  y: number;
  title: string;
  description: string;
  /** Kind-specific settings, keyed by field name. */
  config: Record<string, string>;
  /** Condition nodes only: one outgoing path per branch. */
  branches?: string[];
  /** Show the description on the canvas card. */
  showOnNode?: boolean;
}

export interface WorkflowEdge {
  id: ID;
  source: ID;
  target: ID;
  /** Branch index for edges leaving a condition node, as "b0", "b1"... */
  sourceHandle?: string | null;
}

export interface Workflow {
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
}

export type TaskStatus = "queued" | "running" | "waiting_approval" | "paused" | "completed" | "failed" | "rejected" | "cancelled";

export type Priority = "low" | "medium" | "high" | "urgent";

export type StepState = "done" | "current" | "pending" | "failed";

export interface TaskStep {
  id: ID;
  label: string;
  detail?: string;
  state: StepState;
  at?: string;
}

export type EventTone = "info" | "success" | "warning" | "failure";

export interface TaskEvent {
  id: ID;
  at: string;
  message: string;
  tone: EventTone;
}

export interface TaskField {
  label: string;
  value: string;
  /** Render in the mono face: ids, amounts, dates. */
  mono?: boolean;
  emphasis?: boolean;
}

export interface Task {
  id: ID;
  /** The reference people read and quote, e.g. "ACC-7842". Show it with `taskRef`: older data has only the id. */
  ref?: string;
  /** False until the task's log has been fetched. Missing on tasks made in this browser, which have it all. */
  logLoaded?: boolean;
  title: string;
  description: string;
  category: string;
  agentId: ID;
  status: TaskStatus;
  priority: Priority;
  createdAt: string;
  updatedAt: string;
  /** 0 to 100. Only meaningful while the task is open. */
  progress: number;
  etaMinutes?: number;
  steps: TaskStep[];
  log: TaskEvent[];
  source?: { document: string; channel: string };
  fields?: TaskField[];
  validation?: { ok: boolean; text: string };
  attachments?: Attachment[];
  output?: string;
  failure?: string;
  /** Set when the task was created by a repeating schedule. */
  scheduleId?: ID;
  /** Every pass from one agent to another, oldest first. */
  handoffs?: Handoff[];
  /** Agents still to work on this task, in order. The current agent hands off to the first when its part is done. */
  route?: ID[];
}

export interface Handoff {
  id: ID;
  from: ID;
  to: ID;
  at: string;
  /** A person moved it, or the agent passed it on by itself. */
  by: "person" | "agent";
  note?: string;
}

export type ApprovalStatus = "pending" | "approved" | "rejected";

export interface Approval {
  id: ID;
  taskId: ID;
  agentId: ID;
  action: string;
  reason: string;
  amount?: number;
  requestedAt: string;
  status: ApprovalStatus;
  decidedAt?: string;
  comment?: string;
}

export type ActivityType = "task" | "approval" | "agent" | "integration" | "system";

export interface ActivityEvent {
  id: ID;
  at: string;
  type: ActivityType;
  agentId?: ID;
  taskId?: ID;
  message: string;
  outcome: EventTone;
}

export type IntegrationStatus = "connected" | "not_connected" | "attention";

export type IntegrationKind = "gmail" | "sheets" | "excel" | "tally" | "erp" | "crm" | "folders";

export interface Integration {
  id: ID;
  kind: IntegrationKind;
  name: string;
  description: string;
  status: IntegrationStatus;
  account?: string;
  lastSyncAt?: string;
  note?: string;
  permissions: string[];
}

export interface UsageRecord {
  periodLabel: string;
  actionsUsed: number;
  /** Actions included per month. Null: no limit. */
  actionsLimit: number | null;
  cost: number;
  byAgent: { agentId: ID; actions: number }[];
}

export interface ApprovalRule {
  id: ID;
  label: string;
  detail: string;
  enabled: boolean;
  threshold?: number;
}

export interface Settings {
  statusLabels: Record<TaskStatus, string>;
  approvalRules: ApprovalRule[];
  notifications: { approvals: boolean; failures: boolean; dailyDigest: boolean; integrationAlerts: boolean };
  defaultProvider: ModelProvider;
  enabledProviders: Record<ModelProvider, boolean>;
  billingMode: "byok" | "managed";
}

/** File metadata only. The prototype never stores or uploads the file itself. */
export interface Attachment {
  id: ID;
  name: string;
  size: number;
  type: string;
}

export interface ChatMessage {
  id: ID;
  at: string;
  role: "user" | "agent";
  text: string;
  /** User messages: the agents it was sent to. */
  agentIds?: ID[];
  /** Agent replies: who replied. */
  agentId?: ID;
  /** Agent replies: the task created from the request. */
  taskId?: ID;
  attachments?: Attachment[];
}

export interface Chat {
  id: ID;
  /** False until the chat's messages have been fetched. Missing on chats started in this browser. */
  messagesLoaded?: boolean;
  title: string;
  createdAt: string;
  updatedAt: string;
  messages: ChatMessage[];
}

export type RepeatEvery = "day" | "weekday" | "week" | "month";

export interface RepeatRule {
  every: RepeatEvery;
  /** 24-hour "HH:MM", local time. */
  time: string;
  /** For "week": 0 = Sunday … 6 = Saturday. */
  weekday?: number;
  /** For "month": 1 to 28, so every month has that day. */
  monthDay?: number;
}

/** A task template that an agent receives again and again. */
export interface Schedule {
  id: ID;
  title: string;
  description: string;
  agentId: ID;
  priority: Priority;
  repeat: RepeatRule;
  paused: boolean;
  createdAt: string;
  nextRunAt: string;
  lastRunAt?: string;
  runCount: number;
}
