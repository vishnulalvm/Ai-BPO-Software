import { ChevronDown, Ellipsis, Eye, Pause, Pencil, Play, Plus } from "lucide-react";
import { useState } from "react";
import { cn, pluralize, relative } from "../lib/format";
import { href, navigate } from "../lib/route";
import { HUES, isOpen } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Agent, AgentStatus, Approval, Task } from "../types";
import { AgentMark, AgentStatusLabel } from "./Badges";
import { TaskCard } from "./TaskCard";
import { IconButton } from "./ui/Button";
import { Menu } from "./ui/Menu";

interface AgentSectionProps {
  agent: Agent;
  status: AgentStatus;
  /** Tasks for this agent, already filtered and sorted. */
  tasks: Task[];
  /** All of the agent's tasks, for the counts in the header. */
  allTasks: Task[];
  approvalByTask: Map<string, Approval>;
  searching: boolean;
  onAddTask: (agentId: string) => void;
  onEdit: (agentId: string) => void;
}

export function AgentSection({ agent, status, tasks, allTasks, approvalByTask, searching, onAddTask, onEdit }: AgentSectionProps) {
  const department = useStore((s) => s.company.departments.find((d) => d.id === agent.departmentId)?.name ?? "No department");
  const drawerTaskId = useStore((s) => s.drawerTaskId);
  const updateAgent = useStore((s) => s.updateAgent);
  const toast = useStore((s) => s.toast);
  const [showFinished, setShowFinished] = useState(false);

  const open = tasks.filter(isOpen);
  const finished = tasks.filter((t) => !isOpen(t));
  const finishedVisible = showFinished || searching;
  const queued = allTasks.filter((t) => t.status === "queued").length;
  const summary = [queued > 0 ? `${queued} queued` : null, `${agent.stats.completedToday} done today`].filter(Boolean).join(", ");

  return (
    <section aria-label={agent.name} className="flex w-[85vw] max-w-76 shrink-0 snap-start flex-col sm:w-76">
      <header className="sticky top-0 z-(--z-sticky) bg-paper pt-4 pb-3">
        {/* A thin rule in the agent's colour is the only tint the column gets. */}
        <div className="mb-3 h-0.5 rounded-full" style={{ background: HUES[agent.hue].fg, opacity: status === "idle" || status === "paused" ? 0.35 : 1 }} />
        <div className="flex items-start gap-2.5">
          <AgentMark agent={agent} />
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-heading">
              <a href={href(`/agents/${agent.id}`)} className="rounded hover:underline hover:decoration-line-2 hover:underline-offset-4">
                {agent.name}
              </a>
            </h2>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-caption text-ink-2">
              <AgentStatusLabel status={status} />
              <span aria-hidden="true" className="text-line-2">/</span>
              <span className="truncate">{department}</span>
            </div>
          </div>
          <Menu
            trigger={(props) => (
              <IconButton label={`${agent.name} options`} size="sm" {...props}>
                <Ellipsis className="size-4" />
              </IconButton>
            )}
            items={[
              { label: "Open agent details", icon: <Eye />, onSelect: () => navigate(`/agents/${agent.id}`) },
              { label: "Edit agent", icon: <Pencil />, onSelect: () => onEdit(agent.id) },
              { label: "Add task", icon: <Plus />, onSelect: () => onAddTask(agent.id) },
              agent.paused
                ? {
                    label: "Resume agent",
                    icon: <Play />,
                    onSelect: () => {
                      updateAgent(agent.id, { paused: false });
                      toast(`${agent.name} resumed`, "info");
                    },
                  }
                : {
                    label: "Pause agent",
                    icon: <Pause />,
                    onSelect: () => {
                      updateAgent(agent.id, { paused: true });
                      toast(`${agent.name} paused`, "info");
                    },
                  },
            ]}
          />
        </div>

        <p className="mt-3 flex items-baseline justify-between gap-3 border-t border-line pt-2 text-caption text-ink-2">
          <span className="tnum">{summary}</span>
          <time className="shrink-0" dateTime={agent.lastActivityAt} title="Last activity">
            {relative(agent.lastActivityAt)}
          </time>
        </p>
      </header>

      <div className="flex flex-col gap-2">
        {open.map((task) => (
          <TaskCard key={task.id} task={task} approval={approvalByTask.get(task.id)} selected={drawerTaskId === task.id} />
        ))}

        {open.length === 0 && !searching && (
          <p className="rounded-lg border border-dashed border-line-2 px-3 py-5 text-center text-caption text-ink-2">
            No open tasks. New work for this agent shows up here.
          </p>
        )}

        {finished.length > 0 && !searching && (
          <button
            type="button"
            aria-expanded={showFinished}
            onClick={() => setShowFinished((v) => !v)}
            className="flex h-8 items-center gap-1.5 rounded-md px-1 text-caption text-ink-2 hover:text-ink"
          >
            <ChevronDown className={cn("size-3.5 transition-transform", !showFinished && "-rotate-90")} />
            {pluralize(finished.length, "finished task")}
          </button>
        )}

        {finishedVisible &&
          finished.map((task) => <TaskCard key={task.id} task={task} approval={approvalByTask.get(task.id)} selected={drawerTaskId === task.id} />)}

        <button
          type="button"
          onClick={() => onAddTask(agent.id)}
          className="flex h-9 items-center justify-center gap-1.5 rounded-lg text-label text-ink-2 transition-colors hover:bg-paper-2 hover:text-ink"
        >
          <Plus className="size-4" />
          Add task
        </button>
      </div>
    </section>
  );
}
