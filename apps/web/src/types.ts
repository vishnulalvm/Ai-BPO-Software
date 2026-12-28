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
  /** Goes up with every saved edit of the profile. Sent back when saving, so nobody's edit is overwritten unseen. */
  version: number;
}

export type AgentIconKey = "calculator" | "trending" | "cart" | "package" | "users" | "headset" | "truck" | "file" | "megaphone" | "wrench";

export type AgentHue = "indigo" | "teal" | "amber" | "rose" | "green" | "blue" | "plum" | "slate";

export type ModelProvider = "claude" | "openai" | "gemini";

export type ApprovalPolicy = "always" | "selected" | "autonomous";

/** Where an agent stands in the hierarchy. It reports to one of a higher level. */
export type AgentLevel = "manager" | "lead" | "agent";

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
  /** The skills it can open, and the MCP servers whose tools it has. */
  skills: ID[];
  servers: ID[];
  /** Files that stay with it: it can open them in every task and every chat. */
  files: Attachment[];
  lastActivityAt: string;
  stats: { completedToday: number; succeeded7d: number; failed7d: number };
  /** The agent's steps, drawn on the builder canvas. Missing until one is saved; a default is generated. */
  workflow?: Workflow;
  /** Its place in the hierarchy, and the lead or manager it reports to. They count only while the hierarchy is on. */
  level?: AgentLevel;
  managerId?: ID;
  /** Goes up with every saved edit. Sent back when saving, so nobody's edit is overwritten unseen. */
  version: number;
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

/** How many tasks an agent has in one status, counted by the server: the board loads only part of the finished ones. */
export interface TaskCount {
  agentId: string;
  status: TaskStatus;
  count: number;
}

export type Priority = "low" | "medium" | "high" | "urgent";

/** `skipped`: the task went on without it, because a person said so or because its workflow allows it. */
export type StepState = "done" | "current" | "pending" | "failed" | "skipped";

export interface TaskStep {
  id: ID;
  label: string;
  detail?: string;
  state: StepState;
  at?: string;
  /** What the agent does at this step right now: "Reading invoice.pdf". */
  doing?: string;
  /** A decision the agent could not make: the answers a person can give instead. */
  choices?: string[];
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
  /** The reference people read and quote, e.g. "ACC-7842". Show it with `taskRef`. */
  ref?: string;
  /** False until the task's log has been fetched. A task that was just changed arrives with its log. */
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
  /**
   * Why a failed task waits for a person, when no error stopped it: something is missing, or its work was sent
   * back as often as an agent may send it.
   */
  stopped?: "missing" | "rounds";
  /** Set when the task was created by a repeating schedule. */
  scheduleId?: ID;
  /** Every pass from one agent to another, oldest first. */
  handoffs?: Handoff[];
  /** Agents still to work on this task, in order. The current agent hands off to the first when its part is done. */
  route?: ID[];
  /** The flow it goes through, and its stages in order. Missing: it was given to one agent. */
  flow?: { id: ID; name: string };
  stages?: TaskStage[];
  /** In a hierarchy: the task this one is a part of, and the parts the agent gave to those who report to it. */
  parent?: LinkedTask;
  parts?: LinkedTask[];
  /** The other parts of the same task whose results this one needs. It begins when they have reported. */
  buildsOn?: LinkedTask[];
}

/** A stage whose agent checks the work of the stages before it, and sends what is wrong back to one of them. */
export interface StageCheck {
  /** The stage it goes back to, by its place in the flow, from 0. Always one before this one. */
  backTo: number;
  /** After the fix the stages in between are done again, or the work comes straight back to the check. */
  after: "again" | "straight";
}

/** One stage of a flow: who works, and what must be there when it is done. */
export interface FlowStage {
  name: string;
  agentId: ID;
  /** What it must leave, in a sentence or two. The agent is told it. */
  leaves: string;
  /** A person looks at what it left before the task goes on: the least role that may. Missing: it goes on by itself. */
  looks?: Approver;
  /** Missing: it does its own work only. */
  checks?: StageCheck;
}

