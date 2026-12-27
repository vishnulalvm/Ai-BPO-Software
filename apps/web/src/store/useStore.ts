import { create } from "zustand";
import {
  toAgent,
  toApproval,
  toChat,
  toChatChange,
  toChatMessages,
  toFlow,
  toIntegration,
  toNotification,
  toProvider,
  toSchedule,
  toSettings,
  toTask,
  toTaskDetail,
} from "../api/adapt";
import type { StreamStatus } from "../api/stream";
import { fetchClosedTasks, fetchNotifications, searchTasks } from "../api/workspace";
import * as api from "../api/writes";
import { ApiError, errorMessage, type Schemas } from "../lib/api";
import { uid } from "../lib/format";
import { describeRule, describeWhenInline } from "../lib/schedule";
import { PROVIDER_LABEL } from "../lib/selectors";
import type {
  ActivityEvent,
  Agent,
  Approval,
  ApprovalRule,
  Attachment,
  Chat,
  ChatMessage,
  Company,
  Department,
  EventTone,
  Flow,
  Integration,
  Notification,
  OfficeComputer,
  PairingCode,
  ModelProvider,
  Priority,
  ProviderStatus,
  RepeatRule,
  Schedule,
  Settings,
  Task,
  TaskCount,
  TaskEvent,
  Usage,
  Workflow,
} from "../types";
import { useSession } from "./useSession";

export interface Toast {
  id: string;
  tone: EventTone;
  message: string;
}

/** Everything a company's screens show: a copy of what the server holds, kept in step by the actions below. */
export interface Workspace {
  company: Company;
  agents: Agent[];
  /** Every open task, and the finished ones that were loaded: the newest, and older ones that were asked for. */
  tasks: Task[];
  /** Where the list of finished tasks continues on the server. Null when all of them are loaded. */
  olderTasks: string | null;
  /** The server's task counts, for totals that include finished tasks that are not loaded. */
  taskCounts: TaskCount[];
  /** Every request that waits for a decision, and the decided ones of tasks that were opened. */
  approvals: Approval[];
  activity: ActivityEvent[];
  integrations: Integration[];
  /** The office computer that brings Tally and the local folders. Null: none is paired. */
  office: OfficeComputer | null;
  /** Every AI provider, with whether agents can use it and whether the company saved a key for it. */
  providers: ProviderStatus[];
  settings: Settings;
  /** The month that is running, as it was when the company was loaded or last said something about it. */
  usage: Usage;
  chats: Chat[];
  schedules: Schedule[];
  /** The company's flows, by name. */
  flows: Flow[];
  /** What the signed-in person was told, the newest first: the newest page, and older ones that were asked for. */
  notifications: Notification[];
  /** Where their list continues on the server. Null when all of it is loaded. */
  olderNotifications: string | null;
  /** How many they have not read, also among those that are not loaded. */
  unread: number;
}

/** The newest page of a person's notifications, as it was read a moment ago. */
export interface NotificationsRead {
  items: Notification[];
  older: string | null;
  unread: number;
}

export type TaskAction = "pause" | "resume" | "retry" | "skip" | "cancel";

export type LiveStatus = StreamStatus | "off";

/** The feed shows recent lines only. */
const ACTIVITY_KEPT = 100;

export type AgentDraft = Pick<
  Agent,
  | "name"
  | "description"
  | "departmentId"
  | "enabled"
  | "provider"
  | "approvalPolicy"
  | "tools"
  | "skills"
  | "servers"
  | "files"
  | "icon"
  | "hue"
  | "workflow"
>;

/** A flow as its form holds it. `version`: the one the form was opened with; 0 for a new flow. */
export type FlowDraft = Pick<Flow, "name" | "purpose" | "stages" | "takesArrivals" | "version">;

/**
 * How a save ended. A form that stays open shows `message` next to the field; `error` carries the API's
 * details (which field, which workflow steps).
 */
export type Saved<T = undefined> = { ok: true; value: T } | { ok: false; message: string; error: unknown };

/** For saves whose caller shows the failure itself, next to the input: no toast. */
interface SaveOptions {
  quiet?: boolean;
}

type CompanyProfile = Pick<Company, "name" | "industry" | "location" | "timezone">;

/**
 * Every action that changes data saves it on the server. Changes to things that exist show at once and are
 * undone if the server refuses; new things (a task, a message, an agent) appear when the server has made them,
 * so a failure never loses what the person typed.
 */
interface Actions {
  openTask: (taskId: string | null) => void;
  /** Opens the chat beside the work with one agent. */
  openAgentChat: (agentId: string) => void;
  closeAgentChat: () => void;
  /** Opens the chat beside the work with the Opsdesk assistant, from any page. */
  openAssistantChat: () => void;
  closeAssistantChat: () => void;
  /** Remembers the chat an agent's drawer, or a task's Chat tab, is in. Null: its next message starts a new chat. */
  setAgentChat: (slot: string, chatId: string | null) => void;
  /** Opens a file in the viewer, over whatever is open. */
  viewFile: (file: Attachment) => void;
  closeFile: () => void;
  toast: (message: string, tone?: EventTone) => void;
  dismissToast: (id: string) => void;

  /**
   * `sent_back` is for what a stage of a flow left: the comment, which it needs, says what must change, and
   * `stage` which stage does it again (its position; the present one when left out).
   */
  decideApproval: (
    approvalId: string,
    decision: "approved" | "rejected" | "sent_back",
    comment?: string,
    options?: { stage?: number },
  ) => Promise<void>;
  /**
   * `note`: with a retry, what the agent is told; with a skip, why. `answer`: with a skip at a decision the
   * agent could not make, the answer the task goes on with.
   */
  runTaskAction: (taskId: string, action: TaskAction, options?: { note?: string; answer?: string }) => Promise<void>;
  setTaskPriority: (taskId: string, priority: Priority) => Promise<void>;
  addTask: (input: {
    title: string;
    description: string;
    /** Who does it: an agent, or a flow. One of the two. */
    agentId?: string;
    flowId?: string;
    priority: Priority;
    /** Uploaded files the task starts with. */
    files?: Attachment[];
    /** Agents to hand off to after the first one, in order. */
    route?: string[];
  }) => Promise<Saved<string>>;
  /** Puts uploaded files on a task. The agent can read them from its next step on. */
  attachFiles: (taskId: string, files: Attachment[]) => Promise<Saved>;
  /** Takes a file off a task. Unless it is also somewhere else, it is deleted. */
  removeTaskFile: (taskId: string, fileId: string) => Promise<Saved>;

  /** Opens the "Hand off" dialog for a task, or closes it with null. */
  startHandoff: (taskId: string | null) => void;
  /** Moves a task to another agent, who starts it from the top. */
  handoffTask: (taskId: string, toAgentId: string, options?: { note?: string }) => Promise<void>;
  /**
   * Has a completed or rejected task done again from the top, by the agent that has it or by one that worked
   * on it before. The agent is told the note: what should be different this time. `stage`: for a task that
   * goes through a flow, the position of the stage it begins again at.
   */
  runTaskAgain: (taskId: string, options?: { note?: string; agentId?: string; stage?: number }) => Promise<void>;

