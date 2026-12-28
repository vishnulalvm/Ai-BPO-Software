/**
 * API replies for tests, typed from the contract: when the API changes shape, these stop compiling.
 * Ids are short strings where the API sends UUIDs; nothing in the web app looks inside an id.
 */
import type { WorkspaceReplies } from "../api/adapt";
import type { Schemas } from "../lib/api";
import type { Call } from "./api";

const AT = "2026-12-01T06:00:00Z";

export const COMPANY: Schemas["CompanyDetail"] = {
  id: "company-northstar",
  slug: "northstar-distribution",
  name: "Northstar Distribution",
  industry: "Wholesale distribution",
  location: "Pune",
  timezone: "Asia/Kolkata",
  currency: "INR",
  locale: "en-IN",
  departments: [{ id: "dep-accounts", name: "Accounts" }],
  version: 1,
};

export const SETTINGS: Schemas["SettingsOut"] = {
  statusLabels: {
    queued: "Queued",
    running: "Running",
    waiting_approval: "Waiting for approval",
    paused: "Paused",
    completed: "Completed",
    failed: "Failed",
    cancelled: "Cancelled",
  },
  approvalRules: [
    {
      id: "rule-1",
      key: "payments",
      label: "Payments above a limit",
      detail: "Ask before paying.",
      enabled: true,
      actions: ["posting", "payment"],
      thresholdMinor: 5_000_000,
      parties: "any",
      partyNames: [],
      approver: "manager",
      approvalsNeeded: 1,
    },
    {
      id: "rule-2",
      key: "emails",
      label: "Emails to customers",
      detail: "Ask before sending.",
      enabled: false,
      actions: ["email"],
      thresholdMinor: null,
      parties: "any",
      partyNames: [],
      approver: "manager",
      approvalsNeeded: 1,
    },
  ],
  notifications: { approvals: true, failures: true, dailyDigest: false, integrationAlerts: true, usage: true },
  defaultProvider: "claude",
  enabledProviders: { claude: true, openai: false, gemini: false },
  billingMode: "managed",
  monthlyActionLimit: 5000,
  fileRetentionDays: null,
  hierarchy: false,
  version: 1,
};

export const AGENT: Schemas["AgentOut"] = {
  id: "agent-accounts",
  name: "Accounts agent",
  departmentId: "dep-accounts",
  description: "Books bills and chases payments.",
  purpose: "Keep the books current.",
  icon: "calculator",
  hue: "blue",
  enabled: true,
  paused: false,
  provider: "claude",
  approvalPolicy: "selected",
  taskPrefix: "ACC",
  tools: ["int-tally"],
  skills: [],
  servers: [],
  files: [],
  lastActivityAt: AT,
  status: "attention",
  stats: { completedToday: 3, succeeded7d: 12, failed7d: 1, openTasks: 2 },
  level: "agent",
  managerId: null,
  version: 1,
};

export const WORKFLOW: Schemas["WorkflowOut"] = {
  id: "wf-1",
  agentId: AGENT.id,
  version: 2,
  createdAt: AT,
  graph: {
    nodes: [
      { id: "n1", kind: "trigger", x: 0, y: 0, title: "A bill arrives", description: "", config: { source: "email" } },
      { id: "n2", kind: "condition", x: 240, y: 0, title: "Above the limit?", description: "", branches: ["Yes", "No"], showOnNode: null },
    ],
    edges: [{ id: "e1", source: "n1", target: "n2", sourceHandle: null }],
  },
};

export const TASK: Schemas["TaskOut"] = {
  id: "task-1",
  ref: "ACC-7842",
  title: "Pay Sharma Traders",
  description: "Bill ST/24/118 is due on Friday.",
  category: "Vendor payment",
  agentId: AGENT.id,
  status: "waiting_approval",
  priority: "high",
  createdAt: AT,
  updatedAt: AT,
  finishedAt: null,
  progress: 60,
  etaMinutes: null,
  steps: [
    { id: "s1", label: "Read the bill", detail: null, state: "done", at: AT, doing: null, choices: null },
    { id: "s2", label: "Wait for approval", detail: "Above the payment limit", state: "current", at: null, doing: null, choices: null },
  ],
  handoffs: [{ id: "h1", fromAgentId: "agent-purchase", toAgentId: AGENT.id, at: AT, by: "agent", note: null, stage: null }],
  route: [],
  fields: [],
  source: null,
  validation: null,
  output: null,
  failure: null,
  stopped: null,
  files: [],
  scheduleId: null,
  parent: null,
  parts: [],
  buildsOn: [],
  flow: null,
  stages: [],
};