/** A named order of stages, each done by an agent. A task is given to it as it is given to an agent. */
export interface Flow {
  id: ID;
  name: string;
  /** What it is for, in one sentence. */
  purpose: string;
  stages: FlowStage[];
  /** What arrives for its first agent (an email, a row, a file) becomes its task. */
  takesArrivals: boolean;
  /** How many of its tasks were completed in the last 7 days. */
  finishedThisWeek: number;
  /** Goes up with every saved edit. Sent back when saving, so nobody's edit is overwritten unseen. */
  version: number;
}

/** A stage of the flow a task goes through, as the flow had it when the task started. */
export interface TaskStage extends FlowStage {
  /** From 0. */
  position: number;
  /** How the work in the current one goes is the task's status. */
  state: "waiting" | "current" | "done";
  /** How often it was begun. More than 1: the work came back to it, or was asked for again. */
  round: number;
  /** What it left the last time it was done. */
  result?: string;
  /** How often its check sent the work back. After 3 times a person decides. */
  sentBack: number;
  /** What its check found wrong, for as long as that stands. */
  wrong?: string;
  startedAt?: string;
  finishedAt?: string;
}

/** A task as a line in another one. */
export interface LinkedTask {
  id: ID;
  ref: string;
  title: string;
  agentId: ID;
  status: TaskStatus;
  /** What the lead said about a part. It chooses the model. */
  difficulty?: "simple" | "difficult";
  /** How often the lead read its report and sent it back. */
  sentBack: number;
  /** A part, seen from the lead's task: the parts it builds on. */
  after?: ID[];
}

export interface Handoff {
  id: ID;
  from: ID;
  to: ID;
  at: string;
  /** A person moved it, the agent passed it on by itself, or its flow went on with the next stage. */
  by: "person" | "agent" | "flow";
  note?: string;
  /** The stage of its flow that began with it. */
  stage?: number;
}

/** `sent_back`: what a stage of a flow left was not right yet, and is done again. */
export type ApprovalStatus = "pending" | "approved" | "rejected" | "sent_back";

/** One person's answer to an approval request. */
export interface ApprovalDecision {
  /** Left out when the person's account is gone. */
  userId?: ID;
  name: string;
  approved: boolean;
  comment?: string;
  decidedAt: string;
}

export interface Approval {
  id: ID;
  ref: string;
  taskId: ID;
  agentId: ID;
  action: string;
  /** The first of `reasons`. */
  reason: string;
  /** Why the agent stopped: one sentence per cause. */
  reasons: string[];
  amount?: number;
  /** What kind of action it is. Left out for a request an approval step of the workflow made. */
  kind?: ActionKind;
  /** The other side: the vendor or customer, or the addresses of an email. */
  counterparty?: string;
  /** For a call to an MCP server: everything that would be sent. */
  call?: ApprovalCall;
  /** The least role that may decide. */
  approver: Approver;
  /** How many people must approve. One rejection rejects. */
  needed: number;
  /** Who has answered so far, oldest first. */
  decisions: ApprovalDecision[];
  /** When nobody answered in time and the request went one level up. */
  escalatedAt?: string;
  requestedAt: string;
  status: ApprovalStatus;
  decidedAt?: string;
  comment?: string;
  /** It is about what a stage of a flow left: beside yes and no, the work can be sent back. */
  canSendBack?: boolean;
}

/** A call an agent wants to make at an MCP server. A person reads all of it before they answer. */
export interface ApprovalCall {
  title: string;
  server: string;
  values: { name: string; value: string }[];
}