  /**
   * Sends a message to one or more agents, or to the team designer (`designer`, with no agents). Starts a
   * chat when chatId is null. Gives back the chat's id. `taskId`: the task the message is about.
   */
  sendChat: (
    chatId: string | null,
    input: { text: string; agentIds: string[]; files: Attachment[]; mode?: "each" | "relay"; designer?: boolean; taskId?: string },
  ) => Promise<Saved<string>>;
  deleteChat: (chatId: string) => Promise<void>;
  renameChat: (chatId: string, title: string) => Promise<void>;
  /** Stops an answer that is being written. What was written stays. */
  stopAnswer: (chatId: string, messageId: string) => Promise<void>;
  /** Asks again for an answer that failed or was stopped. It is written anew in the same place. */
  retryAnswer: (chatId: string, messageId: string) => Promise<void>;
  /**
   * Confirms a change the assistant proposed with an answer, or dismisses it. The server does a confirmed
   * change as the person; what it changed arrives like any change made elsewhere. A refusal is given back
   * as its sentence, for the card to show: nothing is toasted.
   */
  decideChange: (chatId: string, messageId: string, changeId: string, decision: "confirm" | "dismiss") => Promise<Saved>;

  addSchedule: (input: {
    title: string;
    description: string;
    /** Who gets the task each time: one of the two. */
    agentId?: string;
    flowId?: string;
    priority: Priority;
    repeat: RepeatRule;
    runNow: boolean;
  }) => Promise<Saved<string>>;
  updateSchedule: (scheduleId: string, patch: Partial<Pick<Schedule, "paused" | "priority" | "repeat">>) => Promise<void>;
  deleteSchedule: (scheduleId: string) => Promise<void>;
  runScheduleNow: (scheduleId: string) => Promise<void>;

  /** Saves a flow: a new one when flowId is null. Gives back its id. The form shows the reason when it fails. */
  saveFlow: (flowId: string | null, draft: FlowDraft) => Promise<Saved<string>>;
  /** Takes a flow away. Its tasks that are under way go on to their end, those that repeat for it stop. */
  removeFlow: (flowId: string) => Promise<Saved>;

  /** Saves the builder's draft: a new agent when agentId is null. Gives back the agent's id. */
  saveAgent: (agentId: string | null, draft: AgentDraft) => Promise<Saved<string>>;
  /** Flips one of an agent's switches. */
  updateAgent: (agentId: string, patch: Partial<Pick<Agent, "enabled" | "paused">>) => Promise<void>;
  moveAgent: (agentId: string, direction: -1 | 1) => Promise<void>;
  /** Moves an agent to where another agent sits, shifting the rest. Board columns follow this order. */
  reorderAgent: (agentId: string, targetId: string) => Promise<void>;

  updateCompany: (patch: Partial<CompanyProfile>, options?: SaveOptions) => Promise<Saved>;
  addDepartment: (name: string) => Promise<Saved<string>>;
  renameDepartment: (id: string, name: string) => Promise<Saved>;
  removeDepartment: (id: string) => Promise<void>;
  updateSettings: (patch: Partial<Omit<Settings, "version">>, options?: SaveOptions) => Promise<Saved>;
  /** Adds an approval rule of the company's own. The form that asked shows the reason when it fails. */
  addApprovalRule: (rule: Omit<ApprovalRule, "id">) => Promise<Saved<string>>;
  removeApprovalRule: (id: string) => Promise<Saved>;
  /** Saves the company's own API key for a provider, in place of the one saved before. The key is not kept here. */
  saveProviderKey: (provider: ModelProvider, key: string) => Promise<Saved>;
  removeProviderKey: (provider: ModelProvider) => Promise<Saved>;
  /** Begins connecting an integration. Gives the provider's sign-in address to send the browser to. */
  connectIntegration: (id: string) => Promise<Saved<string>>;
  disconnectIntegration: (id: string) => Promise<Saved>;
  /** Gets a code to type into Opsdesk Connector on the office computer. The form that asked shows the reason when it fails. */
  newPairingCode: () => Promise<Saved<PairingCode>>;
  /** Removes the office computer. Tally and the local folders read "Not connected" after it. */
  removeOffice: () => Promise<Saved>;

  /** Marks these notifications as read, or every one of the person's when no ids are given. */
  readNotifications: (ids?: string[]) => Promise<void>;
  /** Loads the next page of older notifications. */
  loadOlderNotifications: () => Promise<Saved>;

  /*
   * What live updates bring in: fresh copies, from the server, of things that changed elsewhere (another
   * person, another window, the server itself). `api/live.ts` fetches them and waits for this browser's own
   * saves to the same thing first.
   */
  receiveTasks: (tasks: Task[]) => void;
  /** What the agent does at a task's current step this moment. A step that is over, or not known here yet, is left alone. */
  receiveDoing: (taskId: string, stepId: string, text: string) => void;
  receiveApprovals: (approvals: Approval[]) => void;
  receiveTaskCounts: (counts: TaskCount[]) => void;
  /** The whole list, in the company's order. */
  receiveAgents: (agents: Agent[]) => void;
  /** The whole list. */
  receiveSchedules: (schedules: Schedule[]) => void;
  /** The whole list. */
  receiveFlows: (flows: Flow[]) => void;
  receiveCompany: (company: Company) => void;
  receiveSettings: (settings: Settings) => void;
  receiveIntegrations: (integrations: Integration[]) => void;
  receiveOffice: (office: OfficeComputer | null) => void;
  receiveProviders: (providers: ProviderStatus[]) => void;
  receiveUsage: (usage: Usage) => void;
  /** The newest page, read again. Older ones that were loaded stay. */
  receiveNotifications: (read: NotificationsRead) => void;
  receiveActivity: (event: ActivityEvent) => void;
  /** A chat with its messages. */
  receiveChat: (chat: Chat) => void;
  /**
   * A piece of an answer that is being written: `text` goes at character `at` of the answer. False when the
   * piece does not fit what is shown (some were missed), so the chat has to be read again.
   */
  receiveChatDelta: (chatId: string, messageId: string, at: number, text: string) => boolean;
  forgetChat: (chatId: string) => void;
  /** Members, roles or invitations changed. */
  teamChanged: () => void;
  /** A note of the company's knowledge was added, changed, suggested, decided or removed. */
  knowledgeChanged: () => void;
  /** An agent suggested an improvement, or a person decided one. */
  improvementChanged: () => void;
  /** A skill was added, changed or removed. */
  skillChanged: () => void;
  /** An MCP server was added, changed or removed, or needs a person. */
  serverChanged: () => void;
  /** A proposed team of agents changed, here or elsewhere: the page that shows one reads it again. */
  teamPlanChanged: () => void;
  setLive: (status: LiveStatus) => void;

  /*
   * Older rows, read on request. They only add what is not loaded yet: what is on screen is kept current by
   * the actions and the live updates, and may be newer than a page that was read a moment ago.
   */
  addTasks: (tasks: Task[]) => void;
  addApprovals: (approvals: Approval[]) => void;
  /** Loads the next page of finished tasks. */
  loadOlderTasks: () => Promise<Saved>;
  /** Asks the server for tasks with this text, so that ones older than the loaded pages are found too. */
  findTasks: (text: string, signal: AbortSignal) => Promise<void>;

  /** Replaces everything with a company's data, fresh from the API. */
  hydrate: (workspaceId: string, workspace: Workspace) => void;
  /** Asks for the company's data again: the server said a row is not what this browser shows. */
  reload: () => void;
  setTaskLog: (taskId: string, log: TaskEvent[]) => void;
  setChatMessages: (chatId: string, messages: ChatMessage[]) => void;
}

