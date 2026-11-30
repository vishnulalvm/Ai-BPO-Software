import { ArrowRight, Check, CircleAlert, ShieldCheck } from "lucide-react";
import type { ReactNode } from "react";
import { ApprovalActions } from "../components/ApprovalActions";
import { AgentMark, AgentStatusLabel, ToneDot } from "../components/Badges";
import { EmptyState, PageHeader, Panel } from "../components/Common";
import { Button } from "../components/ui/Button";
import { Progress, Tip } from "../components/ui/Fields";
import { cn, count, money, relative } from "../lib/format";
import { href } from "../lib/route";
import { agentStatus } from "../lib/selectors";
import { useStore } from "../store/useStore";

interface MetricCardProps {
  label: string;
  value: ReactNode;
  note?: string;
  to: string;
  tone?: "warn" | "bad";
  tip?: string;
}

/** A metric that is also a link to the screen where the number comes from. */
function MetricCard({ label, value, note, to, tone, tip }: MetricCardProps) {
  return (
    <div className="group relative bg-surface p-4 transition-colors hover:bg-paper/60">
      <div className="flex items-center gap-1.5 text-caption text-ink-2">
        <a href={href(to)} className="outline-none after:absolute after:inset-0 focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-accent">
          {label}
        </a>
        {tip && (
          <span className="relative z-1">
            <Tip text={tip} />
          </span>
        )}
      </div>
      <p className={cn("tnum mt-2 text-figure", tone === "warn" && "text-warn", tone === "bad" && "text-bad")}>{value}</p>
      <p className="mt-1 flex items-center justify-between gap-2 text-caption text-ink-2">
        <span className="truncate">{note}</span>
        <ArrowRight className="size-3.5 shrink-0 opacity-0 transition-opacity group-hover:opacity-100" aria-hidden="true" />
      </p>
    </div>
  );
}

