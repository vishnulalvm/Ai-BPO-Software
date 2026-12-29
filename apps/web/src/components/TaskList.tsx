import { ArrowDown, ArrowUp, ArrowUpDown, Paperclip } from "lucide-react";
import { useMemo, useState } from "react";
import { firstTime } from "../lib/entrance";
import { cn, relative } from "../lib/format";
import { byBoardOrder, PRIORITY_RANK, stepsOf, taskRef, waitWords } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Agent, Task } from "../types";
import { AgentMark } from "./Badges";
import { barColor, PriorityPill, StatusChip, TaskMenu } from "./TaskCard";
import { ToolStack } from "./Tools";
import { HUES } from "../lib/selectors";

type SortKey = "task" | "agent" | "status" | "priority" | "progress" | "updated";

const COLUMNS: { key: SortKey; label: string; className: string }[] = [
  { key: "task", label: "Task", className: "ps-4 w-[34%]" },
  { key: "agent", label: "Agent", className: "w-[17%]" },
  { key: "status", label: "Status", className: "w-[13%]" },
  { key: "priority", label: "Priority", className: "w-[9%]" },
  { key: "progress", label: "Progress", className: "w-[13%]" },
  { key: "updated", label: "Updated", className: "pe-4 w-[14%]" },
];

/** Every task in one sortable table, for a quick scan across all agents. */
export function TaskList({ tasks, agents }: { tasks: Task[]; agents: Agent[] }) {
  const openTask = useStore((s) => s.openTask);
  const drawerTaskId = useStore((s) => s.drawerTaskId);
  const labels = useStore((s) => s.settings.statusLabels);
  const everyTask = useStore((s) => s.tasks);
  const everyAgent = useStore((s) => s.agents);
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "status", dir: 1 });
  /** The row whose menu was asked for with a right click (a two-finger tap on a trackpad), and where. */
  const [asked, setAsked] = useState<{ id: string; x: number; y: number } | null>(null);
  const askedTask = asked && tasks.find((t) => t.id === asked.id);

  const agentIndex = useMemo(() => new Map(agents.map((a, i) => [a.id, i])), [agents]);

  const rows = useMemo(() => {
    const compare: Record<SortKey, (a: Task, b: Task) => number> = {
      task: (a, b) => a.title.localeCompare(b.title),
      agent: (a, b) => (agentIndex.get(a.agentId) ?? 0) - (agentIndex.get(b.agentId) ?? 0) || byBoardOrder(a, b),
      status: byBoardOrder,
      priority: (a, b) => PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority] || byBoardOrder(a, b),
      progress: (a, b) => stepsOf(b).percent - stepsOf(a).percent,
      updated: (a, b) => b.updatedAt.localeCompare(a.updatedAt),
    };
    return [...tasks].sort((a, b) => compare[sort.key](a, b) * sort.dir);
  }, [tasks, sort, agentIndex]);

  const toggle = (key: SortKey) => setSort((s) => (s.key === key ? { key, dir: s.dir === 1 ? -1 : 1 } : { key, dir: 1 }));

  return (
    <div
      data-entering={firstTime("list")}
      className="entering:animate-rise-in overflow-clip rounded-2xl border border-line bg-surface shadow-card"
    >
      <table className="w-full min-w-[60rem] table-fixed border-collapse">
        <thead className="sticky top-0 z-1 bg-surface/95 backdrop-blur">
          <tr className="border-b border-line text-caption text-ink-2">
            {COLUMNS.map((col) => {
              const active = sort.key === col.key;
              const Arrow = !active ? ArrowUpDown : sort.dir === 1 ? ArrowDown : ArrowUp;
              return (
                <th
                  key={col.key}
                  scope="col"
                  aria-sort={active ? (sort.dir === 1 ? "ascending" : "descending") : "none"}
                  className={cn("h-10 px-3 text-start font-medium", col.className)}
                >
                  <button
                    type="button"
                    onClick={() => toggle(col.key)}
                    className={cn("group inline-flex items-center gap-1 rounded transition-colors hover:text-ink", active && "text-ink")}
                  >
                    {col.label}
                    <Arrow className={cn("size-3 transition-opacity", active ? "opacity-100" : "opacity-0 group-hover:opacity-60")} />
                  </button>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((task, i) => {
            const agent = agents.find((a) => a.id === task.agentId);
            if (!agent) return null;
            const { done, total, percent } = stepsOf(task);
            const hue = HUES[agent.hue];
            return (
              <tr
                key={task.id}
                onClick={(e) => {
                  if ((e.target as HTMLElement).closest("button, a")) return;
                  openTask(task.id);
                }}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setAsked({ id: task.id, x: e.clientX, y: e.clientY });
                }}
                data-entering={firstTime(`row:${task.id}`)}
                style={{ animationDelay: `${Math.min(i, 14) * 18}ms` }}
                className={cn(
                  "group h-14 entering:animate-fade-in cursor-pointer border-b border-line transition-colors last:border-b-0 entering:[animation-fill-mode:both]",
                  drawerTaskId === task.id ? "bg-accent-soft/50" : "hover:bg-paper",
                )}
              >
                <td className="ps-4 pe-3">
                  <div className="flex items-center gap-3">
                    {/* The agent's colour as a thin rule, so rows group by eye. */}
                    <span aria-hidden="true" className="h-8 w-1 shrink-0 rounded-full" style={{ background: hue.pastel }} />
                    <div className="min-w-0">
                      <button
                        type="button"
                        onClick={() => openTask(task.id)}
                        className="block max-w-full truncate text-start text-label text-ink outline-none hover:underline hover:underline-offset-4 focus-visible:underline"
                      >
                        {task.title}
                      </button>
                      <p className="flex items-center gap-1.5 truncate text-caption text-ink-3">
                        <span className="mono">{taskRef(task)}</span>
                        <span aria-hidden="true">·</span>
                        <span className="truncate">{waitWords(task, everyTask, everyAgent) || task.category}</span>
                        {task.attachments && task.attachments.length > 0 && (
                          <span className="flex items-center gap-0.5">
                            <Paperclip className="size-3" />
                            {task.attachments.length}
                          </span>
                        )}
                      </p>
                    </div>
                  </div>
                </td>
                <td className="px-3">
                  <span className="flex min-w-0 items-center gap-2">
                    <AgentMark agent={agent} size="sm" />
                    <span className="truncate text-label font-normal text-ink">{agent.name}</span>
                  </span>
                </td>
                <td className="px-3">
                  <StatusChip task={task} agent={agent} label={labels[task.status]} />
                </td>
                <td className="px-3">
                  <PriorityPill priority={task.priority} />
                </td>
                <td className="px-3">
                  <span className="flex items-center gap-2">
                    <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-paper-2">
                      <span
                        className={cn(
                          "block h-full rounded-full transition-[width] duration-700",
                          task.status === "running" && "bar-shimmer",
                        )}
                        style={{
                          width: `${Math.max(percent, task.status === "queued" ? 0 : 4)}%`,
                          background: barColor(task.status, hue.pastel),
                        }}
                      />
                    </span>
                    <span className="tnum w-8 text-end text-caption text-ink-2">
                      {done}/{total}
                    </span>
                  </span>
                </td>
                <td className="pe-4 ps-3">
                  <span className="flex items-center justify-between gap-2">
                    <time dateTime={task.updatedAt} className="truncate text-caption text-ink-2">
                      {relative(task.updatedAt)}
                    </time>
                    <ToolStack toolIds={agent.tools} max={2} />
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {asked && askedTask && <TaskMenu key={`${asked.x}:${asked.y}`} task={askedTask} at={asked} onClose={() => setAsked(null)} />}
    </div>
  );
}