/** One line of the audit log. */
export interface AuditEntry {
  id: ID;
  /** Its number in the company's log. Left out for the moment between saving and sealing. */
  seq?: number;
  at: string;
  actorKind: "user" | "agent" | "system";
  actorId?: ID;
  actorName: string;
  actorEmail?: string;
  /** What happened, as the server names it: "approval.decided". */
  action: string;
  summary: string;
  outcome: string;
  taskId?: ID;
  agentId?: ID;
  /** What the person was shown, or what a setting was before and after. */
  data?: Record<string, unknown>;
  ip?: string;
  userAgent?: string;
  hash?: string;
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
  /** Whether it can be connected from here. When not, `setup` says why. */
  connectable: boolean;
  setup?: string;
  /** How it is connected: by signing in to an account, or through the company's office computer. */
  way?: "account" | "computer";
}

/** The computer at the company's office that runs Opsdesk Connector, next to Tally and the shared folders. */
export interface OfficeComputer {
  id: ID;
  name: string;
  /** Whether it asked for work in the last minute or so. */
  online: boolean;
  lastSeenAt?: string;
  pairedAt: string;
  version?: string;
  platform?: string;
  /** Undefined: Tally is not set up on the computer. */
  tally?: { reachable: boolean; company?: string; problem?: string };
  /** The folders that were shared at the computer, by the names they were shared under. */
  folders: { name: string; problem?: string }[];
}

/** A code to type into Opsdesk Connector. It works once, until `expiresAt`. */
export interface PairingCode {
  code: string;
  expiresAt: string;
}

/** The demo company's month as the seed file holds it. The app shows `Usage`, which the server works out. */
export interface UsageRecord {
  periodLabel: string;
  actionsUsed: number;
  /** Actions included per month. Null: no limit. */
  actionsLimit: number | null;
  cost: number;
  byAgent: { agentId: ID; actions: number }[];
}

/** What Opsdesk agreed with the company. Only Opsdesk changes it. */
export interface Plan {
  name: string;
  /** Actions included per month. Null: no limit. */
  actionsIncluded: number | null;
  /** When they are used up, agents stop until the next month or go on working. */
  atLimit: "stop" | "continue";
}

/** What the agents did in one calendar month and what it cost. Money is in rupees. */
export interface Usage {
  /** The month as the server names it: "2026-12". */
  month: string;
  /** "December 2026". */
  periodLabel: string;
  /** The day the next month begins, as a sentence names it: "1 January". */
  nextPeriod: string;
  /** Whether this is the month that is running now. */
  current: boolean;
  /** The months that have usage, newest first. */
  months: string[];
  plan: Plan;
  actionsUsed: number;
  actionsLimit: number | null;
  /** The plan stops agents at its limit and the limit is reached. */
  stopped: boolean;
  tokensIn: number;
  tokensOut: number;
  /** What the model calls cost at the providers' list prices. */
  cost: number;
  /** The part of it made on the company's own keys, which the company pays its providers itself. */
  ownKeyCost: number;
  /** Busiest first. `agentId` null: usage that belongs to no agent. */
  byAgent: { agentId: ID | null; actions: number; tokensIn: number; tokensOut: number; cost: number }[];
  /** Oldest first. Days without usage are left out. `day` is "2026-12-09". */
  byDay: { day: string; actions: number; cost: number }[];
  /** Costliest first. Empty for sample data, which has no model calls behind it. */
  byModel: {
    provider: string;
    model: string;
    ownKey: boolean;
    calls: number;
    failed: number;
    tokensIn: number;
    tokensOut: number;
    cost: number;
  }[];
  /** Most used first. `kind` is an integration's kind. */
  byConnection: { kind: string; calls: number }[];
}

/** What an agent's action is, as the approval rules tell actions apart. */
export type ActionKind = "posting" | "payment" | "email" | "sheet" | "file" | "other";
/** Which other side a rule is about. "new": one Opsdesk has done nothing with before. */
export type PartyMatch = "any" | "new" | "listed" | "unlisted";
/** The least role that may decide a request. */
export type Approver = "manager" | "admin" | "owner";

