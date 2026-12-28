/**
 * API replies → the shapes the screens were built on (`types.ts`).
 *
 * The differences are few and all handled here: money arrives in paise and the screens count rupees, a task's
 * log and a chat's messages arrive later than the list they belong to, and "no value" is null on the wire and
 * a missing key in the screens' types.
 */
import type { Schemas } from "../lib/api";
import { ROLE_LABEL } from "../lib/permissions";
import { HUES } from "../lib/selectors";
import type { Membership, SessionUser } from "../store/useSession";
import type { Workspace } from "../store/useStore";
import type {
  ActivityEvent,
  Agent,
  AgentHue,
  AgentIconKey,
  Approval,
  Attachment,
  AuditEntry,
  Chat,
  ChatChange,
  ChatMessage,
  Company,
  Flow,
  Integration,
  Notification,
  Improvement,
  KnowledgeNote,
  LinkedTask,
  NotificationChoices,
  OfficeComputer,
  ProposedAgent,
  ProposedFlow,
  ProviderStatus,
  Schedule,
  Settings,
  Skill,
  Task,
  TaskEvent,
  TeamPlan,
  ToolServer,
  Usage,
  Workflow,
} from "../types";

const rupees = (minor: number) => minor / 100;

/** null → undefined, so optional fields in the screens' types stay absent. */
const optional = <T>(value: T | null | undefined): T | undefined => value ?? undefined;

const ICONS: AgentIconKey[] = ["calculator", "trending", "cart", "package", "users", "headset", "truck", "file", "megaphone", "wrench"];

export function toWorkflow(workflow: Schemas["WorkflowOut"]): Workflow {
  return {
    nodes: (workflow.graph.nodes ?? []).map((node) => ({
      id: node.id,
      kind: node.kind,
      x: node.x,
      y: node.y,
      title: node.title,
      description: node.description,
      config: node.config ?? {},
      branches: optional(node.branches),
      showOnNode: optional(node.showOnNode),
    })),
    edges: (workflow.graph.edges ?? []).map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      sourceHandle: edge.sourceHandle,
    })),
  };
}

export function toAgent(agent: Schemas["AgentOut"], workflow?: Schemas["WorkflowOut"]): Agent {
  return {
    id: agent.id,
    name: agent.name,
    departmentId: agent.departmentId,
    description: agent.description,
    purpose: agent.purpose,
    // Display tokens are free text in the API. An agent made by a newer client still gets an icon and a colour.
    icon: ICONS.includes(agent.icon as AgentIconKey) ? (agent.icon as AgentIconKey) : "file",
    hue: agent.hue in HUES ? (agent.hue as AgentHue) : "slate",
    enabled: agent.enabled,
    paused: agent.paused,
    provider: agent.provider,
    approvalPolicy: agent.approvalPolicy,
    taskPrefix: agent.taskPrefix,
    tools: agent.tools,
    skills: agent.skills,
    servers: agent.servers,
    files: agent.files.map(toFile),
    lastActivityAt: agent.lastActivityAt ?? "",
    stats: { completedToday: agent.stats.completedToday, succeeded7d: agent.stats.succeeded7d, failed7d: agent.stats.failed7d },
    workflow: workflow ? toWorkflow(workflow) : undefined,
    level: agent.level,
    managerId: optional(agent.managerId),
    version: agent.version,
  };
}

export const toTaskLog = (events: Schemas["TaskEventOut"][]): TaskEvent[] =>
  events.map((event) => ({ id: event.id, at: event.at, message: event.message, tone: event.tone }));

export const toFile = (file: Schemas["FileOut"]): Attachment => ({
  id: file.id,
  name: file.name,
  size: file.size,
  status: file.status,
  kind: optional(file.kind),
  pages: optional(file.pages),
  problem: optional(file.problem),
  made: file.made || undefined,
  agentId: optional(file.agentId),
});

/** A list that is only there when something is in it. An API from before the field sends none. */
const filled = <T>(list: T[] | undefined): T[] | undefined => (list?.length ? list : undefined);

