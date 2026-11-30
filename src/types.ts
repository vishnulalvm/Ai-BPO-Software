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

export type AgentIconKey =
  | "calculator"
  | "trending"
  | "cart"
  | "package"
  | "users"
  | "headset"
  | "truck"
  | "file"
  | "megaphone"
  | "wrench";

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
  /** Integration ids this agent may use. */
  tools: ID[];
  lastActivityAt: string;
  stats: { completedToday: number; succeeded7d: number; failed7d: number };
}

export type TaskStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "paused"
  | "completed"
  | "failed"
  | "rejected"
  | "cancelled";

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
  output?: string;
  failure?: string;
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
  actionsLimit: number;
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