export interface ApprovalRule {
  id: ID;
  label: string;
  detail: string;
  enabled: boolean;
  /** The kinds of action the rule is about. Empty: every kind. */
  actions: ActionKind[];
  /** In rupees. The rule applies above it. Left out: the amount is not asked. */
  threshold?: number;
  parties: PartyMatch;
  /** For "listed" and "unlisted": names, email addresses or email domains. */
  partyNames: string[];
  approver: Approver;
  approvalsNeeded: 1 | 2;
}

export interface Settings {
  statusLabels: Record<TaskStatus, string>;
  approvalRules: ApprovalRule[];
  /**
   * What people who have not chosen for themselves get by email. In Opsdesk everyone is told everything that
   * concerns them, until they switch it off themselves.
   */
  notifications: { approvals: boolean; failures: boolean; dailyDigest: boolean; integrationAlerts: boolean; usage: boolean };
  defaultProvider: ModelProvider;
  enabledProviders: Record<ModelProvider, boolean>;
  billingMode: "byok" | "managed";
  /** Days an attached file is kept after it was uploaded. Null: until somebody removes it. */
  fileRetentionDays: number | null;
  /** Whether agents work as a hierarchy: leads and managers split tasks among those who report to them. */
  hierarchy: boolean;
  /** Goes up with every saved edit. Sent back when saving, so nobody's edit is overwritten unseen. */
  version: number;
}

/** How one AI provider stands for this company. A saved key never reaches the browser. */
export interface ProviderStatus {
  provider: ModelProvider;
  /** Whether the company saved an API key of its own, and the key's last characters, to tell keys apart. */
  hasKey: boolean;
  keyHint?: string;
  keySavedAt?: string;
  /** Switched on, and nothing is missing: agents that use this provider can work. */
  ready: boolean;
  /** What is missing to use it (an account or a key), whether it is switched on or not. */
  problem?: string;
}

/** Where a file is: `ready` to be opened and read by agents, `rejected` with a reason, or `removed` (no longer kept). */
export type FileStatus = "uploading" | "checking" | "ready" | "rejected" | "removed";
export type FileKind = "pdf" | "image" | "sheet" | "document" | "email";

/** A file the server keeps: attached to a task, sent with a chat message, or uploaded and not attached yet. */
export interface Attachment {
  id: ID;
  name: string;
  /** In bytes. */
  size: number;
  status: FileStatus;
  /** What the check found it to be. Not known before the check. */
  kind?: FileKind;
  /** Pages of a PDF, sheets of a workbook. */
  pages?: number;
  /** Why it was rejected: a sentence that begins with the file's name. */
  problem?: string;
  /** An agent created it, or the Opsdesk assistant (then without `agentId`). */
  made?: boolean;
  agentId?: ID;
}

/** Where an agent's answer is. `stopped`: by the person, part way. `failed`: its text says why. */
export type ChatState = "done" | "writing" | "stopped" | "failed";

export interface ChatStep {
  /** preparing: reading the company's notes and connections; thinking: the model worked without writing;
   * writing: the model wrote part of the answer; tool: a tool ran (`name`). */
  kind: "preparing" | "thinking" | "writing" | "tool";
  name: string;
  ms: number;
  /** What a call of the model used, as its provider counted it: all it read (`tokensIn`) and all it wrote,
   * its thinking included (`tokensOut`). Missing or 0 for the other steps and for older answers. */
  tokensIn?: number;
  tokensOut?: number;
}

/** One line of a proposed change: what it is about, how it is now and how it would be. */
export interface ChangeLine {
  label: string;
  /** Empty when something new is added. */
  before: string;
  /** Empty when something is taken away. */
  after: string;
}

/**
 * A change the Opsdesk assistant proposed with an answer. Nothing changes until the person who asked
 * confirms it; then the server does it as that person.
 */