const toLinkedTask = (task: Schemas["LinkedTask"]): LinkedTask => ({
  id: task.id,
  ref: task.ref,
  title: task.title,
  agentId: task.agentId,
  status: task.status,
  difficulty: optional(task.difficulty),
  sentBack: task.sentBack,
});

export function toTask(task: Schemas["TaskOut"]): Task {
  return {
    id: task.id,
    ref: task.ref,
    title: task.title,
    description: task.description,
    category: task.category,
    agentId: task.agentId,
    status: task.status,
    priority: task.priority,
    createdAt: task.createdAt,
    updatedAt: task.updatedAt,
    progress: task.progress,
    etaMinutes: optional(task.etaMinutes),
    steps: task.steps.map((step) => ({
      id: step.id,
      label: step.label,
      detail: optional(step.detail),
      state: step.state,
      at: optional(step.at),
      doing: optional(step.doing),
      choices: optional(step.choices),
    })),
    // The log is fetched when the task is opened.
    log: [],
    logLoaded: false,
    source: optional(task.source),
    fields: task.fields.length ? task.fields : undefined,
    validation: optional(task.validation),
    attachments: task.files.length ? task.files.map(toFile) : undefined,
    output: optional(task.output),
    failure: optional(task.failure),
    stopped: optional(task.stopped),
    scheduleId: optional(task.scheduleId),
    handoffs: task.handoffs.length
      ? task.handoffs.map((h) => ({
          id: h.id,
          from: h.fromAgentId,
          to: h.toAgentId,
          at: h.at,
          by: h.by,
          note: optional(h.note),
          stage: optional(h.stage),
        }))
      : undefined,
    route: task.route.length ? task.route : undefined,
    flow: optional(task.flow),
    stages: task.stages.length
      ? task.stages.map((stage) => ({
          position: stage.position,
          name: stage.name,
          agentId: stage.agentId,
          leaves: stage.leaves,
          looks: optional(stage.looks),
          state: stage.state,
          round: stage.round,
          result: optional(stage.result),
          checks: optional(stage.checks),
          sentBack: stage.sentBack,
          wrong: optional(stage.wrong),
          startedAt: optional(stage.startedAt),
          finishedAt: optional(stage.finishedAt),
        }))
      : undefined,
    parent: task.parent ? toLinkedTask(task.parent) : undefined,
    parts: filled(task.parts.map((part) => ({ ...toLinkedTask(part), after: filled(part.after) }))),
    buildsOn: filled(task.buildsOn)?.map(toLinkedTask),
  };
}

/** A task that arrives with its log: the reply to opening it, or to changing it. */
export const toTaskDetail = (task: Schemas["TaskDetail"]): Task => ({ ...toTask(task), log: toTaskLog(task.events), logLoaded: true });

export function toApproval(approval: Schemas["ApprovalOut"]): Approval {
  return {
    id: approval.id,
    taskId: approval.taskId,
    agentId: approval.agentId,
    ref: approval.ref,
    action: approval.action,
    reason: approval.reason,
    reasons: approval.reasons.length ? approval.reasons : [approval.reason],
    amount: approval.amountMinor === null ? undefined : rupees(approval.amountMinor),
    kind: optional(approval.kind),
    counterparty: optional(approval.counterparty),
    call: optional(approval.call),
    approver: approval.approver,
    needed: approval.needed,
    decisions: approval.decisions.map((decision) => ({
      userId: optional(decision.userId),
      name: decision.name,
      approved: decision.approved,
      comment: optional(decision.comment),
      decidedAt: decision.decidedAt,
    })),
    escalatedAt: optional(approval.escalatedAt),
    requestedAt: approval.requestedAt,
    status: approval.status,
    decidedAt: optional(approval.decidedAt),
    comment: optional(approval.comment),
    canSendBack: approval.canSendBack || undefined,
  };
}

