import {
  ArrowRightLeft,
  Ban,
  Check,
  ChevronRight,
  CircleAlert,
  Clock3,
  Flag,
  Hand,
  Hourglass,
  ListChecks,
  Network,
  PanelRight,
  Paperclip,
  Pause,
  Play,
  Repeat,
  RotateCcw,
  SkipForward,
  Waypoints,
  Wrench,
} from "lucide-react";
import { useState, type CSSProperties, type MouseEvent, type ReactNode } from "react";
import { approvalCount } from "../lib/approvals";
import { firstTime } from "../lib/entrance";
import { onceMoreTo, stageWords } from "../lib/flows";
import { cn, money, pluralize, relative } from "../lib/format";
import type { TaskAction } from "../store/useStore";
import { hasReported, HUES, needsHelp, NEEDS_YOU, PRIORITY_LABEL, stepsOf, stepsWords, taskRef, waitWords } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Agent, Approval, Priority, Task, TaskStatus } from "../types";
import { ApprovalActions } from "./ApprovalActions";
import { AGENT_ICONS } from "./Badges";
import { TOOL_COLOR, TOOL_ICON, ToolStack } from "./Tools";
import { Menu, MenuAt, type MenuItem } from "./ui/Menu";

const PRIORITY_STYLE: Record<Priority, string> = {
  urgent: "bg-bad-soft text-bad",
  high: "bg-[#fdede3] text-[#d9571a]",
  medium: "bg-warn-soft text-warn",
  low: "bg-ok-soft text-ok",
};

export function PriorityPill({ priority }: { priority: Priority }) {
  return (
    <span className={cn("inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-caption font-medium", PRIORITY_STYLE[priority])}>
      <Flag className="size-3" strokeWidth={2.5} />
      {PRIORITY_LABEL[priority]}
    </span>
  );
}

/** Bar colour follows the state; a running task uses its agent's colour and shimmers. */
export function barColor(status: TaskStatus, agentColor: string) {
  switch (status) {
    case "running":
      return agentColor;
    case "waiting_approval":
      return "#f6cf86";
    case "failed":
    case "rejected":
      return "#f3aca4";
    case "completed":
      return "#a6dcb6";
    default:
      return "#cfd5de";
  }
}

export function StatusChip({ task, agent, label }: { task: Task; agent: Agent; label: string }) {
  const hue = HUES[agent.hue];
  if (needsHelp(task)) {
    return (
      <span className="inline-flex h-6 items-center gap-1 rounded-md bg-warn-soft px-1.5 text-caption font-medium text-warn">
        <Hand className="size-3" strokeWidth={2.5} />
        {NEEDS_YOU}
      </span>
    );
  }
  switch (task.status) {
    case "running":
      return (
        <span
          className="inline-flex h-6 items-center gap-1.5 rounded-md px-1.5 text-caption font-medium"
          style={{ background: hue.bg, color: hue.fg }}
        >
          {label}
        </span>
      );
    case "waiting_approval":
      return (
        <span className="inline-flex h-6 items-center gap-1.5 rounded-md bg-warn-soft px-1.5 text-caption font-medium text-warn">
          {label}
        </span>
      );
    case "completed":
      return (
        <span className="inline-flex h-6 items-center gap-1 rounded-md bg-ok-soft px-1.5 text-caption font-medium text-ok">
          <Check className="size-3" strokeWidth={3} />
          {label}
        </span>
      );
    case "failed":
    case "rejected":
      return (
        <span className="inline-flex h-6 items-center gap-1 rounded-md bg-bad-soft px-1.5 text-caption font-medium text-bad">
          <CircleAlert className="size-3" strokeWidth={2.5} />
          {label}
        </span>
      );
    case "paused":
      return (
        <span className="inline-flex h-6 items-center gap-1 rounded-md bg-paper-2 px-1.5 text-caption font-medium text-ink-2">
          <Pause className="size-3" strokeWidth={2.5} />
          {label}
        </span>
      );
    case "cancelled":
      return (
        <span className="inline-flex h-6 items-center gap-1 rounded-md bg-paper-2 px-1.5 text-caption font-medium text-ink-3">
          <Ban className="size-3" strokeWidth={2.5} />
          {label}
        </span>
      );
    default:
      return <span className="inline-flex h-6 items-center rounded-md bg-paper-2 px-1.5 text-caption font-medium text-ink-2">{label}</span>;
  }
}