type State = Workspace & {
  /** The company whose data is loaded. Null until the first load finishes. */
  workspaceId: string | null;
  /** Goes up each time the data should be fetched again. `WorkspaceGate` watches it. */
  reloads: number;
  /** Goes up when the team changed elsewhere. The team panel watches it. */
  teamChanges: number;
  /** Goes up when the company's knowledge changed elsewhere. The knowledge panel watches it. */
  knowledgeChanges: number;
  /** Goes up when an improvement was suggested or decided elsewhere. The improvements panel watches it. */
  improvementChanges: number;
  /** Go up when a skill or an MCP server changed elsewhere. The screens that list them watch these. */
  skillChanges: number;
  serverChanges: number;
  teamPlanChanges: number;
  /** The live connection: changes made elsewhere arrive while it is `live`. `off` before a company has loaded. */
  live: LiveStatus;
  drawerTaskId: string | null;
  /** The chat beside the work: the agent it is with. Null: closed. */
  agentChat: { agentId: string } | null;
  /** Whether the chat beside the work with the Opsdesk assistant is open. Its chat is `agentChatIds.assistant`. */
  assistantChat: boolean;
  /**
   * The chat each agent's drawer goes on in, for as long as this page is open. A task's Chat tab has one of
   * its own, under the agent's and the task's ids together.
   */
  agentChatIds: Record<string, string>;
  handoffTaskId: string | null;
  /** The file in the viewer. Null: closed. */
  viewing: Attachment | null;
  toasts: Toast[];
} & Actions;

const DEFAULT_STATUS_LABELS: Settings["statusLabels"] = {
  queued: "Queued",
  running: "Running",
  waiting_approval: "Waiting for approval",
  paused: "Paused",
  completed: "Completed",
  failed: "Failed",
  rejected: "Rejected",
  cancelled: "Cancelled",
};

/** What the store holds before a company has loaded. Screens are not shown in this state. */
export const emptyWorkspace = (): Workspace => ({
  company: {
    id: "",
    name: "",
    industry: "",
    location: "",
    timezone: "Asia/Kolkata",
    currency: "INR",
    departments: [],
    user: { name: "", role: "", email: "" },
    version: 0,
  },
  agents: [],
  tasks: [],
  olderTasks: null,
  taskCounts: [],
  approvals: [],
  activity: [],
  integrations: [],
  office: null,
  providers: [],
  settings: {
    statusLabels: DEFAULT_STATUS_LABELS,
    approvalRules: [],
    notifications: { approvals: true, failures: true, dailyDigest: false, integrationAlerts: true, usage: true },
    defaultProvider: "claude",
    enabledProviders: { claude: true, openai: false, gemini: false },
    billingMode: "managed",
    fileRetentionDays: null,
    hierarchy: false,
    version: 0,
  },
  usage: {
    month: "",
    periodLabel: "",
    nextPeriod: "",
    current: true,
    months: [],
    plan: { name: "", actionsIncluded: null, atLimit: "continue" },
    actionsUsed: 0,
    actionsLimit: null,
    stopped: false,
    tokensIn: 0,
    tokensOut: 0,
    cost: 0,
    ownKeyCost: 0,
    byAgent: [],
    byDay: [],
    byModel: [],
    byConnection: [],
  },
  chats: [],
  schedules: [],
  flows: [],
  notifications: [],
  olderNotifications: null,
  unread: 0,
});

const nowIso = () => new Date().toISOString();

/** Rupees on screen, paise on the wire. */
const paise = (rupees: number | undefined) => (rupees === undefined ? null : Math.round(rupees * 100));

const same = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((value, index) => value === b[index]);

/** What to send for a rule that was edited: its id and the fields that differ. Null when nothing does. */
function ruleChange(stored: ApprovalRule, rule: ApprovalRule): Schemas["ApprovalRuleUpdate"] | null {
  const change: Schemas["ApprovalRuleUpdate"] = { id: rule.id };
  if (stored.label !== rule.label) change.label = rule.label;
  if (stored.detail !== rule.detail) change.detail = rule.detail;
  if (stored.enabled !== rule.enabled) change.enabled = rule.enabled;
  if (!same(stored.actions, rule.actions)) change.actions = rule.actions;
  // Null is a value here: it takes the amount out of the rule.
  if (stored.threshold !== rule.threshold) change.thresholdMinor = paise(rule.threshold);
  if (stored.parties !== rule.parties) change.parties = rule.parties;
  if (!same(stored.partyNames, rule.partyNames)) change.partyNames = rule.partyNames;
  if (stored.approver !== rule.approver) change.approver = rule.approver;
  if (stored.approvalsNeeded !== rule.approvalsNeeded) change.approvalsNeeded = rule.approvalsNeeded;
  return Object.keys(change).length > 1 ? change : null;
}

const PRIORITY_LABEL: Record<Priority, string> = { low: "Low", medium: "Medium", high: "High", urgent: "Urgent" };

/** Where a decision leaves the task, until the server's answer is here. */
const AFTER_DECISION = { approved: "running", rejected: "rejected", sent_back: "queued" } as const;

const AFTER_ACTION: Record<TaskAction, { status: Task["status"]; toast: string }> = {
  pause: { status: "paused", toast: "Task paused" },
  resume: { status: "running", toast: "Task resumed" },
  retry: { status: "running", toast: "Retry started" },
  skip: { status: "running", toast: "The task goes on" },
  cancel: { status: "cancelled", toast: "Task cancelled" },
};

const toGraph = (workflow: Workflow): Schemas["WorkflowGraph"] => ({
  nodes: workflow.nodes.map((node) => ({
    id: node.id,
    kind: node.kind,
    x: node.x,
    y: node.y,
    title: node.title,
    description: node.description,
    config: node.config,
    branches: node.branches ?? null,
    showOnNode: node.showOnNode ?? null,
  })),
  edges: workflow.edges.map((edge) => ({ id: edge.id, source: edge.source, target: edge.target, sourceHandle: edge.sourceHandle ?? null })),
});

const toRepeat = (rule: RepeatRule): Schemas["RepeatRuleIn"] => ({
  every: rule.every,
  time: rule.time,
  // Only the day the rule uses: a weekly rule has no day of the month.
  weekday: rule.every === "week" ? (rule.weekday ?? null) : null,
  monthDay: rule.every === "month" ? (rule.monthDay ?? null) : null,
});

/** The rows that are not listed yet. */
function missing<T extends { id: string }>(list: T[], rows: T[]): T[] {
  const known = new Set(list.map((row) => row.id));
  return rows.filter((row) => !known.has(row.id));
}

/** Replaces the rows that are already listed and puts new ones first. */
function upsert<T extends { id: string }>(list: T[], rows: T[]): T[] {
  const incoming = new Map(rows.map((row) => [row.id, row]));
  const known = new Set(list.map((row) => row.id));
  return [...rows.filter((row) => !known.has(row.id)), ...list.map((row) => incoming.get(row.id) ?? row)];
}

const byName = (a: Flow, b: Flow) => a.name.localeCompare(b.name);

const byNextRun = (a: Schedule, b: Schedule) => a.nextRunAt.localeCompare(b.nextRunAt);

/*
 * Saves to one thing go out one at a time, in the order they were made. Each needs what the one before it
 * returned (the new version number), and replies that arrive out of order would leave an older state on screen.
 */
const queues = new Map<string, Promise<unknown>>();
/** What the server last confirmed for a thing that has saves on their way. A failed save goes back to this. */
const confirmed = new Map<string, unknown>();
/** How many saves to a thing are queued or on their way. */
const waiting = new Map<string, number>();

function inOrder<T>(key: string, work: () => Promise<T>): Promise<T> {
  waiting.set(key, (waiting.get(key) ?? 0) + 1);
  const turn = (queues.get(key) ?? Promise.resolve()).then(work, work);
  const settled = turn
    .catch(() => undefined)
    .then(() => {
      const left = (waiting.get(key) ?? 1) - 1;
      if (left > 0) {
        waiting.set(key, left);
      } else {
        waiting.delete(key);
        confirmed.delete(key);
        if (queues.get(key) === settled) queues.delete(key);
      }
    });
  queues.set(key, settled);
  return turn;
}