export const toFlow = (flow: Schemas["FlowOut"]): Flow => ({
  id: flow.id,
  name: flow.name,
  purpose: flow.purpose,
  stages: flow.stages.map((stage) => ({
    name: stage.name,
    agentId: stage.agentId,
    leaves: stage.leaves,
    looks: optional(stage.looks),
    checks: optional(stage.checks),
  })),
  takesArrivals: flow.takesArrivals,
  finishedThisWeek: flow.finishedThisWeek,
  version: flow.version,
});

export function toActivity(event: Schemas["ActivityEventOut"]): ActivityEvent {
  return {
    id: event.id,
    at: event.at,
    type: event.type,
    agentId: optional(event.agentId),
    taskId: optional(event.taskId),
    message: event.message,
    outcome: event.outcome,
  };
}

export function toIntegration(integration: Schemas["IntegrationOut"]): Integration {
  return {
    id: integration.id,
    kind: integration.kind,
    name: integration.name,
    description: integration.description,
    status: integration.status,
    account: optional(integration.account),
    lastSyncAt: optional(integration.lastSyncAt),
    note: optional(integration.note),
    permissions: integration.permissions,
    connectable: integration.connectable ?? false,
    setup: optional(integration.setup),
    way: optional(integration.way) as Integration["way"],
  };
}

export function toProvider(provider: Schemas["ProviderOut"]): ProviderStatus {
  return {
    provider: provider.provider,
    hasKey: provider.hasKey,
    keyHint: optional(provider.keyHint),
    keySavedAt: optional(provider.keySavedAt),
    ready: provider.ready,
    problem: optional(provider.problem),
  };
}

export function toSettings(settings: Schemas["SettingsOut"]): Settings {
  return {
    // The API sends a label for every status.
    statusLabels: settings.statusLabels as Settings["statusLabels"],
    approvalRules: settings.approvalRules.map((rule) => ({
      id: rule.id,
      label: rule.label,
      detail: rule.detail,
      enabled: rule.enabled,
      actions: rule.actions,
      threshold: rule.thresholdMinor === null ? undefined : rupees(rule.thresholdMinor),
      parties: rule.parties,
      partyNames: rule.partyNames,
      approver: rule.approver,
      approvalsNeeded: rule.approvalsNeeded === 2 ? 2 : 1,
    })),
    notifications: settings.notifications,
    defaultProvider: settings.defaultProvider,
    enabledProviders: settings.enabledProviders as Settings["enabledProviders"],
    billingMode: settings.billingMode,
    fileRetentionDays: settings.fileRetentionDays,
    hierarchy: settings.hierarchy,
    version: settings.version,
  };
}

const monthFormat = new Intl.DateTimeFormat("en-IN", { month: "long", year: "numeric", timeZone: "UTC" });
const dayFormat = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "long", timeZone: "UTC" });

/** "2026-12" as "December 2026". */
export const monthLabel = (month: string) => monthFormat.format(new Date(`${month}-01T00:00:00Z`));

/** "2026-12-09" as "9 December". */
export const dayLabel = (day: string) => dayFormat.format(new Date(`${day.slice(0, 10)}T00:00:00Z`));

/**
 * The server gives the period's two ends as moments in the company's time zone ("2026-12-01T00:00:00+05:30"),
 * so the month and the day are read from the text. The browser's own time zone must not move them.
 */
export function toUsage(usage: Schemas["UsageOut"]): Usage {
  const month = usage.periodStart.slice(0, 7);
  return {
    month,
    periodLabel: monthLabel(month),
    nextPeriod: dayLabel(usage.periodEnd),
    current: usage.current,
    months: usage.months,
    plan: usage.plan,
    actionsUsed: usage.actionsUsed,
    actionsLimit: usage.actionsLimit,
    stopped: usage.stopped,
    tokensIn: usage.tokensIn,
    tokensOut: usage.tokensOut,
    cost: rupees(usage.costMinor),
    ownKeyCost: rupees(usage.ownKeyCostMinor),
    byAgent: usage.byAgent.map((row) => ({
      agentId: row.agentId,
      actions: row.actions,
      tokensIn: row.tokensIn,
      tokensOut: row.tokensOut,
      cost: rupees(row.costMinor),
    })),
    byDay: usage.byDay.map((row) => ({ day: row.day, actions: row.actions, cost: rupees(row.costMinor) })),
    byModel: usage.byModel.map((row) => ({
      provider: row.provider,
      model: row.model,
      ownKey: row.keySource === "company",
      calls: row.calls,
      failed: row.failed,
      tokensIn: row.tokensIn,
      tokensOut: row.tokensOut,
      cost: rupees(row.costMinor),
    })),
    byConnection: usage.byConnection,
  };
}