interface TaskCardProps {
  task: Task;
  agent: Agent;
  approval?: Approval;
  selected?: boolean;
  /** Position in the column, for a short staggered entrance. */
  index?: number;
}

export function TaskCard({ task, agent, approval, selected, index = 0 }: TaskCardProps) {
  const openTask = useStore((s) => s.openTask);
  const label = useStore((s) => s.settings.statusLabels[task.status]);
  const hue = HUES[agent.hue];

  const { done, total, percent } = stepsOf(task);
  const current = task.steps.find((s) => s.state === "current" || s.state === "failed");
  const finished = task.status === "completed";
  // A part of a task whose turn has not come: which agents it waits for.
  const waits = useStore((s) => waitWords(task, s.tasks, s.agents));
  const stepText = finished
    ? stepsWords(task)
    : waits
      ? waits
      : current
        ? (task.status === "running" && current.doing) || current.label
        : done === 0
          ? "Waiting to start"
          : "In progress";
  const pending = approval?.status === "pending";
  const muted = task.status === "cancelled" || task.status === "rejected";
  const options = useTaskMenu(task);

  return (
    <article
      onContextMenu={options.onContextMenu}
      // The whole card opens the task. Buttons inside it (the title, Approve, Reject) handle their own clicks.
      onClick={(e) => {
        if ((e.target as HTMLElement).closest("button, a")) return;
        openTask(task.id);
      }}
      data-entering={firstTime(`card:${task.id}`)}
      style={{ animationDelay: `${Math.min(index, 8) * 40}ms` } as CSSProperties}
      className={cn(
        "lift group relative isolate entering:animate-rise-in cursor-pointer rounded-2xl border bg-surface p-3.5 shadow-card has-[[aria-expanded=true]]:z-(--z-dropdown)",
        selected ? "border-accent/50 ring-4 ring-accent/10" : "border-line hover:border-line-2",
        muted && "opacity-70",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <PriorityControl task={task} />
        <StatusControl task={task} agent={agent} label={label} />
      </div>

      <h3 className="mt-2.5 text-[0.9375rem] leading-snug font-semibold text-ink">
        {/* The title is the click target for the whole card. */}
        <button
          type="button"
          onClick={() => openTask(task.id)}
          className="text-start outline-none after:absolute after:inset-0 after:rounded-2xl focus-visible:after:outline-2 focus-visible:after:outline-offset-2 focus-visible:after:outline-accent"
        >
          {task.title}
        </button>
      </h3>
      <p className="mt-0.5 truncate text-caption text-ink-2">
        {task.scheduleId && <Repeat aria-label="Repeating task" className="me-1 inline size-3 -translate-y-px text-accent" />}
        <span className="mono">{taskRef(task)}</span>
        <span aria-hidden="true" className="px-1.5 text-line-2">
          ·
        </span>
        {task.category}
      </p>
      {task.flow ? <FlowLine task={task} /> : <HandoffTrail task={task} />}
      <TeamLine task={task} />

      <div className="mt-3.5">
        <div className="mb-1.5 flex items-center justify-between gap-3 text-caption">
          <span className="flex min-w-0 items-center gap-1.5 text-ink-2">
            {waits ? <Hourglass className="size-3.5 shrink-0" /> : <ListChecks className="size-3.5 shrink-0" />}
            <span className="truncate" title={stepText}>
              {stepText}
            </span>
          </span>
          <span className="tnum shrink-0 font-medium text-ink">
            {done}/{total}
          </span>
        </div>
        <div
          role="progressbar"
          aria-label={`${task.title}: ${done} of ${total} steps done`}
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-1.5 overflow-hidden rounded-full bg-paper-2"
        >
          <div
            className={cn("h-full rounded-full transition-[width] duration-700 ease-out", task.status === "running" && "bar-shimmer")}
            style={{
              width: `${Math.max(percent, task.status === "queued" ? 0 : 4)}%`,
              background: needsHelp(task) ? barColor("waiting_approval", hue.pastel) : barColor(task.status, hue.pastel),
            }}
          />
        </div>
      </div>

      {pending && approval && (
        <div className="relative z-1 mt-3 rounded-xl bg-warn-soft/70 p-2.5">
          <p className="mb-2 flex items-baseline justify-between gap-3 text-caption">
            <span className="line-clamp-2 text-ink">{approval.action}</span>
            {approval.amount !== undefined && <span className="num shrink-0 font-semibold text-ink">{money(approval.amount)}</span>}
          </p>
          {approvalCount(approval) && <p className="-mt-1 mb-2 text-caption text-ink-2">{approvalCount(approval)}</p>}
          <ApprovalActions approval={approval} fill onRead={() => openTask(task.id)} />
        </div>
      )}

      {task.status === "failed" && task.failure && (
        <p className={cn("mt-2.5 line-clamp-2 text-caption", needsHelp(task) ? "text-ink" : "text-bad")}>{task.failure}</p>
      )}

      <div className="mt-3.5 flex items-center justify-between gap-2 border-t border-line pt-3">
        <ToolsControl toolIds={agent.tools} />
        <span className="flex items-center gap-3 text-caption text-ink-2">
          {task.attachments && task.attachments.length > 0 && (
            <span className="flex items-center gap-1" title={`${task.attachments.length} attached`}>
              <Paperclip className="size-3.5" />
              {task.attachments.length}
            </span>
          )}
          <span className="flex items-center gap-1">
            <Clock3 className="size-3.5" />
            <time dateTime={task.updatedAt}>{relative(task.updatedAt)}</time>
          </span>
        </span>
      </div>
      {options.menu}
    </article>
  );
}

/** The flow the task goes through, and which of its stages it is in. */
function FlowLine({ task }: { task: Task }) {
  const words = [task.flow?.name, stageWords(task)].filter(Boolean).join(" · ");
  return (
    <p className="mt-2 flex min-w-0 items-center gap-1.5 text-caption text-ink-2">
      <Waypoints className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="truncate" title={words}>
        {words}
      </span>
    </p>
  );
}

/** In a hierarchy: which task this one is a part of, or how many of its own parts have reported. */
function TeamLine({ task }: { task: Task }) {
  const boss = useStore((s) => s.agents.find((agent) => agent.id === task.parent?.agentId));
  const parts = task.parts ?? [];
  if (!task.parent && parts.length === 0) return null;
  const words = [
    task.parent && `Part of ${task.parent.ref}${boss ? `, for ${boss.name}` : ""}`,
    parts.length > 0 && `${parts.filter(hasReported).length} of ${pluralize(parts.length, "part")} reported`,
  ].filter(Boolean);
  return (
    <p className="mt-2 flex min-w-0 items-center gap-1.5 text-caption text-ink-2">
      <Network className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="truncate">{words.join(" · ")}</span>
    </p>
  );
}

/** Where a task has been and where it goes next: small agent tiles in order, the current one solid. */
export function HandoffTrail({ task }: { task: Task }) {
  const agents = useStore((s) => s.agents);
  const past = (task.handoffs ?? []).map((h) => h.from);
  const next = task.route ?? [];
  if (past.length === 0 && next.length === 0) return null;
  const stops = [
    ...past.map((id) => ({ id, when: "past" as const })),
    { id: task.agentId, when: "now" as const },
    ...next.map((id) => ({ id, when: "next" as const })),
  ];
  const nextName = agents.find((a) => a.id === next[0])?.name;
  const lastFrom = agents.find((a) => a.id === past[past.length - 1])?.name;
  const text = nextName ? `Next: ${nextName}` : lastFrom ? `From ${lastFrom}` : "";

  return (
    <div className="mt-2 flex min-w-0 items-center gap-2 text-caption text-ink-2">
      <span className="flex shrink-0 items-center" aria-hidden="true">
        {stops.map((stop, i) => {
          const agent = agents.find((a) => a.id === stop.id);
          if (!agent) return null;
          const Icon = AGENT_ICONS[agent.icon];
          const hue = HUES[agent.hue];
          return (
            <span key={`${stop.id}-${i}`} className="flex items-center">
              {i > 0 && <ChevronRight className="size-3 text-ink-3" />}
              <span
                title={agent.name}
                className={cn(
                  "flex size-5 items-center justify-center rounded-[5px] transition-opacity",
                  stop.when === "next" && "border border-dashed opacity-70",
                  stop.when === "past" && "opacity-55",
                )}
                style={stop.when === "next" ? { borderColor: hue.fg, color: hue.fg } : { background: hue.pastel, color: hue.fg }}
              >
                <Icon className="size-3" strokeWidth={2.25} />
              </span>
            </span>
          );
        })}
      </span>
      <span className="truncate">{text}</span>
      <span className="sr-only">{stops.map((s) => agents.find((a) => a.id === s.id)?.name).join(", then ")}</span>
    </div>
  );
}

/* ---------- Pressable parts of the card ----------
 * These look exactly like the static pill, chip and badges; they only gain a hover tint and open a small menu.
 */

// relative z-1 lifts these above the title's full-card click layer.
const PRESSABLE =
  "relative z-1 rounded-md outline-none transition-[filter,box-shadow] hover:brightness-95 focus-visible:ring-2 focus-visible:ring-accent/40";

function PriorityControl({ task }: { task: Task }) {
  const setPriority = useStore((s) => s.setTaskPriority);
  const order: Priority[] = ["urgent", "high", "medium", "low"];
  return (
    <Menu
      align="start"
      width="w-44"
      heading="Priority"
      trigger={(props) => (
        <button
          type="button"
          {...props}
          aria-label={`Priority: ${PRIORITY_LABEL[task.priority]}. Change priority`}
          className={cn("flex", PRESSABLE)}
        >
          <PriorityPill priority={task.priority} />
        </button>
      )}
      items={order.map((p) => ({
        label: PRIORITY_LABEL[p],
        icon: <Flag className={cn(PRIORITY_STYLE[p].split(" ").find((c) => c.startsWith("text-")))} />,
        selected: p === task.priority,
        onSelect: () => setPriority(task.id, p),
      }))}
    />
  );
}

const ACTIONS: Partial<Record<TaskStatus, TaskAction[]>> = {
  running: ["pause", "cancel"],
  paused: ["resume", "cancel"],
  failed: ["retry", "cancel"],
  queued: ["cancel"],
  waiting_approval: ["cancel"],
};

const ACTION_ITEM: Record<TaskAction, Omit<MenuItem, "onSelect">> = {
  pause: { label: "Pause", icon: <Pause />, hint: "Stop after the current step" },
  resume: { label: "Resume", icon: <Play />, hint: "Carry on from where it stopped" },
  retry: { label: "Retry", icon: <RotateCcw />, hint: "Do the step that stopped again" },
  skip: { label: "Go on without it", icon: <SkipForward />, hint: "Leave out the step that stopped" },
  cancel: { label: "Cancel task", icon: <Ban />, danger: true },
};

/** What can be done with a task as it stands: pass it on, and what its status allows. */
function useTaskChanges(task: Task): MenuItem[] {
  const run = useStore((s) => s.runTaskAction);
  const startHandoff = useStore((s) => s.startHandoff);
  const actions = ACTIONS[task.status];
  if (!actions) return [];
  const back = onceMoreTo(task);
  return [
    ...(task.status === "waiting_approval"
      ? []
      : [{ label: "Hand off to…", icon: <ArrowRightLeft />, hint: "Pass it to another agent", onSelect: () => startHandoff(task.id) }]),
    ...actions.map((action) => ({
      ...ACTION_ITEM[action],
      ...(action === "retry" && back ? { label: "One more round", hint: `Send it back to “${back.name}” once more` } : {}),
      onSelect: () => run(task.id, action),
    })),
  ];
}

/**
 * The menu of a task under a right click (a two-finger tap on a trackpad): open it, and what the status chip
 * offers. Put `onContextMenu` on what shows the task and `menu` anywhere inside it.
 */
export function useTaskMenu(task: Task): { onContextMenu: (e: MouseEvent) => void; menu: ReactNode } {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  return {
    onContextMenu: (e) => {
      e.preventDefault();
      setAt({ x: e.clientX, y: e.clientY });
    },
    menu: at && <TaskMenu key={`${at.x}:${at.y}`} task={task} at={at} onClose={() => setAt(null)} />,
  };
}

/** A task's menu, open at a place on the screen. */
export function TaskMenu({ task, at, onClose }: { task: Task; at: { x: number; y: number }; onClose: () => void }) {
  const openTask = useStore((s) => s.openTask);
  const changes = useTaskChanges(task);
  return (
    <MenuAt
      at={at}
      label={`Options for ${task.title}`}
      heading={taskRef(task)}
      items={[
        { label: "Open task", icon: <PanelRight />, onSelect: () => openTask(task.id) },
        ...changes.map((item, i) => (i === 0 ? { ...item, separated: true } : item)),
      ]}
      onClose={onClose}
    />
  );
}

function StatusControl({ task, agent, label }: { task: Task; agent: Agent; label: string }) {
  const changes = useTaskChanges(task);
  const actions = ACTIONS[task.status];
  // Finished tasks have nothing to change, so their chip stays plain.
  if (!actions) return <StatusChip task={task} agent={agent} label={label} />;
  return (
    <Menu
      width="w-56"
      heading={label}
      trigger={(props) => (
        <button
          type="button"
          {...props}
          aria-label={`Status: ${needsHelp(task) ? NEEDS_YOU : label}. Hand off, pause, resume or cancel`}
          className={cn("flex", PRESSABLE)}
        >
          <StatusChip task={task} agent={agent} label={label} />
        </button>
      )}
      items={changes}
    />
  );
}

function ToolsControl({ toolIds }: { toolIds: string[] }) {
  const integrations = useStore((s) => s.integrations);
  const tools = toolIds.map((id) => integrations.find((i) => i.id === id)).filter((t) => t !== undefined);
  if (tools.length === 0) return <span />;
  return (
    <Menu
      align="start"
      width="w-64"
      heading="Connected apps"
      trigger={(props) => (
        <button
          type="button"
          {...props}
          aria-label={`Connected apps: ${tools.map((t) => t.name).join(", ")}`}
          className={cn("flex rounded-full", PRESSABLE)}
        >
          <ToolStack toolIds={toolIds} />
        </button>
      )}
      items={tools.map((tool) => {
        const Icon = TOOL_ICON[tool.kind] ?? Wrench;
        return {
          label: tool.name,
          icon: <Icon style={{ color: TOOL_COLOR[tool.kind] }} />,
          hint:
            tool.status === "connected"
              ? `Connected${tool.lastSyncAt ? `, synced ${relative(tool.lastSyncAt).toLowerCase()}` : ""}`
              : tool.status === "attention"
                ? "Needs attention: sign in again"
                : "Not connected",
          onSelect: () => undefined,
        };
      })}
    />
  );
}