const matching = (prefixes: string[]) => [...waiting.keys()].filter((key) => prefixes.some((prefix) => key.startsWith(prefix)));

/** Whether a save to a thing whose key starts with one of these is queued or on its way ("task:", "settings"). */
export const saving = (...prefixes: string[]) => matching(prefixes).length > 0;

/**
 * Resolves when no such save is left. Live updates wait for this before they fetch a thing again: what a save
 * returns is at least as new, and a copy fetched in between would undo, on screen, the change the person just made.
 */
export async function savesSettled(...prefixes: string[]): Promise<void> {
  for (let keys = matching(prefixes); keys.length > 0; keys = matching(prefixes)) {
    await Promise.all(keys.map((key) => queues.get(key)));
  }
}

export const useStore = create<State>()((set, get) => {
  const ok = <T>(value: T): Saved<T> => ({ ok: true, value });

  /** Says what went wrong. When the server no longer has the row as shown, also loads the company's data again. */
  const failed = (error: unknown, { quiet }: SaveOptions = {}): Saved<never> => {
    const message = errorMessage(error);
    if (!quiet) get().toast(message, "failure");
    if (error instanceof ApiError && error.outOfDate) get().reload();
    return { ok: false, message, error };
  };

  /** Changes one message of a chat that is shown. */
  const patchMessage = (chatId: string, messageId: string, change: Partial<ChatMessage>) =>
    set((s) => ({
      chats: s.chats.map((c) =>
        c.id === chatId ? { ...c, messages: c.messages.map((m) => (m.id === messageId ? { ...m, ...change } : m)) } : c,
      ),
    }));

  /**
   * Changes one thing: shows the change at once, saves it, then shows what the server stored. If the save
   * fails, the thing goes back to what the server last confirmed and the person is told why.
   *
   * `send` gets the last confirmed copy, for the version number it has to send back.
   */
  async function edit<E>(spec: {
    key: string;
    read: () => E | undefined;
    write: (value: E) => void;
    change: (value: E) => E;
    send: (current: E) => Promise<E>;
    quiet?: boolean;
  }): Promise<Saved> {
    const { key, read, write, change, send } = spec;
    const shown = read();
    if (shown === undefined) return failed(new ApiError(404, "not-found", "We couldn't find that. It may have been removed."), spec);
    if (!waiting.has(key)) confirmed.set(key, shown);
    write(change(shown));

    return inOrder(key, async () => {
      try {
        const stored = await send(confirmed.get(key) as E);
        confirmed.set(key, stored);
        // While later changes wait their turn (also ones made while this one was on its way), the screen
        // keeps showing them. The last reply settles it.
        if (waiting.get(key) === 1) write(stored);
        return ok(undefined);
      } catch (error) {
        write(confirmed.get(key) as E);
        return failed(error, spec);
      }
    });
  }

  const putTasks = (tasks: Task[]) => set((s) => ({ tasks: upsert(s.tasks, tasks) }));
  const putApprovals = (approvals: Approval[]) => set((s) => ({ approvals: upsert(s.approvals, approvals) }));
  const putSchedules = (schedules: Schedule[]) => set((s) => ({ schedules: upsert(s.schedules, schedules).sort(byNextRun) }));
  const putFlow = (flow: Flow) => set((s) => ({ flows: [...s.flows.filter((f) => f.id !== flow.id), flow].sort(byName) }));
  const putAgent = (agent: Agent) => set((s) => ({ agents: [...s.agents.filter((a) => a.id !== agent.id), agent] }));

  const taskSpec = (taskId: string) => ({
    key: `task:${taskId}`,
    read: () => get().tasks.find((t) => t.id === taskId),
    write: (task: Task) => set((s) => ({ tasks: s.tasks.map((t) => (t.id === taskId ? task : t)) })),
  });

  const agentSpec = (agentId: string) => ({
    key: `agent:${agentId}`,
    read: () => get().agents.find((a) => a.id === agentId),
    write: (agent: Agent) => set((s) => ({ agents: s.agents.map((a) => (a.id === agentId ? agent : a)) })),
  });

  const saveOrder = () =>
    inOrder("agents:order", async () => {
      try {
        // The order on screen when this save's turn comes: several quick moves end in one final order.
        await api.orderAgents(get().agents.map((a) => a.id));
      } catch (error) {
        failed(error);
        // The screen no longer matches the server, and only the server knows the saved order.
        if (!(error instanceof ApiError && error.outOfDate)) get().reload();
      }
    });

  return {
    ...emptyWorkspace(),
    workspaceId: null,
    reloads: 0,
    teamChanges: 0,
    knowledgeChanges: 0,
    improvementChanges: 0,
    skillChanges: 0,
    serverChanges: 0,
    teamPlanChanges: 0,
    live: "off",
    drawerTaskId: null,
    agentChat: null,
    assistantChat: false,
    agentChatIds: {},
    handoffTaskId: null,
    viewing: null,
    toasts: [],

    openTask: (taskId) => set({ drawerTaskId: taskId }),
    openAgentChat: (agentId) => set({ agentChat: { agentId }, assistantChat: false }),
    closeAgentChat: () => set({ agentChat: null }),
    openAssistantChat: () => set({ assistantChat: true, agentChat: null }),
    closeAssistantChat: () => set({ assistantChat: false }),
    setAgentChat: (slot, chatId) =>
      set((s) => {
        const { [slot]: _before, ...others } = s.agentChatIds;
        return { agentChatIds: chatId ? { ...others, [slot]: chatId } : others };
      }),

    viewFile: (file) => set({ viewing: file }),
    closeFile: () => set({ viewing: null }),

    toast: (message, tone = "success") => set((s) => ({ toasts: [...s.toasts.slice(-2), { id: uid("toast"), tone, message }] })),

    dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),

    decideApproval: async (approvalId, decision, comment, { stage } = {}) => {
      const approval = get().approvals.find((a) => a.id === approvalId);
      if (!approval || approval.status !== "pending") return;
      const note = comment?.trim() || undefined;
      const before = get().tasks.find((t) => t.id === approval.taskId);
      const title = before?.title ?? approval.action;

      // A request that needs two people stays open after the first yes, and so does its task.
      const more = decision === "approved" && approval.decisions.filter((d) => d.approved).length + 1 < approval.needed;
      if (!more) putApprovals([{ ...approval, status: decision, decidedAt: nowIso(), comment: note }]);
      const result = await edit<Task>({
        ...taskSpec(approval.taskId),
        change: (task) => (more ? task : { ...task, status: AFTER_DECISION[decision], etaMinutes: undefined }),
        send: async () => {
          const body = { decision, comment: note ?? null, ...(stage !== undefined && { stage }) };
          const reply = await api.decideApproval(approvalId, body);
          putApprovals(reply.approvals.map(toApproval));
          return toTaskDetail(reply.task);
        },
      });
      if (!result.ok) {
        putApprovals([approval]);
        return;
      }
      if (more) get().toast(`Approved: ${title}. It needs a second person.`, "info");
      else if (decision === "sent_back") get().toast(`Sent back: ${title}`, "info");
      else get().toast(decision === "approved" ? `Approved: ${title}` : `Rejected: ${title}`, decision === "approved" ? "success" : "info");
    },

    setTaskPriority: async (taskId, priority) => {
      const task = get().tasks.find((t) => t.id === taskId);
      if (!task || task.priority === priority) return;
      const result = await edit<Task>({
        ...taskSpec(taskId),
        change: (t) => ({ ...t, priority }),
        send: async () => toTaskDetail(await api.updateTask(taskId, { priority })),
      });
      if (result.ok) get().toast(`Priority set to ${PRIORITY_LABEL[priority]}`, "info");
    },

    runTaskAction: async (taskId, action, { note, answer } = {}) => {
      const task = get().tasks.find((t) => t.id === taskId);
      if (!task) return;
      const after = AFTER_ACTION[action];
      // Cancelling a task that waits for approval closes its request too.
      const closing = action === "cancel" ? get().approvals.filter((a) => a.taskId === taskId && a.status === "pending") : [];
      putApprovals(closing.map((a) => ({ ...a, status: "rejected", decidedAt: nowIso() })));

      const result = await edit<Task>({
        ...taskSpec(taskId),
        change: (t) => ({ ...t, status: after.status, etaMinutes: undefined, stopped: undefined }),
        send: async () => {
          const reply = await api.actOnTask(taskId, { action, ...(note?.trim() && { note: note.trim() }), ...(answer && { answer }) });
          putApprovals(reply.approvals.map(toApproval));
          return toTaskDetail(reply.task);
        },
      });
      if (result.ok) get().toast(after.toast, "info");
      else putApprovals(closing);
    },

    addTask: async ({ title, description, agentId, flowId, priority, files = [], route = [] }) => {
      try {
        const who = flowId ? { flowId } : { agentId, route };
        const body = { title, description, ...who, priority, files: files.map((file) => file.id) };
        const task = toTaskDetail(await api.createTask(body));
        putTasks([task]);
        get().toast(`Task added to the queue: ${task.title}`);
        return ok(task.id);
      } catch (error) {
        return failed(error, { quiet: true });
      }
    },

    attachFiles: (taskId, files) =>
      edit<Task>({
        ...taskSpec(taskId),
        change: (t) => {
          const have = new Set((t.attachments ?? []).map((file) => file.id));
          return { ...t, attachments: [...(t.attachments ?? []), ...files.filter((file) => !have.has(file.id))] };
        },
        send: async () =>
          toTaskDetail(
            await api.attachFiles(
              taskId,
              files.map((file) => file.id),
            ),
          ),
      }),

    removeTaskFile: (taskId, fileId) =>
      edit<Task>({
        ...taskSpec(taskId),
        change: (t) => {
          const left = (t.attachments ?? []).filter((file) => file.id !== fileId);
          return { ...t, attachments: left.length ? left : undefined };
        },
        send: async () => toTaskDetail(await api.removeTaskFile(taskId, fileId)),
      }),

    sendChat: async (chatId, { text, agentIds, files, mode = "each", designer = false, taskId }) => {
      const body: Schemas["ChatSend"] = { text: text.trim(), agentIds, files: files.map((file) => file.id), mode, designer };
      if (taskId) body.taskId = taskId;
      const pendingId = uid("pending");
      if (chatId) {
        // In a chat that is open, the message shows at once.
        const mine: ChatMessage = {
          id: pendingId,
          at: nowIso(),
          role: "user",
          text: body.text,
          state: "done",
          agentIds,
          designer: designer || undefined,
          // Written to nobody in particular, it is for the Opsdesk assistant.
          assistant: (!designer && agentIds.length === 0) || undefined,
          aboutTaskId: taskId,
          attachments: files.length ? files : undefined,
          pending: true,
        };
        set((s) => ({ chats: s.chats.map((c) => (c.id === chatId ? { ...c, messages: [...c.messages, mine] } : c)) }));
      }
      try {
        // Messages to one chat go out in order. Live updates of the chat wait until they are through.
        const sent = await (chatId ? inOrder(`chat:${chatId}`, () => api.sendChatMessage(chatId, body)) : api.sendChatMessage(null, body));
        // The reply holds the message and an empty answer for each agent that will write one. The answers
        // arrive piece by piece (receiveChatDelta).
        const messages = toChatMessages(sent.messages);
        const added = new Set(messages.map((m) => m.id));
        set((s) => {
          const open = s.chats.find((c) => c.id === sent.chat.id);
          const earlier = (open?.messages ?? []).filter((m) => m.id !== pendingId && !added.has(m.id));
          const chat: Chat = {
            ...toChat(sent.chat),
            messages: [...earlier, ...messages],
            messagesLoaded: open ? open.messagesLoaded : true,
          };
          return { chats: [chat, ...s.chats.filter((c) => c.id !== chat.id)] };
        });
        return ok(sent.chat.id);
      } catch (error) {
        if (chatId) {
          set((s) => ({
            chats: s.chats.map((c) => (c.id === chatId ? { ...c, messages: c.messages.filter((m) => m.id !== pendingId) } : c)),
          }));
        }
        // The composer puts the words back and shows why, so nothing typed is lost.
        return failed(error, { quiet: true });
      }
    },

    deleteChat: async (chatId) => {
      const index = get().chats.findIndex((c) => c.id === chatId);
      const chat = get().chats[index];
      if (!chat) return;
      set((s) => ({ chats: s.chats.filter((c) => c.id !== chatId) }));
      try {
        await api.deleteChat(chatId);
      } catch (error) {
        set((s) => ({ chats: [...s.chats.slice(0, index), chat, ...s.chats.slice(index)] }));
        failed(error);
      }
    },

    renameChat: async (chatId, title) => {
      const before = get().chats.find((c) => c.id === chatId)?.title;
      const next = title.trim();
      if (before === undefined || !next || next === before) return;
      const show = (shown: string) => set((s) => ({ chats: s.chats.map((c) => (c.id === chatId ? { ...c, title: shown } : c)) }));
      show(next);
      try {
        show((await inOrder(`chat:${chatId}`, () => api.renameChat(chatId, next))).title);
      } catch (error) {
        show(before);
        failed(error);
      }
    },

    stopAnswer: async (chatId, messageId) => {
      const shown = get()
        .chats.find((c) => c.id === chatId)
        ?.messages.find((m) => m.id === messageId);
      if (shown?.state !== "writing") return;
      // Shown at once: the pieces that are still on their way are left out from here on.
      patchMessage(chatId, messageId, { state: "stopped" });
      try {
        const [stored] = toChatMessages([await inOrder(`chat:${chatId}`, () => api.stopChatAnswer(chatId, messageId))]);
        // Stopped: the text that was written is read once the server has saved the last of it (chat.message).
        // Anything else: the answer had ended before the stop arrived.
        if (stored && stored.state !== "stopped") patchMessage(chatId, messageId, stored);
      } catch (error) {
        patchMessage(chatId, messageId, { state: "writing" });
        failed(error);
      }
    },

    retryAnswer: async (chatId, messageId) => {
      try {
        const [stored] = toChatMessages([await inOrder(`chat:${chatId}`, () => api.retryChatAnswer(chatId, messageId))]);
        if (stored) patchMessage(chatId, messageId, stored);
      } catch (error) {
        failed(error);
      }
    },

    decideChange: async (chatId, messageId, changeId, decision) => {
      try {
        const send = decision === "confirm" ? api.confirmChatChange : api.dismissChatChange;
        const stored = toChatChange(await inOrder(`chat:${chatId}`, () => send(chatId, changeId)));
        const shown = get()
          .chats.find((c) => c.id === chatId)
          ?.messages.find((m) => m.id === messageId);
        if (shown?.changes) patchMessage(chatId, messageId, { changes: shown.changes.map((c) => (c.id === changeId ? stored : c)) });
        return ok(undefined);
      } catch (error) {
        // No reload: what is out of date is what the assistant read, not this screen. The card says why.
        return { ok: false, message: errorMessage(error), error };
      }
    },

    startHandoff: (taskId) => set({ handoffTaskId: taskId }),

    handoffTask: async (taskId, toAgentId, { note } = {}) => {
      const task = get().tasks.find((t) => t.id === taskId);
      const to = get().agents.find((a) => a.id === toAgentId);
      if (!task || !to || task.agentId === toAgentId) return;
      if (task.status === "cancelled") return;
      if (task.status === "waiting_approval") {
        get().toast("Approve or reject the pending request before handing this task off", "info");
        return;
      }
      const result = await edit<Task>({
        ...taskSpec(taskId),
        change: (t) => ({ ...t, agentId: toAgentId, status: "queued", progress: 0, failure: undefined, etaMinutes: undefined }),
        send: async () => toTaskDetail(await api.handOffTask(taskId, { toAgentId, note: note?.trim() || null })),
      });
      if (result.ok) get().toast(`Handed to ${to.name}`, "info");
    },

    runTaskAgain: async (taskId, { note, agentId, stage } = {}) => {
      const task = get().tasks.find((t) => t.id === taskId);
      if (!task || (task.status !== "completed" && task.status !== "rejected")) return;
      const begin = task.stages?.find((one) => one.position === (stage ?? 0));
      const by = get().agents.find((a) => a.id === (begin?.agentId ?? agentId ?? task.agentId));
      if (!by) return;
      const result = await edit<Task>({
        ...taskSpec(taskId),
        change: (t) => ({ ...t, agentId: by.id, status: "queued", progress: 0, failure: undefined, etaMinutes: undefined }),
        send: async () => {
          const from = begin ? { stage: begin.position } : { agentId: by.id === task.agentId ? null : by.id };
          return toTaskDetail(await api.runTaskAgain(taskId, { note: note?.trim() || null, ...from }));
        },
      });
      if (result.ok) get().toast(`${by.name} is doing it again`, "info");
    },

    saveFlow: (flowId, draft) =>
      // One at a time, so a second save sends the version the first one was given.
      inOrder(`flow:${flowId ?? "new"}`, async () => {
        const body = {
          name: draft.name,
          purpose: draft.purpose,
          takesArrivals: draft.takesArrivals,
          stages: draft.stages.map(({ looks, checks, ...stage }) => ({ ...stage, looks: looks ?? null, checks: checks ?? null })),
        };
        try {
          const saving = flowId === null ? api.createFlow(body) : api.updateFlow(flowId, { ...body, version: draft.version });
          const flow = toFlow(await saving);
          putFlow(flow);
          get().toast(flowId === null ? `${flow.name} is ready for tasks` : `${flow.name} saved`);
          return ok(flow.id);
        } catch (error) {
          return failed(error, { quiet: true });
        }
      }),

    removeFlow: async (flowId) => {
      const flow = get().flows.find((one) => one.id === flowId);
      if (!flow) return ok(undefined);
      set((s) => ({ flows: s.flows.filter((one) => one.id !== flowId) }));
      try {
        await inOrder(`flow:${flowId}`, () => api.removeFlow(flowId));
        set((s) => ({ schedules: s.schedules.filter((schedule) => schedule.flowId !== flowId) }));
        get().toast(`${flow.name} removed`, "info");
        return ok(undefined);
      } catch (error) {
        putFlow(flow);
        return failed(error);
      }
    },

    addSchedule: async ({ repeat, ...input }) => {
      try {
        const run = await api.createSchedule({ ...input, repeat: toRepeat(repeat) });
        const [schedule] = run.schedules.map(toSchedule);
        putSchedules(run.schedules.map(toSchedule));
        putTasks(run.tasks.map(toTaskDetail));
        if (schedule) get().toast(`${describeRule(schedule.repeat)}. Next: ${describeWhenInline(schedule.nextRunAt)}`);
        return ok(schedule?.id ?? "");
      } catch (error) {
        return failed(error, { quiet: true });
      }
    },

    updateSchedule: async (scheduleId, patch) => {
      await edit<Schedule>({
        key: `schedule:${scheduleId}`,
        read: () => get().schedules.find((sc) => sc.id === scheduleId),
        write: (schedule) => set((s) => ({ schedules: s.schedules.map((sc) => (sc.id === scheduleId ? schedule : sc)) })),
        change: (schedule) => ({ ...schedule, ...patch }),
        send: async () =>
          toSchedule(
            await api.updateSchedule(scheduleId, {
              paused: patch.paused ?? null,
              priority: patch.priority ?? null,
              repeat: patch.repeat ? toRepeat(patch.repeat) : null,
            }),
          ),
      });
    },

    deleteSchedule: async (scheduleId) => {
      const schedule = get().schedules.find((sc) => sc.id === scheduleId);
      if (!schedule) return;
      set((s) => ({ schedules: s.schedules.filter((sc) => sc.id !== scheduleId) }));
      try {
        await api.deleteSchedule(scheduleId);
      } catch (error) {
        putSchedules([schedule]);
        failed(error);
      }
    },

    runScheduleNow: async (scheduleId) => {
      try {
        const run = await api.runSchedule(scheduleId);
        putSchedules(run.schedules.map(toSchedule));
        putTasks(run.tasks.map(toTaskDetail));
        for (const task of run.tasks) {
          const agent = get().agents.find((a) => a.id === task.agentId);
          const queue = task.flow ? `the flow “${task.flow.name}”` : agent ? `${agent.name}'s queue` : "the queue";
          get().toast(`Added “${task.title}” to ${queue}`);
        }
      } catch (error) {
        failed(error);
      }
    },

    saveAgent: async (agentId, draft) => {
      const fields = {
        name: draft.name,
        description: draft.description,
        departmentId: draft.departmentId,
        enabled: draft.enabled,
        provider: draft.provider,
        approvalPolicy: draft.approvalPolicy,
        tools: draft.tools,
        skills: draft.skills,
        servers: draft.servers,
        files: draft.files.map((file) => file.id),
        icon: draft.icon,
        hue: draft.hue,
        workflow: draft.workflow ? toGraph(draft.workflow) : null,
      };
      if (agentId === null) {
        try {
          const reply = await api.createAgent(fields);
          putAgent(toAgent(reply.agent, reply.workflow ?? undefined));
          get().toast(`${reply.agent.name} added`);
          return ok(reply.agent.id);
        } catch (error) {
          return failed(error, { quiet: true });
        }
      }
      // No change on screen until the server has it: the builder keeps the draft, and shows what to fix.
      const result = await edit<Agent>({
        ...agentSpec(agentId),
        change: (agent) => agent,
        send: async (agent) => {
          const purpose = draft.description || agent.purpose;
          const reply = await api.updateAgent(agentId, { ...fields, purpose, version: agent.version });
          return toAgent(reply.agent, reply.workflow ?? undefined);
        },
        quiet: true,
      });
      if (!result.ok) return result;
      get().toast(`${draft.name} saved`);
      return ok(agentId);
    },

    updateAgent: async (agentId, patch) => {
      await edit<Agent>({
        ...agentSpec(agentId),
        change: (agent) => ({ ...agent, ...patch }),
        send: async (agent) => {
          const reply = await api.updateAgent(agentId, { ...patch, version: agent.version });
          return toAgent(reply.agent, reply.workflow ?? undefined);
        },
      });
    },

    moveAgent: async (agentId, direction) => {
      const agents = get().agents;
      const from = agents.findIndex((a) => a.id === agentId);
      const to = from + direction;
      const moving = agents[from];
      if (!moving || to < 0 || to >= agents.length) return;
      const next = agents.filter((a) => a.id !== agentId);
      next.splice(to, 0, moving);
      set({ agents: next });
      await saveOrder();
    },

    reorderAgent: async (agentId, targetId) => {
      const agents = get().agents;
      const from = agents.findIndex((a) => a.id === agentId);
      const to = agents.findIndex((a) => a.id === targetId);
      const moving = agents[from];
      if (!moving || to < 0 || from === to) return;
      const next = agents.filter((a) => a.id !== agentId);
      next.splice(to, 0, moving);
      set({ agents: next });
      await saveOrder();
    },

    updateCompany: (patch, options) =>
      edit<Company>({
        key: "company",
        read: () => get().company,
        write: (company) => set({ company }),
        change: (company) => ({ ...company, ...patch }),
        send: async (company) => {
          const reply = await api.updateCompany({ ...patch, version: company.version });
          const profile = { name: reply.name, industry: reply.industry, location: reply.location, timezone: reply.timezone };
          // The company switcher in the header reads the name from the session.
          useSession.setState((s) => ({
            memberships: s.memberships.map((m) => (m.company.id === reply.id ? { ...m, company: { ...m.company, ...profile } } : m)),
          }));
          return { ...get().company, ...profile, version: reply.version };
        },
        quiet: options?.quiet,
      }),

    addDepartment: async (name) => {
      try {
        const department = await api.addDepartment(name);
        set((s) => ({ company: { ...s.company, departments: [...s.company.departments, department] } }));
        get().toast(`${department.name} department added`);
        return ok(department.id);
      } catch (error) {
        return failed(error, { quiet: true });
      }
    },

    renameDepartment: (id, name) => {
      const write = (department: Department) =>
        set((s) => ({ company: { ...s.company, departments: s.company.departments.map((d) => (d.id === id ? department : d)) } }));
      return edit<Department>({
        key: `department:${id}`,
        read: () => get().company.departments.find((d) => d.id === id),
        write,
        change: (department) => ({ ...department, name }),
        send: () => api.renameDepartment(id, name),
        quiet: true,
      });
    },

    removeDepartment: async (id) => {
      const departments = get().company.departments;
      const department = departments.find((d) => d.id === id);
      if (!department) return;
      set((s) => ({ company: { ...s.company, departments: s.company.departments.filter((d) => d.id !== id) } }));
      try {
        await api.removeDepartment(id);
        get().toast(`${department.name} department removed`, "info");
      } catch (error) {
        set((s) => ({ company: { ...s.company, departments } }));
        failed(error);
      }
    },

    saveProviderKey: async (provider, key) => {
      try {
        const reply = await inOrder(`providers:${provider}`, () => api.saveProviderKey(provider, key));
        set({ providers: reply.map(toProvider) });
        get().toast(`${PROVIDER_LABEL[provider]} API key saved`);
        return ok(undefined);
      } catch (error) {
        // The field stays open with the key in it, and shows the reason itself.
        return failed(error, { quiet: true });
      }
    },

    connectIntegration: async (id) => {
      try {
        return ok((await api.connectIntegration(id)).url);
      } catch (error) {
        return failed(error);
      }
    },

    newPairingCode: async () => {
      try {
        const reply = await api.newPairingCode();
        return ok({ code: reply.code, expiresAt: reply.expiresAt });
      } catch (error) {
        return failed(error, { quiet: true });
      }
    },

    removeOffice: async () => {
      const office = get().office;
      if (!office) return ok(undefined);
      try {
        await inOrder("office", () => api.removeDevice(office.id));
        // The integrations that came with it follow with their own event; shown at once here.
        set((s) => ({
          office: null,
          integrations: s.integrations.map((one) =>
            one.way === "computer" ? { ...one, status: "not_connected" as const, account: undefined, note: undefined } : one,
          ),
        }));
        get().toast(`${office.name} removed`, "info");
        return ok(undefined);
      } catch (error) {
        return failed(error);
      }
    },

    disconnectIntegration: async (id) => {
      try {
        const reply = toIntegration(await inOrder(`integration:${id}`, () => api.disconnectIntegration(id)));
        set((s) => ({ integrations: s.integrations.map((one) => (one.id === id ? reply : one)) }));
        get().toast(`${reply.name} disconnected`, "info");
        return ok(undefined);
      } catch (error) {
        return failed(error);
      }
    },

    removeProviderKey: async (provider) => {
      try {
        const reply = await inOrder(`providers:${provider}`, () => api.removeProviderKey(provider));
        set({ providers: reply.map(toProvider) });
        get().toast(`${PROVIDER_LABEL[provider]} API key removed`, "info");
        return ok(undefined);
      } catch (error) {
        return failed(error);
      }
    },

    updateSettings: (patch, options) =>
      edit<Settings>({
        key: "settings",
        read: () => get().settings,
        write: (settings) => set({ settings }),
        change: (settings) => ({ ...settings, ...patch }),
        send: async (settings) => {
          const labels = Object.entries(patch.statusLabels ?? {}).filter(
            ([status, label]) => settings.statusLabels[status as Task["status"]] !== label,
          );
          const rules = (patch.approvalRules ?? []).flatMap((rule) => {
            const stored = settings.approvalRules.find((r) => r.id === rule.id);
            const change = stored ? ruleChange(stored, rule) : null;
            return change ? [change] : [];
          });
          const reply = await api.updateSettings({
            version: settings.version,
            statusLabels: labels.length ? Object.fromEntries(labels) : null,
            notifications: patch.notifications ?? null,
            defaultProvider: patch.defaultProvider ?? null,
            enabledProviders: patch.enabledProviders ?? null,
            billingMode: patch.billingMode ?? null,
            // Null is a value here ("until somebody removes them"), so it is sent only when it was changed.
            ...("fileRetentionDays" in patch ? { fileRetentionDays: patch.fileRetentionDays } : {}),
            approvalRules: rules.length ? rules : null,
          });
          return toSettings(reply);
        },
        quiet: options?.quiet,
      }),

    addApprovalRule: async (rule) => {
      try {
        const reply = await api.addApprovalRule({
          version: get().settings.version,
          label: rule.label,
          detail: rule.detail,
          enabled: rule.enabled,
          actions: rule.actions,
          thresholdMinor: paise(rule.threshold),
          parties: rule.parties,
          partyNames: rule.partyNames,
          approver: rule.approver,
          approvalsNeeded: rule.approvalsNeeded,
        });
        const settings = toSettings(reply);
        set({ settings });
        get().toast("Approval rule added");
        return ok(settings.approvalRules[settings.approvalRules.length - 1]?.id ?? "");
      } catch (error) {
        return failed(error, { quiet: true });
      }
    },

    removeApprovalRule: async (id) => {
      const rule = get().settings.approvalRules.find((r) => r.id === id);
      const result = await edit<Settings>({
        key: "settings",
        read: () => get().settings,
        write: (settings) => set({ settings }),
        change: (settings) => ({ ...settings, approvalRules: settings.approvalRules.filter((r) => r.id !== id) }),
        send: async (settings) => toSettings(await api.removeApprovalRule(id, settings.version)),
      });
      if (result.ok && rule) get().toast(`Removed the rule “${rule.label}”`, "info");
      return result;
    },

    receiveTasks: putTasks,
    receiveDoing: (taskId, stepId, text) =>
      set((s) => ({
        tasks: s.tasks.map((task) =>
          task.id === taskId && task.steps.some((step) => step.id === stepId && step.state === "current")
            ? { ...task, steps: task.steps.map((step) => (step.id === stepId ? { ...step, doing: text } : step)) }
            : task,
        ),
      })),
    receiveApprovals: putApprovals,
    receiveTaskCounts: (taskCounts) => set({ taskCounts }),

    addTasks: (tasks) => set((s) => ({ tasks: [...s.tasks, ...missing(s.tasks, tasks)] })),
    addApprovals: (approvals) => set((s) => ({ approvals: [...s.approvals, ...missing(s.approvals, approvals)] })),

    loadOlderTasks: async () => {
      const { olderTasks: cursor, workspaceId } = get();
      if (!cursor) return ok(undefined);
      try {
        const page = await fetchClosedTasks(cursor);
        // The company's data was loaded again meanwhile: this page continues a list that is gone.
        if (get().olderTasks !== cursor || get().workspaceId !== workspaceId) return ok(undefined);
        get().addTasks(page.items.map(toTask));
        set({ olderTasks: page.nextCursor });
        return ok(undefined);
      } catch (error) {
        return failed(error);
      }
    },

    findTasks: async (text, signal) => {
      try {
        const found = await searchTasks(text, signal);
        if (!signal.aborted) get().addTasks(found.map(toTask));
      } catch (error) {
        if (!signal.aborted) failed(error);
      }
    },
    receiveAgents: (agents) => set({ agents }),
    receiveSchedules: (schedules) => set({ schedules: [...schedules].sort(byNextRun) }),
    receiveFlows: (flows) => set({ flows }),
    receiveCompany: (company) => set({ company }),
    receiveSettings: (settings) => set({ settings }),
    receiveIntegrations: (integrations) => set({ integrations }),
    receiveOffice: (office) => set({ office }),
    receiveProviders: (providers) => set({ providers }),
    receiveUsage: (usage) => set({ usage }),

    receiveNotifications: ({ items, older, unread }) =>
      set((s) => {
        const fresh = new Set(items.map((n) => n.id));
        const last = items.at(-1);
        // Pages the person asked for further down. With nothing unread on the server, they are read too.
        const below = last
          ? s.notifications
              .filter((n) => !fresh.has(n.id) && n.createdAt <= last.createdAt)
              .map((n) => (unread === 0 && !n.readAt ? { ...n, readAt: nowIso() } : n))
          : [];
        return {
          notifications: [...items, ...below],
          olderNotifications: below.length > 0 ? s.olderNotifications : older,
          unread,
        };
      }),

    readNotifications: (ids) => {
      const wanted = ids ? new Set(ids) : null;
      const reading = get().notifications.filter((n) => !n.readAt && (!wanted || wanted.has(n.id)));
      if (wanted && reading.length === 0) return Promise.resolve();
      const at = nowIso();
      const marked = new Set(reading.map((n) => n.id));
      set((s) => ({
        notifications: s.notifications.map((n) => (marked.has(n.id) ? { ...n, readAt: at } : n)),
        unread: wanted ? Math.max(0, s.unread - marked.size) : 0,
      }));
      return inOrder("notifications", async () => {
        const { workspaceId } = get();
        try {
          const { unread } = await api.readNotifications(ids ?? null);
          if (waiting.get("notifications") === 1 && get().workspaceId === workspaceId) set({ unread });
        } catch (error) {
          failed(error);
          // What is read and what is not is the server's to say: show its list again.
          try {
            const page = await fetchNotifications();
            if (get().workspaceId !== workspaceId) return;
            get().receiveNotifications({ items: page.items.map(toNotification), older: page.nextCursor, unread: page.unread });
          } catch {
            // Not now. The next thing the person is told reads the list again.
          }
        }
      });
    },

    loadOlderNotifications: async () => {
      const { olderNotifications: cursor, workspaceId } = get();
      if (!cursor) return ok(undefined);
      try {
        const page = await fetchNotifications(cursor);
        if (get().olderNotifications !== cursor || get().workspaceId !== workspaceId) return ok(undefined);
        set((s) => ({
          notifications: [...s.notifications, ...missing(s.notifications, page.items.map(toNotification))],
          olderNotifications: page.nextCursor,
        }));
        return ok(undefined);
      } catch (error) {
        return failed(error);
      }
    },

    receiveActivity: (event) => set((s) => ({ activity: [event, ...s.activity.filter((e) => e.id !== event.id)].slice(0, ACTIVITY_KEPT) })),

    receiveChat: (chat) =>
      set((s) => {
        const shown = s.chats.find((c) => c.id === chat.id)?.messages ?? [];
        const local = new Map(shown.map((m) => [m.id, m]));
        const fetched = new Set(chat.messages.map((m) => m.id));
        const messages = [
          ...chat.messages.map((m) => {
            const here = local.get(m.id);
            if (!here) return m;
            // An answer that is being written: the pieces that arrived here can be ahead of what was read.
            const text = m.state === "writing" && here.state === "writing" && here.text.length > m.text.length ? here.text : m.text;
            return { ...m, text };
          }),
          // A message that is being sent right now.
          ...shown.filter((m) => m.pending && !fetched.has(m.id)),
        ];
        // First in the list: the chat with the newest message.
        return { chats: [{ ...chat, messages, messagesLoaded: true }, ...s.chats.filter((c) => c.id !== chat.id)] };
      }),

    receiveChatDelta: (chatId, messageId, at, text) => {
      const chat = get().chats.find((c) => c.id === chatId);
      // A chat that is not open here reads its messages, as they are then, when it is opened.
      if (!chat || chat.messagesLoaded === false) return true;
      const message = chat.messages.find((m) => m.id === messageId);
      if (!message) return false;
      // Not being written here: stopped a moment ago, or a piece that comes late.
      if (message.state !== "writing") return true;
      // The server counts in characters and a string here in UTF-16 units: an emoji is one there, two here.
      const shown = Array.from(message.text);
      if (at > shown.length) return false;
      patchMessage(chatId, messageId, { text: shown.slice(0, at).join("") + text });
      return true;
    },

    forgetChat: (chatId) => set((s) => ({ chats: s.chats.filter((c) => c.id !== chatId) })),

    teamChanged: () => set((s) => ({ teamChanges: s.teamChanges + 1 })),
    knowledgeChanged: () => set((s) => ({ knowledgeChanges: s.knowledgeChanges + 1 })),
    improvementChanged: () => set((s) => ({ improvementChanges: s.improvementChanges + 1 })),
    skillChanged: () => set((s) => ({ skillChanges: s.skillChanges + 1 })),
    serverChanged: () => set((s) => ({ serverChanges: s.serverChanges + 1 })),
    teamPlanChanged: () => set((s) => ({ teamPlanChanges: s.teamPlanChanges + 1 })),

    setLive: (live) => set({ live }),

    hydrate: (workspaceId, workspace) =>
      set((s) => ({
        ...workspace,
        workspaceId,
        // Loading the same company again keeps the person where they were: the open task stays open.
        ...(s.workspaceId === workspaceId
          ? {}
          : { drawerTaskId: null, handoffTaskId: null, agentChat: null, assistantChat: false, agentChatIds: {}, viewing: null }),
      })),

    reload: () => set((s) => ({ reloads: s.reloads + 1 })),

    setTaskLog: (taskId, log) =>
      set((s) => ({
        tasks: s.tasks.map((t) => (t.id === taskId && t.logLoaded === false ? { ...t, log, logLoaded: true } : t)),
      })),

    setChatMessages: (chatId, messages) =>
      set((s) => ({
        chats: s.chats.map((c) => {
          if (c.id !== chatId || c.messagesLoaded !== false) return c;
          // Messages sent from here since the chat was listed may be in the fetched list too.
          const fetched = new Set(messages.map((m) => m.id));
          return { ...c, messages: [...messages, ...c.messages.filter((m) => !fetched.has(m.id))], messagesLoaded: true };
        }),
      })),
  };
});