export function toCompany(company: Schemas["CompanyDetail"], user: SessionUser, membership: Membership): Company {
  return {
    id: company.id,
    name: company.name,
    industry: company.industry,
    location: company.location,
    timezone: company.timezone,
    currency: "INR",
    departments: company.departments,
    user: { name: user.name, email: user.email, role: membership.title || ROLE_LABEL[membership.role] },
    version: company.version,
  };
}

export const toChat = (chat: Schemas["ChatOut"]): Chat => ({
  id: chat.id,
  title: chat.title,
  createdAt: chat.createdAt,
  updatedAt: chat.updatedAt,
  // Messages are fetched when the chat is opened.
  messages: [],
  messagesLoaded: false,
});

export const toChatChange = (change: Schemas["ChatChangeOut"]): ChatChange => ({
  id: change.id,
  kind: change.kind,
  status: change.status,
  title: change.title,
  lines: change.lines,
  targetKind: optional(change.targetKind),
  targetId: optional(change.targetId),
  result: optional(change.result),
});

export const toChatMessages = (messages: Schemas["ChatMessageOut"][]): ChatMessage[] =>
  messages.map((message) => ({
    id: message.id,
    at: message.at,
    role: message.role,
    text: message.text,
    state: message.state,
    agentIds: message.agentIds.length ? message.agentIds : undefined,
    agentId: optional(message.agentId),
    taskId: optional(message.taskId),
    designer: message.designer || undefined,
    planId: optional(message.planId),
    assistant: message.assistant || undefined,
    changes: message.changes?.length ? message.changes.map(toChatChange) : undefined,
    aboutTaskId: optional(message.aboutTaskId),
    // An API older than these fields sends none of them: the answer then shows no time, and still opens.
    beganAt: message.role === "agent" ? optional(message.beganAt) : undefined,
    doneAt: optional(message.doneAt),
    steps: message.steps?.length ? message.steps : undefined,
    attachments: message.files.length ? message.files.map(toFile) : undefined,
  }));

export function toTeamPlan(plan: Schemas["TeamPlanOut"]): TeamPlan {
  const { proposal } = plan;
  return {
    id: plan.id,
    status: plan.status,
    version: plan.version,
    chatId: optional(plan.chatId),
    summary: proposal.summary ?? "",
    assumptions: proposal.assumptions ?? [],
    questions: proposal.questions ?? [],
    agents: proposal.agents.map((agent) => ({
      name: agent.name,
      department: agent.department,
      job: agent.job,
      approval: agent.approval ?? "always",
      connections: agent.connections ?? [],
      steps: agent.steps.map((step) => ({ title: step.title, instruction: step.instruction ?? "" })),
      passesTo: optional(agent.passesTo),
      level: agent.level ?? "agent",
      reportsTo: optional(agent.reportsTo),
      include: agent.include ?? true,
    })),
    flow: proposal.flow
      ? {
          name: proposal.flow.name,
          purpose: proposal.flow.purpose ?? "",
          stages: proposal.flow.stages.map((stage) => ({ ...stage, looks: optional(stage.looks) })),
          include: proposal.flow.include ?? true,
        }
      : undefined,
    created: plan.created,
    flowId: optional(plan.flowId),
  };
}