export function Overview() {
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const approvals = useStore((s) => s.approvals);
  const activity = useStore((s) => s.activity);
  const usage = useStore((s) => s.usage);
  const company = useStore((s) => s.company);
  const openTask = useStore((s) => s.openTask);

  const active = agents.filter((a) => a.enabled);
  const statuses = active.map((a) => ({ agent: a, status: agentStatus(a, tasks) }));
  const working = statuses.filter((s) => s.status === "working").length;
  const pending = approvals.filter((a) => a.status === "pending");
  const failed = tasks.filter((t) => t.status === "failed");
  const running = tasks.filter((t) => t.status === "running").length;
  const completedToday = active.reduce((sum, a) => sum + a.stats.completedToday, 0);
  const usedPct = Math.round((usage.actionsUsed / usage.actionsLimit) * 100);
  const today = new Intl.DateTimeFormat("en-IN", { weekday: "long", day: "numeric", month: "long" }).format(new Date());

  return (
    <div className="mx-auto max-w-340 space-y-6 px-4 py-6 sm:px-6">
      <PageHeader
        title="Overview"
        summary={`${today}. ${company.name} has ${working} of ${active.length} agents working right now.`}
        actions={
          <a href={href("/agents")} className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent px-3.5 text-label text-white transition-colors hover:bg-accent-strong">
            Open agents workspace
            <ArrowRight className="size-4" />
          </a>
        }
      />

      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line md:grid-cols-4 xl:grid-cols-7">
        <MetricCard label="Agents" value={active.length} note={`${agents.length - active.length} disabled`} to="/agents" />
        <MetricCard label="Working now" value={working} note={`${active.length - working} not running`} to="/agents?filter=working" />
        <MetricCard label="Tasks running" value={running} note="Across all agents" to="/tasks?status=running" />
        <MetricCard
          label="Waiting for approval"
          value={pending.length}
          note={pending.length ? `Oldest ${relative(pending.map((p) => p.requestedAt).sort()[0] ?? "").toLowerCase()}` : "Nothing waiting"}
          to="/approvals"
          tone={pending.length ? "warn" : undefined}
          tip="Tasks where an agent stopped and asked a person before going further."
        />
        <MetricCard label="Completed today" value={completedToday} note="Since midnight" to="/tasks?status=completed" />
        <MetricCard label="Failed" value={failed.length} note={failed.length ? "Needs a retry" : "No failures"} to="/tasks?status=failed" tone={failed.length ? "bad" : undefined} />
        <div className="col-span-2 md:col-span-2 xl:col-span-1">
          <MetricCard
            label="AI usage this period"
            value={<span className="num">{money(usage.cost)}</span>}
            note={`${usedPct}% of actions used`}
            to="/settings?section=billing"
            tip="A mock figure. An action is one step an agent takes, such as reading a document or preparing an entry."
          />
        </div>
      </div>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <div className="space-y-6">
          <Panel
            title="Tasks that need you"
            flush
            aside={
              <a href={href("/approvals")} className="text-label text-accent hover:underline hover:underline-offset-4">
                Open approvals
              </a>
            }
          >
            {pending.length + failed.length === 0 ? (
              <EmptyState icon={<Check />} title="Nothing needs you right now" body="Approval requests and failed tasks appear here as soon as an agent stops." />
            ) : (
              <ul className="divide-y divide-line">
                {failed.map((task) => (
                  <li key={task.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
                    <CircleAlert className="size-4 shrink-0 text-bad" aria-hidden="true" />
                    <div className="min-w-0 flex-1 basis-56">
                      <button type="button" onClick={() => openTask(task.id)} className="block max-w-full truncate rounded text-start text-label hover:underline hover:underline-offset-4">
                        {task.title}
                      </button>
                      <p className="line-clamp-1 text-caption text-ink-2">{task.failure}</p>
                    </div>
                    <Button size="sm" onClick={() => openTask(task.id)}>
                      Review task
                    </Button>
                  </li>
                ))}
                {pending.map((approval) => {
                  const task = tasks.find((t) => t.id === approval.taskId);
                  return (
                    <li key={approval.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
                      <ShieldCheck className="size-4 shrink-0 text-warn" aria-hidden="true" />
                      <div className="min-w-0 flex-1 basis-56">
                        <button type="button" onClick={() => openTask(approval.taskId)} className="block max-w-full truncate rounded text-start text-label hover:underline hover:underline-offset-4">
                          {task?.title ?? approval.action}
                        </button>
                        <p className="truncate text-caption text-ink-2">
                          {approval.action}, requested {relative(approval.requestedAt).toLowerCase()}
                        </p>
                      </div>
                      {approval.amount !== undefined && <span className="num text-label">{money(approval.amount)}</span>}
                      <ApprovalActions approval={approval} />
                    </li>
                  );
                })}
              </ul>
            )}
          </Panel>

          <Panel title="Agent health" flush>
            <div className="overflow-x-auto">
              <table className="w-full min-w-140 text-start">
                <thead>
                  <tr className="border-b border-line text-caption text-ink-2">
                    <th className="px-4 py-2 text-start font-medium">Agent</th>
                    <th className="px-3 py-2 text-start font-medium">Status</th>
                    <th className="px-3 py-2 text-end font-medium">Open</th>
                    <th className="px-3 py-2 text-end font-medium">Done today</th>
                    <th className="px-4 py-2 text-end font-medium">
                      <span className="inline-flex items-center gap-1">
                        Success, 7 days <Tip text="Share of finished tasks that completed without failing, over the last 7 days." />
                      </span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {statuses.map(({ agent, status }) => {
                    const total = agent.stats.succeeded7d + agent.stats.failed7d;
                    const rate = total ? Math.round((agent.stats.succeeded7d / total) * 100) : null;
                    const open = tasks.filter((t) => t.agentId === agent.id && ["queued", "running", "waiting_approval", "paused", "failed"].includes(t.status)).length;
                    return (
                      <tr key={agent.id} className="h-11">
                        <td className="px-4">
                          <a href={href(`/agents/${agent.id}`)} className="flex items-center gap-2.5 rounded hover:underline hover:underline-offset-4">
                            <AgentMark agent={agent} size="sm" />
                            <span className="truncate text-label">{agent.name}</span>
                          </a>
                        </td>
                        <td className="px-3"><AgentStatusLabel status={status} /></td>
                        <td className="tnum px-3 text-end text-label font-normal">{open}</td>
                        <td className="tnum px-3 text-end text-label font-normal">{agent.stats.completedToday}</td>
                        <td className={cn("tnum px-4 text-end text-label font-normal", rate !== null && rate < 97 && "text-warn")}>{rate === null ? "No runs yet" : `${rate}%`}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>

        <div className="space-y-6">
          <Panel
            title="Recent activity"
            flush
            aside={
              <a href={href("/activity")} className="text-label text-accent hover:underline hover:underline-offset-4">
                View all
              </a>
            }
          >
            <ol className="divide-y divide-line">
              {activity.slice(0, 8).map((event) => {
                const agent = agents.find((a) => a.id === event.agentId);
                return (
                  <li key={event.id} className="flex items-baseline gap-2.5 px-4 py-2.5">
                    <span className="relative -top-px"><ToneDot tone={event.outcome} /></span>
                    <div className="min-w-0 flex-1">
                      {event.taskId ? (
                        <button type="button" onClick={() => openTask(event.taskId ?? null)} className="rounded text-start text-label font-normal hover:underline hover:underline-offset-4">
                          {event.message}
                        </button>
                      ) : (
                        <p className="text-label font-normal">{event.message}</p>
                      )}
                      <p className="text-caption text-ink-2">
                        {agent ? `${agent.name}, ` : ""}
                        {relative(event.at).toLowerCase()}
                      </p>
                    </div>
                  </li>
                );
              })}
            </ol>
          </Panel>

          <Panel title={`Usage, ${usage.periodLabel}`}>
            <div className="flex items-baseline justify-between gap-3">
              <p className="tnum text-label font-normal">
                <span className="font-semibold">{count(usage.actionsUsed)}</span> of {count(usage.actionsLimit)} actions
              </p>
              <p className="tnum text-caption text-ink-2">{usedPct}%</p>
            </div>
            <div className="mt-2">
              <Progress value={usedPct} label="Actions used this period" />
            </div>
            <p className="mt-3 text-caption text-ink-2">Mock billing figures. The prototype makes no AI calls and incurs no cost.</p>
          </Panel>
        </div>
      </div>
    </div>
  );
}