export interface ChatChange {
  id: ID;
  kind: string;
  status: "proposed" | "done" | "dismissed";
  title: string;
  lines: ChangeLine[];
  /** What the change is about, or what it made once it is done. */
  targetKind?: "agent" | "task" | "integration" | "note" | "company" | "hierarchy";
  targetId?: ID;
  /** Done: what was done, in a sentence. */
  result?: string;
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
  /** Agent replies: the task the agent created for the request. */
  taskId?: ID;
  /** The team designer: a message written to it, or its answer. It is no agent of the company. */
  designer?: boolean;
  /** The designer's answers: the team it proposed with this answer. */
  planId?: ID;
  /** The Opsdesk assistant: a message written to no agent, or its answer. It is no agent of the company. */
  assistant?: boolean;
  /** The assistant's answers: the changes it proposed with this answer. */
  changes?: ChatChange[];
  /** User messages: the task the person chose to write about. */
  aboutTaskId?: ID;
  /** Agent replies: where the answer is. While it is `writing`, `text` is what has arrived so far. */
  state: ChatState;
  /** Agent replies: when the person began to wait for it (asked, or asked again). */
  beganAt?: string;
  /** Agent replies: when it ended. Missing while it is written, and for answers older than this record. */
  doneAt?: string;
  /** Agent replies: what the agent did meanwhile, in order, with how long each step took. */
  steps?: ChatStep[];
  /** Files sent with the message. */
  attachments?: Attachment[];
  /** Sent from this browser and not yet confirmed by the server. */
  pending?: boolean;
}

export interface ProposedStep {
  title: string;
  /** What the agent does at this step. Empty: it goes by its job. */
  instruction: string;
}

/** An agent as the team designer proposed it, and as a person may change it before it is created. */
export interface ProposedAgent {
  name: string;
  /** A department by name. One the company does not have is added when the agents are created. */
  department: string;
  /** What the agent is for: it becomes the agent's description. */
  job: string;
  approval: ApprovalPolicy;
  connections: IntegrationKind[];
  steps: ProposedStep[];
  /** The agent of the same team that the finished task goes on to. */
  passesTo?: string;
  /** In a hierarchy: what it is meant to be, and the lead or manager it reports to, by name (of the team or the company). */
  level: AgentLevel;
  reportsTo?: string;
  /** Whether to create it. */
  include: boolean;
}

export interface ProposedStage {
  name: string;
  /** The agent of the same team that does it, by name. */
  agent: string;
  /** What must be there when it is done. */
  leaves: string;
  /** The least role that looks before the task goes on. */
  looks?: Approver;
}

/** The way of one task through agents of a proposed team. It is made together with them. */
export interface ProposedFlow {
  name: string;
  purpose: string;
  stages: ProposedStage[];
  /** Whether to make it. */
  include: boolean;
}

/** A team of agents the team designer proposed in a chat. Agents exist only once a person created them. */
export interface TeamPlan {
  id: ID;
  status: "draft" | "created";
  /** Goes up with every change. Sent back to change or approve the plan. */
  version: number;
  chatId?: ID;
  summary: string;
  assumptions: string[];
  questions: string[];
  agents: ProposedAgent[];
  flow?: ProposedFlow;
  /** The agents that were created of it, and the flow that was made with them. */
  created: { name: string; agentId: ID }[];
  flowId?: ID;
}

export interface Chat {
  id: ID;
  /** False until the chat's messages have been fetched. A chat started in this browser has them all. */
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
  /** Who gets the task each time: an agent or a flow, never both. */
  agentId?: ID;
  flowId?: ID;
  priority: Priority;
  repeat: RepeatRule;
  paused: boolean;
  createdAt: string;
  nextRunAt: string;
  lastRunAt?: string;
  runCount: number;
}

/** A kind of news a person can switch on and off. */
export type NotificationGroup = "approvals" | "failures" | "integration_alerts" | "usage" | "daily_digest";

