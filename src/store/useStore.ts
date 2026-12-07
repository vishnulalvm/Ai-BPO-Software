import { create } from "zustand";
import { persist } from "zustand/middleware";
import { activity as seedActivity } from "../data/activity";
import { agents as seedAgents } from "../data/agents";
import { approvals as seedApprovals } from "../data/approvals";
import { company as seedCompany, settings as seedSettings, usage as seedUsage } from "../data/company";
import { integrations as seedIntegrations } from "../data/integrations";
import { tasks as seedTasks } from "../data/tasks";
import { uid } from "../lib/format";
import { describeRule, describeWhenInline, nextRun } from "../lib/schedule";
import type {
  ActivityEvent,
  Agent,
  Approval,
  Attachment,
  Chat,
  ChatMessage,
  Company,
  EventTone,
  Integration,
  Priority,
  RepeatRule,
  Schedule,
  Settings,
  Task,
  TaskEvent,
  TaskStep,
  UsageRecord,
} from "../types";

export interface Toast {
  id: string;
  tone: EventTone;
  message: string;
}

interface DemoData {
  company: Company;
  agents: Agent[];
  tasks: Task[];
  approvals: Approval[];
  activity: ActivityEvent[];
  integrations: Integration[];
  settings: Settings;
  usage: UsageRecord;
  chats: Chat[];
  schedules: Schedule[];
}

export type TaskAction = "pause" | "resume" | "retry" | "cancel";

export type AgentDraft = Pick<
  Agent,
  "name" | "description" | "departmentId" | "enabled" | "provider" | "approvalPolicy" | "tools" | "icon" | "hue" | "workflow"
>;

interface Actions {
  openTask: (taskId: string | null) => void;
  toast: (message: string, tone?: EventTone) => void;
  dismissToast: (id: string) => void;

  decideApproval: (approvalId: string, decision: "approved" | "rejected", comment?: string) => void;
  runTaskAction: (taskId: string, action: TaskAction) => void;
  setTaskPriority: (taskId: string, priority: Priority) => void;
  addTask: (input: { title: string; description: string; agentId: string; priority: Priority; attachments?: Attachment[]; channel?: string; quiet?: boolean; scheduleId?: string; category?: string }) => string;

  /** Sends a message to one or more agents. Creates a chat when chatId is null. Returns the chat id. */
  sendChat: (chatId: string | null, input: { text: string; agentIds: string[]; attachments: Attachment[] }) => string;
  deleteChat: (chatId: string) => void;

  addSchedule: (input: { title: string; description: string; agentId: string; priority: Priority; repeat: RepeatRule; runNow: boolean }) => void;
  updateSchedule: (scheduleId: string, patch: Partial<Pick<Schedule, "paused" | "priority" | "repeat">>) => void;
  deleteSchedule: (scheduleId: string) => void;
  runScheduleNow: (scheduleId: string) => void;
  /** Creates one task for every schedule whose time has come. Called on load and every 30 seconds. */
  runDueSchedules: () => void;

  addAgent: (draft: AgentDraft) => string;
  updateAgent: (agentId: string, patch: Partial<Agent>) => void;
  moveAgent: (agentId: string, direction: -1 | 1) => void;
  /** Moves an agent to where another agent sits, shifting the rest. Board columns follow this order. */
  reorderAgent: (agentId: string, targetId: string) => void;

  setIntegration: (integrationId: string, patch: Partial<Integration>, message: string, tone?: EventTone) => void;

  updateCompany: (patch: Partial<Company>) => void;
  addDepartment: (name: string) => void;
  renameDepartment: (id: string, name: string) => void;
  removeDepartment: (id: string) => void;
  updateSettings: (patch: Partial<Settings>) => void;

  resetDemo: () => void;
}

type State = DemoData & {
  drawerTaskId: string | null;
  toasts: Toast[];
  /** Agents still "typing" a reply, per chat. Not persisted. */
  typing: Record<string, string[]>;
} & Actions;