export const TASK_DETAIL: Schemas["TaskDetail"] = {
  ...TASK,
  events: [
    { id: "ev1", at: AT, message: "Task created from an email", tone: "info" },
    { id: "ev2", at: AT, message: "Approval requested", tone: "warning" },
  ],
};

/** A file the server has checked and keeps, as the API sends it. */
export const file = (id: string, name: string, more: Partial<Schemas["FileOut"]> = {}): Schemas["FileOut"] => ({
  id,
  name,
  size: 184_320,
  status: "ready",
  kind: "pdf",
  pages: 2,
  problem: null,
  made: false,
  agentId: null,
  createdAt: AT,
  ...more,
});

/** An integration this server can connect, not connected yet. */
export const GMAIL: Schemas["IntegrationOut"] = {
  id: "int-gmail",
  kind: "gmail",
  name: "Gmail",
  description: "Read invoices from a mailbox, and save reply drafts.",
  status: "not_connected",
  account: null,
  lastSyncAt: null,
  note: null,
  permissions: ["Read the messages and attachments of this mailbox", "Save drafts in this mailbox"],
  connectable: true,
  setup: null,
  way: "account",
};

/** The company's office computer, with Tally open and one folder shared. */
export const OFFICE: Schemas["DeviceOut"] = {
  id: "device-1",
  name: "OFFICE-PC",
  online: true,
  lastSeenAt: AT,
  pairedAt: AT,
  version: "0.1.0",
  platform: "Windows 11",
  tally: { reachable: true, company: "Northstar Distribution", companies: ["Northstar Distribution"], problem: null },
  folders: [
    { name: "Invoices", problem: null },
    { name: "Statements", problem: null },
  ],
};

/** Tally as it reads while no office computer is paired. */
export const TALLY: Schemas["IntegrationOut"] = {
  id: "int-tally",
  kind: "tally",
  name: "Tally",
  description: "Books and ledgers.",
  status: "not_connected",
  account: null,
  lastSyncAt: null,
  note: null,
  permissions: ["Read ledgers"],
  connectable: true,
  setup: null,
  way: "computer",
};

export const APPROVAL: Schemas["ApprovalOut"] = {
  id: "approval-1",
  ref: "ACC-7842",
  taskId: TASK.id,
  agentId: AGENT.id,
  action: "Pay Sharma Traders",
  reason: "The amount is above the payment limit.",
  reasons: ["The amount is above the payment limit."],
  amountMinor: 18_450_050,
  kind: "payment",
  counterparty: "Sharma Traders",
  call: null,
  approver: "manager",
  needed: 1,
  decisions: [],
  escalatedAt: null,
  requestedAt: AT,
  status: "pending",
  decidedAt: null,
  decidedBy: null,
  comment: null,
  canSendBack: false,
};

/** The agents of the flow below: the first and the last stage are the accounts agent's. */
export const MAIL_AGENT: Schemas["AgentOut"] = { ...AGENT, id: "agent-mail", name: "Mail agent", taskPrefix: "MAIL", tools: [] };

export const FLOW: Schemas["FlowOut"] = {
  id: "flow-bills",
  name: "Supplier bills",
  purpose: "Checks a bill and writes to the supplier.",
  stages: [
    { name: "Check the bill", agentId: AGENT.id, leaves: "What is wrong with the bill.", looks: "manager", checks: null },
    { name: "Write to the supplier", agentId: MAIL_AGENT.id, leaves: "The email, as a draft.", looks: null, checks: null },
    { name: "Update the books", agentId: AGENT.id, leaves: "The bill in the sheet.", looks: null, checks: null },
  ],
  takesArrivals: false,
  version: 3,
  createdAt: AT,
  updatedAt: AT,
  finishedThisWeek: 4,
};

/** The workflow of an agent that starts when an email arrives. */
export const MAIL_STARTS: Schemas["WorkflowOut"] = {
  id: "wf-mail",
  agentId: AGENT.id,
  version: 1,
  createdAt: AT,
  graph: {
    nodes: [
      { id: "t", kind: "trigger", x: 0, y: 0, title: "New email", description: "", config: { source: "New email arrives", detail: "" } },
    ],
    edges: [],
  },
};

/** The same flow, whose last stage checks the work and sends what is wrong back to the first. */
export const CHECKED_FLOW: Schemas["FlowOut"] = {
  ...FLOW,
  stages: FLOW.stages.map((stage, i) => (i === 2 ? { ...stage, checks: { backTo: 0, after: "again" } } : stage)),
};