/** One thing a person was told. It stays under the bell after it is read. */
export interface Notification {
  id: string;
  kind:
    | "approval_requested"
    | "approval_reminder"
    | "approval_escalated"
    | "approval_second"
    | "task_failed"
    | "integration_attention"
    | "usage"
    | "step";
  tone: EventTone;
  title: string;
  body?: string;
  /** The task it is about, to open. Without one, the kind says where to look. */
  taskId?: string;
  createdAt: string;
  /** Missing: not read yet. */
  readAt?: string;
}

/** What one person gets of one kind of news. `app` missing: this kind is an email only. */
export interface NotificationChoice {
  group: NotificationGroup;
  app?: boolean;
  email: boolean;
}

/** A person's own choices in one company, for the kinds of news their role can get. */
export interface NotificationChoices {
  choices: NotificationChoice[];
  /** False: Opsdesk has no mail server, so nothing goes out by email whatever is chosen. */
  emailReady: boolean;
  /** Where email goes: the address the person signs in with. */
  address: string;
  /** The hour of the day, where the company is, from which the day's summary is sent. */
  digestHour: number;
}

/** What an agent says should change. It decides what accepting does: only `instructions` changes anything by itself. */
export type ImprovementKind = "instructions" | "workflow" | "procedure" | "product";

/** Something an agent reported that should change, for a person to accept or reject. An agent's words throughout. */
export interface Improvement {
  id: string;
  kind: ImprovementKind;
  status: "open" | "accepted" | "rejected";
  title: string;
  problem: string;
  suggestion: string;
  /** Kind `instructions`: the agent's whole description as it would have it. */
  instructions?: string;
  /** The agent's description before this suggestion replaced it. */
  replaced?: string;
  /** Missing: the agent was removed. */
  agentId?: string;
  /** The task the agent was working on. Missing: it reported in a chat. */
  taskId?: string;
  taskRef?: string;
  createdAt: string;
  comment: string;
  decidedBy?: string;
  decidedAt?: string;
}

/**
 * Something the company's agents are told with every task and chat. `suggested`: an agent wrote it down and no
 * agent is given it until a person approves it.
 */
/** A guide agents can open: how one kind of work is done in this company. */
export interface Skill {
  id: ID;
  name: string;
  /** When agents should use it. It is all an agent sees until it opens the skill. */
  description: string;
  /** How long the guide is, in characters. */
  length: number;
  /** The agents that have it. */
  agentIds: ID[];
  updatedAt: string;
  version: number;
}

/** What agents may do with one tool of an MCP server. `look`: use it freely. `change`: the approval settings count. */
export type ToolUse = "look" | "change" | "off";

export interface ServerTool {
  /** What the server calls it. */
  name: string;
  title: string;
  description: string;
  use: ToolUse;
  /** The server says itself that the tool changes nothing. A hint: it counts as changing something until a person agrees. */
  reads: boolean;
  /** The server describes it otherwise than when a person last chose. It is off until someone chooses again. */
  changed: boolean;
}

/** A server outside Opsdesk that offers tools to agents over MCP. The company added it by its address. */
export interface ToolServer {
  id: ID;
  name: string;
  /** Where it is. Never the whole address, which can hold a key. */
  host: string;
  access: "none" | "key" | "sign-in";
  /** `sign-in`: nobody has signed in to it yet. */
  status: "connected" | "sign-in" | "attention";
  /** Why it needs attention. */
  note?: string;
  tools: ServerTool[];
  /** Tools it offers that agents cannot be given. Only right after a look at the server. */
  leftOut: string[];
  /** The agents that have it. */
  agentIds: ID[];
  checkedAt?: string;
  version: number;
}

export interface KnowledgeNote {
  id: string;
  title: string;
  text: string;
  status: "suggested" | "approved";
  /** The one agent it is for. Missing: every agent. */
  agentId?: string;
  /** The person who wrote it. Missing: an agent suggested it. */
  createdBy?: string;
  suggestedById?: string;
  /** The task the agent was working on when it suggested the note. */
  taskRef?: string;
  createdAt: string;
  /** In how many steps and chat answers an agent was given it, and when last. */
  used: number;
  lastUsedAt?: string;
}