/** A plan as the server takes it back. What the designer understood is not a person's to change here. */
export const fromTeamPlan = (plan: TeamPlan, agents: ProposedAgent[], flow?: ProposedFlow): Schemas["Proposal"] => ({
  summary: plan.summary,
  assumptions: plan.assumptions,
  questions: plan.questions,
  agents: agents.map((agent) => ({
    ...agent,
    name: agent.name.trim(),
    department: agent.department.trim(),
    passesTo: agent.passesTo ?? null,
    reportsTo: agent.reportsTo ?? null,
  })),
  flow: flow
    ? {
        ...flow,
        name: flow.name.trim(),
        stages: flow.stages.map((stage) => ({
          name: stage.name.trim(),
          agent: stage.agent.trim(),
          leaves: stage.leaves.trim(),
          looks: stage.looks ?? null,
        })),
      }
    : null,
});

export function toSchedule(schedule: Schemas["ScheduleOut"]): Schedule {
  return {
    id: schedule.id,
    title: schedule.title,
    description: schedule.description,
    agentId: optional(schedule.agentId),
    flowId: optional(schedule.flowId),
    priority: schedule.priority,
    repeat: {
      every: schedule.repeat.every,
      time: schedule.repeat.time,
      weekday: optional(schedule.repeat.weekday),
      monthDay: optional(schedule.repeat.monthDay),
    },
    paused: schedule.paused,
    createdAt: schedule.createdAt,
    nextRunAt: schedule.nextRunAt,
    lastRunAt: optional(schedule.lastRunAt),
    runCount: schedule.runCount,
  };
}

/** The company's office computer. A company has one, or none. */
export function toOffice(devices: Schemas["DeviceOut"][]): OfficeComputer | null {
  const device = devices[0];
  if (!device) return null;
  return {
    id: device.id,
    name: device.name,
    online: device.online,
    lastSeenAt: optional(device.lastSeenAt),
    pairedAt: device.pairedAt,
    version: optional(device.version),
    platform: optional(device.platform),
    tally: device.tally
      ? { reachable: device.tally.reachable, company: optional(device.tally.company), problem: optional(device.tally.problem) }
      : undefined,
    folders: device.folders.map((folder) => ({ name: folder.name, problem: optional(folder.problem) })),
  };
}

export const toNotification = (notification: Schemas["NotificationOut"]): Notification => ({
  id: notification.id,
  kind: notification.kind,
  tone: notification.tone,
  title: notification.title,
  body: optional(notification.body),
  taskId: optional(notification.taskId),
  createdAt: notification.createdAt,
  readAt: optional(notification.readAt),
});

export const toNotificationChoices = (preferences: Schemas["PreferencesOut"]): NotificationChoices => ({
  choices: preferences.choices.map((choice) => ({ group: choice.group, app: optional(choice.app), email: choice.email })),
  emailReady: preferences.emailReady,
  address: preferences.address,
  digestHour: preferences.digestHour,
});

export const toNote = (note: Schemas["NoteOut"]): KnowledgeNote => ({
  id: note.id,
  title: note.title,
  text: note.text,
  // The list holds no rejected note: a rejected suggestion is gone from it.
  status: note.status === "suggested" ? "suggested" : "approved",
  agentId: optional(note.agentId),
  createdBy: optional(note.createdBy),
  suggestedById: optional(note.suggestedById),
  taskRef: optional(note.taskRef),
  createdAt: note.createdAt,
  used: note.used,
  lastUsedAt: optional(note.lastUsedAt),
});

export const toSkill = (skill: Schemas["SkillOut"]): Skill => ({
  id: skill.id,
  name: skill.name,
  description: skill.description,
  length: skill.length,
  agentIds: skill.agentIds,
  updatedAt: skill.updatedAt,
  version: skill.version,
});

export const toServer = (server: Schemas["ServerOut"]): ToolServer => ({
  id: server.id,
  name: server.name,
  host: server.host,
  access: server.access,
  status: server.status,
  note: optional(server.note),
  tools: server.tools,
  leftOut: server.leftOut ?? [],
  agentIds: server.agentIds,
  checkedAt: optional(server.checkedAt),
  version: server.version,
});

