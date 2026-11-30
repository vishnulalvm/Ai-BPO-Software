import { Download } from "lucide-react";
import { AgentMark } from "../components/Badges";
import { PageHeader, Panel } from "../components/Common";
import { Button } from "../components/ui/Button";
import { cn, count, money } from "../lib/format";
import { HUES, isOpen } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { TaskStatus } from "../types";

const STATUS_BAR: Record<TaskStatus, string> = {
  running: "bg-accent",
  waiting_approval: "bg-warn",
  queued: "bg-ink-3",
  paused: "bg-ink-2",
  failed: "bg-bad",
  completed: "bg-ok",
  rejected: "bg-bad/60",
  cancelled: "bg-line-2",
};

function csvCell(value: string | number) {
  return `"${String(value).replace(/"/g, '""')}"`;
}

export function Reports() {
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const usage = useStore((s) => s.usage);
  const labels = useStore((s) => s.settings.statusLabels);
  const toast = useStore((s) => s.toast);

  const active = agents.filter((a) => a.enabled);
  const maxActions = Math.max(...usage.byAgent.map((u) => u.actions), 1);
  const statusCounts = (Object.keys(labels) as TaskStatus[])
    .map((status) => ({ status, n: tasks.filter((t) => t.status === status).length }))
    .filter((s) => s.n > 0);
  const maxWeek = Math.max(...active.map((a) => a.stats.succeeded7d + a.stats.failed7d), 1);

  const exportCsv = () => {
    const header = ["Task ID", "Title", "Agent", "Status", "Priority", "Progress", "Updated"];
    const lines = tasks.map((t) =>
      [t.id, t.title, agents.find((a) => a.id === t.agentId)?.name ?? "", labels[t.status], t.priority, `${t.progress}%`, t.updatedAt].map(csvCell).join(","),
    );
    const blob = new Blob([[header.map(csvCell).join(","), ...lines].join("\n")], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "opsdesk-demo-tasks.csv";
    link.click();
    URL.revokeObjectURL(url);
    toast(`Exported ${tasks.length} demo tasks as CSV`);
  };

  return (
    <div className="mx-auto max-w-340 space-y-6 px-4 py-6 sm:px-6">
      <PageHeader
        title="Reports"
        summary="How much work each agent handled over the last 7 days, where tasks stand now and what it cost. All figures are demo data."
        actions={
          <Button icon={<Download className="size-4" />} onClick={exportCsv}>
            Export tasks as CSV
          </Button>
        }
      />

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel title="Tasks finished per agent, last 7 days">
          <ul className="space-y-3">
            {active.map((agent) => {
              const total = agent.stats.succeeded7d + agent.stats.failed7d;
              return (
                <li key={agent.id} className="grid grid-cols-[minmax(0,11rem)_minmax(0,1fr)_auto] items-center gap-3">
                  <span className="flex min-w-0 items-center gap-2">
                    <AgentMark agent={agent} size="sm" />
                    <span className="truncate text-label font-normal">{agent.name}</span>
                  </span>
                  <span className="flex h-2 gap-px overflow-hidden rounded-full bg-paper-2" role="img" aria-label={`${agent.stats.succeeded7d} succeeded, ${agent.stats.failed7d} failed`}>
                    <span className="h-full rounded-s-full" style={{ width: `${(agent.stats.succeeded7d / maxWeek) * 100}%`, background: HUES[agent.hue].fg }} />
                    {agent.stats.failed7d > 0 && <span className="h-full bg-bad" style={{ width: `${Math.max((agent.stats.failed7d / maxWeek) * 100, 1.5)}%` }} />}
                  </span>
                  <span className="tnum w-20 text-end text-caption text-ink-2">
                    <span className="text-label text-ink">{total}</span>
                    {agent.stats.failed7d > 0 && <span className="text-bad"> / {agent.stats.failed7d} failed</span>}
                  </span>
                </li>
              );
            })}
          </ul>
          <p className="mt-4 text-caption text-ink-2">The red end of a bar is the share that failed.</p>
        </Panel>

        <Panel title="Where tasks stand now">
          <div className="flex h-2.5 gap-px overflow-hidden rounded-full" role="img" aria-label="Tasks by status">
            {statusCounts.map(({ status, n }) => (
              <span key={status} className={cn("h-full", STATUS_BAR[status])} style={{ width: `${(n / tasks.length) * 100}%` }} />
            ))}
          </div>
          <dl className="mt-4 grid grid-cols-2 gap-x-6">
            {statusCounts.map(({ status, n }) => (
              <div key={status} className="flex items-center justify-between gap-3 border-b border-line py-2">
                <dt className="flex items-center gap-2 text-label font-normal">
                  <span className={cn("size-2 rounded-sm", STATUS_BAR[status])} aria-hidden="true" />
                  {labels[status]}
                </dt>
                <dd className="tnum text-label">{n}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-4 text-caption text-ink-2">
            {tasks.filter(isOpen).length} of {tasks.length} tasks are still open.
          </p>
        </Panel>

        <Panel title={`Actions used per agent, ${usage.periodLabel}`} className="xl:col-span-2">
          <div className="grid gap-x-10 gap-y-3 lg:grid-cols-2">
            {usage.byAgent.map((row) => {
              const agent = agents.find((a) => a.id === row.agentId);
              if (!agent) return null;
              return (
                <div key={row.agentId} className="grid grid-cols-[minmax(0,11rem)_minmax(0,1fr)_3.5rem] items-center gap-3">
                  <span className="truncate text-label font-normal">{agent.name}</span>
                  <span className="h-2 overflow-hidden rounded-full bg-paper-2">
                    <span className="block h-full rounded-full bg-ink/70" style={{ width: `${(row.actions / maxActions) * 100}%` }} />
                  </span>
                  <span className="tnum text-end text-label">{count(row.actions)}</span>
                </div>
              );
            })}
          </div>
          <p className="mt-5 border-t border-line pt-3 text-label font-normal text-ink-2">
            <span className="tnum font-semibold text-ink">{count(usage.actionsUsed)}</span> of {count(usage.actionsLimit)} actions used, estimated cost{" "}
            <span className="num font-semibold text-ink">{money(usage.cost)}</span>. Mock values.
          </p>
        </Panel>
      </div>
    </div>
  );
}