/** A task that goes through that flow. `at`: the stage it is in; those before it are done. */
export function flowTask(id: string, at: number, more: Partial<Schemas["TaskOut"]> = {}): Schemas["TaskOut"] {
  const stages = FLOW.stages.map((stage, position) => ({
    ...stage,
    checks: stage.checks ?? null,
    sentBack: 0,
    wrong: null,
    position,
    state: position < at ? ("done" as const) : position === at ? ("current" as const) : ("waiting" as const),
    round: position <= at ? 1 : 0,
    result: position < at ? `What “${stage.name}” left.` : null,
    startedAt: position <= at ? AT : null,
    finishedAt: position < at ? AT : null,
  }));
  return {
    ...TASK,
    id,
    ref: id.toUpperCase(),
    title: `Bill ${id}`,
    agentId: stages[Math.min(at, stages.length - 1)]!.agentId,
    status: "running",
    handoffs: [],
    flow: { id: FLOW.id, name: FLOW.name },
    stages,
    ...more,
  };
}

export const CHAT: Schemas["ChatOut"] = { id: "chat-1", title: "Chase overdue invoices", createdAt: AT, updatedAt: AT };

type ChatMessageOut = Schemas["ChatMessageOut"];

/** A person's message to the accounts agent, as the API sends it. */
export const said = (id: string, text: string, more: Partial<ChatMessageOut> = {}): ChatMessageOut => ({
  id,
  at: AT,
  role: "user",
  text,
  state: "done",
  agentIds: [AGENT.id],
  files: [],
  agentId: null,
  replyTo: null,
  taskId: null,
  designer: false,
  planId: null,
  assistant: false,
  changes: [],
  aboutTaskId: null,
  beganAt: AT,
  doneAt: null,
  steps: [],
  ...more,
});

/** The accounts agent's answer, as the API sends it. Finished unless `more` says where it is. */
export const answered = (id: string, text: string, more: Partial<ChatMessageOut> = {}): ChatMessageOut => ({
  ...said(id, text),
  role: "agent",
  agentIds: [],
  agentId: AGENT.id,
  ...more,
});

export const CHAT_DETAIL: Schemas["ChatDetail"] = {
  ...CHAT,
  messages: [said("m1", "Chase the overdue invoices"), answered("m2", "I made a task for it.", { replyTo: "m1", taskId: TASK.id })],
};

/** Opsdesk pays the providers and has an account with each. Claude is the one that is switched on. */
export const PROVIDERS: Schemas["ProviderOut"][] = [
  { provider: "claude", hasKey: false, keyHint: null, keySavedAt: null, ready: true, problem: null },
  { provider: "openai", hasKey: false, keyHint: null, keySavedAt: null, ready: false, problem: null },
  { provider: "gemini", hasKey: false, keyHint: null, keySavedAt: null, ready: false, problem: null },
];

/** December 2026 in India, a quarter of the plan used, on Opsdesk's account and through Gmail. */
export const USAGE: Schemas["UsageOut"] = {
  periodStart: "2026-12-01T00:00:00+05:30",
  periodEnd: "2027-01-01T00:00:00+05:30",
  current: true,
  months: ["2026-12", "2026-11"],
  plan: { name: "Starter", actionsIncluded: 5000, atLimit: "stop" },
  actionsUsed: 1240,
  actionsLimit: 5000,
  stopped: false,
  tokensIn: 2_400_000,
  tokensOut: 310_000,
  costMinor: 318_000,
  ownKeyCostMinor: 0,
  byAgent: [{ agentId: AGENT.id, actions: 1240, tokensIn: 2_400_000, tokensOut: 310_000, costMinor: 318_000 }],
  byDay: [
    { day: "2026-12-01", actions: 400, costMinor: 100_000 },
    { day: "2026-12-03", actions: 840, costMinor: 218_000 },
  ],
  byModel: [
    {
      provider: "claude",
      model: "claude-sonnet-5-5",
      keySource: "platform",
      calls: 1890,
      failed: 4,
      tokensIn: 2_400_000,
      tokensOut: 310_000,
      costMinor: 318_000,
    },
  ],
  byConnection: [{ kind: "gmail", calls: 86 }],
};

/** Something the signed-in person was told: by default that the approval above waits, not read yet. */
export const told = (id: string, more: Partial<Schemas["NotificationOut"]> = {}): Schemas["NotificationOut"] => ({
  id,
  kind: "approval_requested",
  tone: "warning",
  title: "Accounts Agent asks for approval: “Pay Sharma Traders”",
  body: "Pay Sharma Traders. The amount is above the payment limit.",
  taskId: TASK.id,
  approvalId: APPROVAL.id,
  integrationId: null,
  createdAt: AT,
  readAt: null,
  ...more,
});

/** The bell's list as the server gives it: these, the newest first, and how many of them are not read. */
export const bell = (items: Schemas["NotificationOut"][] = [], nextCursor: string | null = null): Schemas["NotificationPage"] => ({
  items,
  nextCursor,
  unread: items.filter((item) => item.readAt === null).length,
});