export const toImprovement = (improvement: Schemas["ImprovementOut"]): Improvement => ({
  id: improvement.id,
  kind: improvement.kind,
  status: improvement.status,
  title: improvement.title,
  problem: improvement.problem,
  suggestion: improvement.suggestion,
  instructions: optional(improvement.instructions),
  replaced: optional(improvement.replaced),
  agentId: optional(improvement.agentId),
  taskId: optional(improvement.taskId),
  taskRef: optional(improvement.taskRef),
  createdAt: improvement.createdAt,
  comment: improvement.comment,
  decidedBy: optional(improvement.decidedBy),
  decidedAt: optional(improvement.decidedAt),
});

/** Everything `fetchWorkspace` returns, as the API sent it. */
export interface WorkspaceReplies {
  /** Where the event stream stood just before the rest was read. Live updates start from here. */
  position: number;
  /** Where the list of finished tasks continues, when there are more than were loaded. */
  olderTasks: string | null;
  taskCounts: Schemas["TaskCount"][];
  company: Schemas["CompanyDetail"];
  settings: Schemas["SettingsOut"];
  agents: Schemas["AgentOut"][];
  workflows: Schemas["WorkflowOut"][];
  tasks: Schemas["TaskOut"][];
  approvals: Schemas["ApprovalOut"][];
  activity: Schemas["ActivityEventOut"][];
  integrations: Schemas["IntegrationOut"][];
  devices: Schemas["DeviceOut"][];
  providers: Schemas["ProviderOut"][];
  usage: Schemas["UsageOut"];
  chats: Schemas["ChatOut"][];
  schedules: Schemas["ScheduleOut"][];
  flows: Schemas["FlowOut"][];
  /** The newest of what the person was told, with how many they have not read. */
  notifications: Schemas["NotificationPage"];
}

/** Agents with their workflows, in the order the API lists them. */
export function toAgents(agents: Schemas["AgentOut"][], workflows: Schemas["WorkflowOut"][]): Agent[] {
  const workflowByAgent = new Map(workflows.map((workflow) => [workflow.agentId, workflow]));
  return agents.map((agent) => toAgent(agent, workflowByAgent.get(agent.id)));
}

export function toWorkspace(replies: WorkspaceReplies, user: SessionUser, membership: Membership): Workspace {
  return {
    company: toCompany(replies.company, user, membership),
    settings: toSettings(replies.settings),
    agents: toAgents(replies.agents, replies.workflows),
    tasks: replies.tasks.map(toTask),
    olderTasks: replies.olderTasks,
    taskCounts: replies.taskCounts,
    approvals: replies.approvals.map(toApproval),
    activity: replies.activity.map(toActivity),
    integrations: replies.integrations.map(toIntegration),
    office: toOffice(replies.devices),
    providers: replies.providers.map(toProvider),
    usage: toUsage(replies.usage),
    chats: replies.chats.map(toChat),
    schedules: replies.schedules.map(toSchedule),
    flows: replies.flows.map(toFlow),
    notifications: replies.notifications.items.map(toNotification),
    olderNotifications: replies.notifications.nextCursor,
    unread: replies.notifications.unread,
  };
}

export function toAuditEntry(entry: Schemas["AuditEntryOut"]): AuditEntry {
  return {
    id: entry.id,
    seq: optional(entry.seq),
    at: entry.at,
    actorKind: entry.actorKind === "user" || entry.actorKind === "agent" ? entry.actorKind : "system",
    actorId: optional(entry.actorId),
    actorName: entry.actorName,
    actorEmail: optional(entry.actorEmail),
    action: entry.action,
    summary: entry.summary,
    outcome: entry.outcome,
    taskId: optional(entry.taskId),
    agentId: optional(entry.agentId),
    data: optional(entry.data),
    ip: optional(entry.ip),
    userAgent: optional(entry.userAgent),
    hash: optional(entry.hash),
  };
}
