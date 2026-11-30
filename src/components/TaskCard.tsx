import { cn, money, relative } from "../lib/format";
import { isOpen } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Approval, Task } from "../types";
import { ApprovalActions } from "./ApprovalActions";
import { PriorityBadge, StatusBadge } from "./Badges";
import { Progress } from "./ui/Fields";

interface TaskCardProps {
  task: Task;
  approval?: Approval;
  selected?: boolean;
}

/**
 * Each card says one thing about its state, once:
 * running shows the step and progress, approval shows the request, everything else shows a status badge.
 */
export function TaskCard({ task, approval, selected }: TaskCardProps) {
  const openTask = useStore((s) => s.openTask);
  const open = isOpen(task);
  const running = task.status === "running";
  const pending = approval?.status === "pending";
  const current = task.steps.find((s) => s.state === "current");
  const flagged = task.priority === "urgent" || task.priority === "high";

  return (
    <article
      className={cn(
        "group relative isolate rounded-lg border bg-surface p-3 transition-colors",
        selected ? "border-accent ring-2 ring-accent/15" : "border-line hover:border-line-2",
        !open && "bg-surface/60",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-caption text-ink-2">{task.category}</span>
        {flagged && open && <PriorityBadge priority={task.priority} />}
      </div>

      <h3 className="mt-1 text-body leading-snug font-medium">
        {/* The title is the click target for the whole card. */}
        <button
          type="button"
          onClick={() => openTask(task.id)}
          className={cn(
            "text-start outline-none after:absolute after:inset-0 after:rounded-lg focus-visible:after:outline-2 focus-visible:after:outline-offset-2 focus-visible:after:outline-accent",
            !open && "text-ink-2",
          )}
        >
          {task.title}
        </button>
      </h3>

      {running && (
        <div className="mt-2.5">
          <div className="mb-1.5 flex items-baseline justify-between gap-2 text-caption text-ink-2">
            <span className="truncate">{current?.label ?? "Working"}</span>
            <span className="tnum shrink-0 font-medium text-ink">{task.progress}%</span>
          </div>
          <Progress value={task.progress} label={`${task.title} progress`} />
        </div>
      )}

      {pending && approval && (
        <div className="mt-2.5 rounded-md bg-warn-soft/60 p-2">
          <p className="mb-2 flex items-baseline justify-between gap-3 text-caption">
            <span className="line-clamp-2 text-ink">{approval.action}</span>
            {approval.amount !== undefined && <span className="num shrink-0 font-semibold text-ink">{money(approval.amount)}</span>}
          </p>
          <ApprovalActions approval={approval} fill />
        </div>
      )}

      {task.status === "failed" && task.failure && <p className="mt-1.5 line-clamp-2 text-caption text-bad">{task.failure}</p>}

      {!running && !pending && (
        <div className="mt-2.5 flex items-center justify-between gap-2">
          <StatusBadge status={task.status} />
          <time dateTime={task.updatedAt} className="text-caption text-ink-2">
            {relative(task.updatedAt)}
          </time>
        </div>
      )}
    </article>
  );
}