/** What a manager may choose, as the server gives it before they chose anything. */
export const PREFERENCES: Schemas["PreferencesOut"] = {
  choices: [
    { group: "approvals", app: true, email: true },
    { group: "failures", app: true, email: true },
    { group: "daily_digest", app: null, email: false },
  ],
  emailReady: true,
  address: "asha@northstar.example",
  digestHour: 18,
};

/** A company with one of everything. */
export const replies = (): WorkspaceReplies =>
  structuredClone({
    position: 0,
    company: COMPANY,
    settings: SETTINGS,
    agents: [AGENT],
    workflows: [WORKFLOW],
    tasks: [TASK],
    olderTasks: null,
    taskCounts: [{ agentId: TASK.agentId, status: TASK.status, count: 1 }],
    approvals: [APPROVAL],
    activity: [
      {
        id: "act-1",
        at: AT,
        type: "approval",
        agentId: AGENT.id,
        taskId: TASK.id,
        message: "Approval requested",
        outcome: "warning",
      },
    ],
    devices: [],
    integrations: [TALLY, GMAIL],
    providers: PROVIDERS,
    usage: USAGE,
    chats: [CHAT],
    schedules: [
      {
        id: "sch-1",
        title: "Send the weekly cash report",
        description: "",
        agentId: AGENT.id,
        flowId: null,
        priority: "medium",
        repeat: { every: "week", time: "09:00", weekday: 1, monthDay: null },
        paused: false,
        createdAt: AT,
        nextRunAt: "2026-12-14T03:30:00Z",
        lastRunAt: null,
        runCount: 0,
      },
    ],
    flows: [],
    notifications: bell(),
  });

/** What a company created a minute ago has: itself, default settings and nothing else. */
export const emptyReplies = (): WorkspaceReplies => ({
  position: 0,
  company: { ...COMPANY, industry: "", location: "", departments: [] },
  settings: { ...SETTINGS, approvalRules: [], monthlyActionLimit: null },
  agents: [],
  workflows: [],
  tasks: [],
  olderTasks: null,
  taskCounts: [],
  approvals: [],
  activity: [],
  integrations: [],
  devices: [],
  providers: PROVIDERS,
  usage: {
    ...USAGE,
    months: ["2026-12"],
    plan: { name: "Pilot", actionsIncluded: null, atLimit: "continue" },
    actionsUsed: 0,
    actionsLimit: null,
    tokensIn: 0,
    tokensOut: 0,
    costMinor: 0,
    byAgent: [],
    byDay: [],
    byModel: [],
    byConnection: [],
  },
  chats: [],
  schedules: [],
  flows: [],
  notifications: bell(),
});

const page = <T>(items: T[]) => ({ items, nextCursor: null });

/**
 * Routes for `mockApi` that answer every read the app makes on load. The task and approval lists answer the
 * filters the app sends (`status`, `q`, `taskId`), as the API does.
 */
export function workspaceRoutes(data: WorkspaceReplies = replies()) {
  const tasks = ({ query }: Call) => {
    const statuses = query.getAll("status");
    const text = query.get("q")?.toLowerCase();
    const found = data.tasks
      .filter((task) => statuses.length === 0 || statuses.includes(task.status))
      .filter((task) => !text || `${task.ref} ${task.title}`.toLowerCase().includes(text));
    // Only the list of finished tasks is read a page at a time.
    const paged = statuses.includes("completed") && !text;
    return { body: { items: found, nextCursor: paged ? data.olderTasks : null } };
  };
  const approvals = ({ query }: Call) => ({
    body: page(
      data.approvals
        .filter((approval) => !query.get("status") || approval.status === query.get("status"))
        .filter((approval) => !query.get("taskId") || approval.taskId === query.get("taskId")),
    ),
  });
  return {
    "GET /stream/position": { body: { position: data.position } },
    "GET /company": { body: data.company },
    "GET /settings": { body: data.settings },
    "GET /agents": { body: data.agents },
    "GET /workflows": { body: data.workflows },
    "GET /tasks": tasks,
    "GET /tasks/summary": { body: { counts: data.taskCounts } },
    "GET /approvals": approvals,
    "GET /activity": { body: page(data.activity) },
    "GET /integrations": { body: data.integrations },
    "GET /devices": { body: data.devices },
    "GET /providers": { body: data.providers },
    "GET /usage": { body: data.usage },
    "GET /chats": { body: data.chats },
    "GET /schedules": { body: data.schedules },
    "GET /flows": { body: data.flows },
    "GET /notifications": { body: data.notifications },
  };
}
