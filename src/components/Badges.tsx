import {
  Calculator,
  FileText,
  Headset,
  Megaphone,
  Package,
  ShoppingCart,
  Truck,
  TrendingUp,
  Users,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import { cn } from "../lib/format";
import { AGENT_STATUS_HELP, AGENT_STATUS_LABEL, HUES, PRIORITY_LABEL } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Agent, AgentIconKey, AgentStatus, EventTone, Priority, TaskStatus } from "../types";

export const AGENT_ICONS: Record<AgentIconKey, LucideIcon> = {
  calculator: Calculator,
  trending: TrendingUp,
  cart: ShoppingCart,
  package: Package,
  users: Users,
  headset: Headset,
  truck: Truck,
  file: FileText,
  megaphone: Megaphone,
  wrench: Wrench,
};

export const AGENT_ICON_LABEL: Record<AgentIconKey, string> = {
  calculator: "Calculator",
  trending: "Chart",
  cart: "Cart",
  package: "Box",
  users: "People",
  headset: "Headset",
  truck: "Truck",
  file: "Document",
  megaphone: "Megaphone",
  wrench: "Wrench",
};

/** The agent's identity mark: a small tinted square with its icon. */
export function AgentMark({ agent, size = "md" }: { agent: Pick<Agent, "icon" | "hue">; size?: "sm" | "md" | "lg" }) {
  const Icon = AGENT_ICONS[agent.icon];
  const hue = HUES[agent.hue];
  const box = { sm: "size-6 rounded-[5px]", md: "size-8 rounded-md", lg: "size-11 rounded-lg" }[size];
  const icon = { sm: "size-3.5", md: "size-4", lg: "size-5.5" }[size];
  return (
    <span aria-hidden="true" className={cn("inline-flex shrink-0 items-center justify-center", box)} style={{ background: hue.bg, color: hue.fg }}>
      <Icon className={icon} strokeWidth={2} />
    </span>
  );
}

const TASK_TONE: Record<TaskStatus, string> = {
  queued: "bg-paper-2 text-ink-2",
  running: "bg-accent-soft text-accent",
  waiting_approval: "bg-warn-soft text-warn",
  paused: "bg-paper-2 text-ink",
  completed: "bg-ok-soft text-ok",
  failed: "bg-bad-soft text-bad",
  rejected: "bg-bad-soft text-bad",
  cancelled: "bg-paper-2 text-ink-2",
};

const TASK_DOT: Record<TaskStatus, string> = {
  queued: "bg-ink-3",
  running: "bg-accent",
  waiting_approval: "bg-warn",
  paused: "bg-ink-2",
  completed: "bg-ok",
  failed: "bg-bad",
  rejected: "bg-bad",
  cancelled: "bg-ink-3",
};

/** Labels come from Settings so each business can use its own words. */
export function StatusBadge({ status }: { status: TaskStatus }) {
  const label = useStore((s) => s.settings.statusLabels[status]);
  return (
    <span className={cn("inline-flex h-5.5 items-center gap-1.5 rounded px-1.5 text-caption font-medium whitespace-nowrap", TASK_TONE[status])}>
      <span className={cn("size-1.5 rounded-full", TASK_DOT[status])} aria-hidden="true" />
      {label}
    </span>
  );
}

/** Three bars, like a signal meter. Quieter than a coloured pill and readable without colour. */
export function PriorityBadge({ priority, showLabel = true }: { priority: Priority; showLabel?: boolean }) {
  const level = { low: 1, medium: 2, high: 3, urgent: 3 }[priority];
  const urgent = priority === "urgent";
  return (
    <span
      className={cn("inline-flex items-center gap-1.5 text-caption whitespace-nowrap", urgent ? "font-medium text-bad" : "text-ink-2")}
      title={showLabel ? undefined : `${PRIORITY_LABEL[priority]} priority`}
    >
      <span className="flex items-end gap-0.5" aria-hidden="true">
        {[1, 2, 3].map((bar) => (
          <span
            key={bar}
            className={cn("w-0.75 rounded-[1px]", bar <= level ? (urgent ? "bg-bad" : "bg-ink-2") : "bg-line-2")}
            style={{ height: 3 + bar * 2.5 }}
          />
        ))}
      </span>
      {showLabel ? PRIORITY_LABEL[priority] : <span className="sr-only">{PRIORITY_LABEL[priority]} priority</span>}
    </span>
  );
}

const AGENT_DOT: Record<AgentStatus, string> = {
  working: "bg-accent",
  ready: "bg-ok",
  idle: "bg-ink-3",
  paused: "bg-ink-2",
  attention: "bg-bad",
  disabled: "bg-line-2",
};

export function AgentStatusLabel({ status }: { status: AgentStatus }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-caption whitespace-nowrap", status === "attention" ? "font-medium text-bad" : "text-ink-2")} title={AGENT_STATUS_HELP[status]}>
      <span className="relative flex size-2 items-center justify-center" aria-hidden="true">
        {status === "working" && <span className="absolute size-2 animate-ping rounded-full bg-accent/50 [animation-duration:2s]" />}
        <span className={cn("relative size-1.5 rounded-full", AGENT_DOT[status])} />
      </span>
      {AGENT_STATUS_LABEL[status]}
    </span>
  );
}

const TONE_DOT: Record<EventTone, string> = { info: "bg-ink-3", success: "bg-ok", warning: "bg-warn", failure: "bg-bad" };

export function ToneDot({ tone }: { tone: EventTone }) {
  return <span className={cn("inline-block size-1.5 shrink-0 rounded-full", TONE_DOT[tone])} aria-hidden="true" />;
}

export const TONE_LABEL: Record<EventTone, string> = { info: "Info", success: "Success", warning: "Needs a person", failure: "Failed" };