const seed = (): DemoData =>
  structuredClone({
    company: seedCompany,
    agents: seedAgents,
    tasks: seedTasks,
    approvals: seedApprovals,
    activity: seedActivity,
    integrations: seedIntegrations,
    settings: seedSettings,
    usage: seedUsage,
    chats: [] as Chat[],
    schedules: [] as Schedule[],
  });

const nowIso = () => new Date().toISOString();

const taskEvent = (message: string, tone: EventTone): TaskEvent => ({ id: uid("e"), at: nowIso(), message, tone });

function progressOf(steps: TaskStep[]) {
  if (steps.length === 0) return 0;
  return Math.round((steps.filter((s) => s.state === "done").length / steps.length) * 100);
}

/** Marks the current step done and starts the next one. Returns the new steps and whether the task is finished. */
function advance(steps: TaskStep[]) {
  const at = nowIso();
  const index = steps.findIndex((s) => s.state === "current");
  const next = steps.map((s, i) => {
    if (i === index) return { ...s, state: "done" as const, at };
    if (i === index + 1) return { ...s, state: "current" as const };
    return s;
  });
  return { steps: next, finished: index === -1 || index === steps.length - 1 };
}

export const useStore = create<State>()(
  persist(
    (set, get) => {
      /** Appends to the global activity feed and stamps the agent's last activity. */
      const record = (event: Omit<ActivityEvent, "id" | "at">) =>
        set((s) => ({
          activity: [{ ...event, id: uid("EVT"), at: nowIso() }, ...s.activity],
          agents: event.agentId
            ? s.agents.map((a) => (a.id === event.agentId ? { ...a, lastActivityAt: nowIso() } : a))
            : s.agents,
        }));

      const patchTask = (taskId: string, fn: (task: Task) => Task) =>
        set((s) => ({ tasks: s.tasks.map((t) => (t.id === taskId ? { ...fn(t), updatedAt: nowIso() } : t)) }));

      const bumpCompleted = (agentId: string) =>
        set((s) => ({
          agents: s.agents.map((a) =>
            a.id === agentId
              ? { ...a, stats: { ...a.stats, completedToday: a.stats.completedToday + 1, succeeded7d: a.stats.succeeded7d + 1 } }
              : a,
          ),
        }));

      return {
        ...seed(),
        drawerTaskId: null,
        toasts: [],
        typing: {},

        openTask: (taskId) => set({ drawerTaskId: taskId }),

        toast: (message, tone = "success") =>
          set((s) => ({ toasts: [...s.toasts.slice(-2), { id: uid("toast"), tone, message }] })),

        dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),

        decideApproval: (approvalId, decision, comment) => {
          const approval = get().approvals.find((a) => a.id === approvalId);
          if (!approval || approval.status !== "pending") return;
          const who = get().company.user.name;
          const note = comment?.trim() ? `: “${comment.trim()}”` : "";

          set((s) => ({
            approvals: s.approvals.map((a) =>
              a.id === approvalId ? { ...a, status: decision, decidedAt: nowIso(), comment: comment?.trim() || undefined } : a,
            ),
          }));

          let finished = false;
          patchTask(approval.taskId, (task) => {
            if (decision === "rejected") {
              return {
                ...task,
                status: "rejected",
                etaMinutes: undefined,
                steps: task.steps.map((s) => (s.state === "current" ? { ...s, state: "failed", detail: `Rejected by ${who}` } : s)),
                log: [...task.log, taskEvent(`Rejected by ${who}${note}`, "failure")],
              };
            }
            const next = advance(task.steps);
            finished = next.finished;
            return {
              ...task,
              status: finished ? "completed" : "running",
              steps: next.steps,
              progress: finished ? 100 : progressOf(next.steps),
              etaMinutes: finished ? undefined : 3,
              output: finished ? (task.output ?? "Completed after approval.") : task.output,
              log: [
                ...task.log,
                taskEvent(`Approved by ${who}${note}`, "success"),
                ...(finished ? [taskEvent("Task completed", "success")] : []),
              ],
            };
          });
          if (finished) bumpCompleted(approval.agentId);

          const task = get().tasks.find((t) => t.id === approval.taskId);
          record({
            type: "approval",
            agentId: approval.agentId,
            taskId: approval.taskId,
            outcome: decision === "approved" ? "success" : "failure",
            message: `${who} ${decision} “${task?.title ?? approval.action}”`,
          });
          get().toast(
            decision === "approved" ? `Approved: ${task?.title ?? approval.action}` : `Rejected: ${task?.title ?? approval.action}`,
            decision === "approved" ? "success" : "info",
          );
        },

        setTaskPriority: (taskId, priority) => {
          const task = get().tasks.find((t) => t.id === taskId);
          if (!task || task.priority === priority) return;
          const label = { low: "Low", medium: "Medium", high: "High", urgent: "Urgent" }[priority];
          patchTask(taskId, (t) => ({ ...t, priority, log: [...t.log, taskEvent(`Priority set to ${label} by ${get().company.user.name}`, "info")] }));
          get().toast(`Priority set to ${label}`, "info");
        },

        runTaskAction: (taskId, action) => {
          const task = get().tasks.find((t) => t.id === taskId);
          if (!task) return;
          const who = get().company.user.name;

          const outcomes: Record<TaskAction, { status: Task["status"]; message: string; tone: EventTone; toast: string }> = {
            pause: { status: "paused", message: `Paused by ${who}`, tone: "warning", toast: "Task paused" },
            resume: { status: "running", message: `Resumed by ${who}`, tone: "info", toast: "Task resumed" },
            retry: { status: "running", message: `Retry started by ${who}`, tone: "info", toast: "Retry started" },
            cancel: { status: "cancelled", message: `Cancelled by ${who}`, tone: "failure", toast: "Task cancelled" },
          };
          const outcome = outcomes[action];

          patchTask(taskId, (t) => ({
            ...t,
            status: outcome.status,
            failure: action === "retry" ? undefined : t.failure,
            etaMinutes: action === "retry" || action === "resume" ? 8 : undefined,
            steps:
              action === "retry"
                ? t.steps.map((s) => (s.state === "failed" ? { ...s, state: "current", detail: "Retrying" } : s))
                : t.steps,
            log: [...t.log, taskEvent(outcome.message, outcome.tone)],
          }));
          record({ type: "task", agentId: task.agentId, taskId, outcome: outcome.tone, message: `${outcome.message}: “${task.title}”` });
          get().toast(outcome.toast, "info");
        },

        addTask: ({ title, description, agentId, priority, attachments, channel = "Workspace", quiet, scheduleId, category = "Manual task" }) => {
          const prefix = agentId.slice(0, 3).toUpperCase();
          const id = `${prefix}-${Math.floor(1000 + Math.random() * 9000)}`;
          const at = nowIso();
          const task: Task = {
            id,
            title,
            description: description || "Added from the workspace.",
            category,
            scheduleId,
            agentId,
            status: "queued",
            priority,
            createdAt: at,
            updatedAt: at,
            progress: 0,
            steps: [
              { id: `${id}-s1`, label: "Read the request", state: "pending" },
              { id: `${id}-s2`, label: "Do the work", state: "pending" },
              { id: `${id}-s3`, label: "Report the result", state: "pending" },
            ],
            log: [taskEvent(`Task created by ${get().company.user.name}`, "info")],
            source: { document: attachments?.length ? attachments.map((a) => a.name).join(", ") : "Typed request", channel },
            attachments: attachments?.length ? attachments : undefined,
          };
          set((s) => ({ tasks: [task, ...s.tasks] }));
          record({ type: "task", agentId, taskId: id, outcome: "info", message: `Task added: “${title}”` });
          if (!quiet) get().toast(`Task added to the queue: ${title}`);
          return id;
        },

        sendChat: (chatId, { text, agentIds, attachments }) => {
          const at = nowIso();
          const id = chatId ?? uid("chat");
          const firstLine = text.trim().split("\n")[0] ?? "";
          const title = firstLine.length > 80 ? `${firstLine.slice(0, 77)}…` : firstLine || attachments[0]?.name || "New task";
          const userMessage: ChatMessage = { id: uid("msg"), at, role: "user", text: text.trim(), agentIds, attachments };

          set((s) => {
            const existing = s.chats.find((c) => c.id === id);
            const chat: Chat = existing
              ? { ...existing, updatedAt: at, messages: [...existing.messages, userMessage] }
              : { id, title: title.length > 48 ? `${title.slice(0, 45)}…` : title, createdAt: at, updatedAt: at, messages: [userMessage] };
            return { chats: [chat, ...s.chats.filter((c) => c.id !== id)], typing: { ...s.typing, [id]: agentIds } };
          });

          // Each agent queues a task and answers after a short, staggered pause, so the thread feels alive.
          agentIds.forEach((agentId, i) => {
            window.setTimeout(() => {
              const agent = get().agents.find((a) => a.id === agentId);
              if (!agent) return;
              const taskId = get().addTask({ title, description: text.trim(), agentId, priority: "medium", attachments, channel: "Chat", quiet: true });
              const files = attachments.length ? ` I'll work from ${attachments.length === 1 ? "the attached file" : `the ${attachments.length} attached files`}.` : "";
              const reply: ChatMessage = {
                id: uid("msg"),
                at: nowIso(),
                role: "agent",
                agentId,
                taskId,
                text: agent.paused ? `I'm paused right now, so I've queued this and will start when I'm resumed.${files}` : `Got it. I've added this to my queue.${files}`,
              };
              set((s) => ({
                chats: s.chats.map((c) => (c.id === id ? { ...c, updatedAt: reply.at, messages: [...c.messages, reply] } : c)),
                typing: { ...s.typing, [id]: (s.typing[id] ?? []).filter((a) => a !== agentId) },
              }));
            }, 700 + i * 450);
          });
          return id;
        },

        deleteChat: (chatId) => set((s) => ({ chats: s.chats.filter((c) => c.id !== chatId) })),

        addSchedule: ({ title, description, agentId, priority, repeat, runNow }) => {
          const at = nowIso();
          const schedule: Schedule = {
            id: uid("sch"),
            title,
            description,
            agentId,
            priority,
            repeat,
            paused: false,
            createdAt: at,
            nextRunAt: nextRun(repeat).toISOString(),
            runCount: 0,
          };
          set((s) => ({ schedules: [...s.schedules, schedule] }));
          if (runNow) get().runScheduleNow(schedule.id);
          get().toast(`${describeRule(repeat)}. Next: ${describeWhenInline(schedule.nextRunAt)}`);
        },

        updateSchedule: (scheduleId, patch) =>
          set((s) => ({
            schedules: s.schedules.map((sc) => {
              if (sc.id !== scheduleId) return sc;
              const next = { ...sc, ...patch };
              // A new rule, or waking up from a pause, starts counting from now.
              if (patch.repeat || patch.paused === false) next.nextRunAt = nextRun(next.repeat).toISOString();
              return next;
            }),
          })),

        deleteSchedule: (scheduleId) => set((s) => ({ schedules: s.schedules.filter((sc) => sc.id !== scheduleId) })),

        runScheduleNow: (scheduleId) => {
          const schedule = get().schedules.find((sc) => sc.id === scheduleId);
          if (!schedule) return;
          get().addTask({
            title: schedule.title,
            description: schedule.description,
            agentId: schedule.agentId,
            priority: schedule.priority,
            channel: "Schedule",
            category: "Repeating task",
            scheduleId,
            quiet: true,
          });
          set((s) => ({ schedules: s.schedules.map((sc) => (sc.id === scheduleId ? { ...sc, lastRunAt: nowIso(), runCount: sc.runCount + 1 } : sc)) }));
        },

        runDueSchedules: () => {
          const now = new Date();
          for (const schedule of get().schedules) {
            if (schedule.paused || new Date(schedule.nextRunAt) > now) continue;
            // One task per check, even if the app was closed through several due times: no flood of catch-up tasks.
            get().runScheduleNow(schedule.id);
            set((s) => ({ schedules: s.schedules.map((sc) => (sc.id === schedule.id ? { ...sc, nextRunAt: nextRun(sc.repeat, now).toISOString() } : sc)) }));
            const agent = get().agents.find((a) => a.id === schedule.agentId);
            get().toast(`${agent?.name ?? "An agent"} picked up “${schedule.title}”`, "info");
          }
        },

        addAgent: (draft) => {
          const id = uid("agent");
          const agent: Agent = {
            ...draft,
            id,
            purpose: draft.description,
            paused: false,
            lastActivityAt: nowIso(),
            stats: { completedToday: 0, succeeded7d: 0, failed7d: 0 },
          };
          set((s) => ({ agents: [...s.agents, agent] }));
          record({ type: "agent", agentId: id, outcome: "info", message: `${draft.name} added to the workspace` });
          get().toast(`${draft.name} added`);
          return id;
        },

        updateAgent: (agentId, patch) =>
          set((s) => ({ agents: s.agents.map((a) => (a.id === agentId ? { ...a, ...patch } : a)) })),

        moveAgent: (agentId, direction) =>
          set((s) => {
            const from = s.agents.findIndex((a) => a.id === agentId);
            const to = from + direction;
            const moving = s.agents[from];
            if (!moving || to < 0 || to >= s.agents.length) return s;
            const next = s.agents.filter((a) => a.id !== agentId);
            next.splice(to, 0, moving);
            return { agents: next };
          }),

        reorderAgent: (agentId, targetId) =>
          set((s) => {
            const from = s.agents.findIndex((a) => a.id === agentId);
            const to = s.agents.findIndex((a) => a.id === targetId);
            const moving = s.agents[from];
            if (!moving || to < 0 || from === to) return s;
            const next = s.agents.filter((a) => a.id !== agentId);
            next.splice(to, 0, moving);
            return { agents: next };
          }),

        setIntegration: (integrationId, patch, message, tone = "success") => {
          set((s) => ({ integrations: s.integrations.map((i) => (i.id === integrationId ? { ...i, ...patch } : i)) }));
          record({ type: "integration", outcome: tone, message });
          get().toast(message, tone);
        },

        updateCompany: (patch) => set((s) => ({ company: { ...s.company, ...patch } })),

        addDepartment: (name) =>
          set((s) => ({
            company: { ...s.company, departments: [...s.company.departments, { id: uid("dept"), name }] },
          })),

        renameDepartment: (id, name) =>
          set((s) => ({
            company: { ...s.company, departments: s.company.departments.map((d) => (d.id === id ? { ...d, name } : d)) },
          })),

        removeDepartment: (id) =>
          set((s) => ({
            company: { ...s.company, departments: s.company.departments.filter((d) => d.id !== id) },
          })),

        updateSettings: (patch) => set((s) => ({ settings: { ...s.settings, ...patch } })),

        resetDemo: () => {
          set({ ...seed(), drawerTaskId: null, typing: {} });
          get().toast("Demo data reset to its starting state", "info");
        },
      };
    },
    {
      name: "opsdesk-demo-v1",
      version: 1,
      partialize: (s): DemoData => ({
        company: s.company,
        agents: s.agents,
        tasks: s.tasks,
        approvals: s.approvals,
        activity: s.activity,
        integrations: s.integrations,
        settings: s.settings,
        usage: s.usage,
        chats: s.chats,
        schedules: s.schedules,
      }),
    },
  ),
);
