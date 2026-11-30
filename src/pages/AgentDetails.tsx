import { ArrowLeft, Bot, Pause, Pencil, Play } from "lucide-react";
import { useState } from "react";
import { AgentConfigModal } from "../components/AgentConfigModal";
import { AgentMark, AgentStatusLabel, StatusBadge, ToneDot } from "../components/Badges";
import { EmptyState, FactRow, Panel } from "../components/Common";
import { Button } from "../components/ui/Button";
import { Tip } from "../components/ui/Fields";
import { cn, relative } from "../lib/format";
import { href } from "../lib/route";
import { agentStatus, isOpen, POLICY_HELP, POLICY_LABEL, PROVIDER_LABEL } from "../lib/selectors";
import { useStore } from "../store/useStore";

function Stat({ label, value, tone }: { label: string; value: string | number; tone?: "bad" | "ok" }) {
  return (
    <div className="bg-surface p-4">
      <p className="text-caption text-ink-2">{label}</p>
      <p className={cn("tnum mt-1.5 text-figure", tone === "bad" && "text-bad", tone === "ok" && "text-ok")}>{value}</p>
    </div>
  );
}

export function AgentDetails({ agentId }: { agentId: string }) {
  const agent = useStore((s) => s.agents.find((a) => a.id === agentId));
  const tasks = useStore((s) => s.tasks);
  const activity = useStore((s) => s.activity);
  const integrations = useStore((s) => s.integrations);
  const departments = useStore((s) => s.company.departments);
  const openTask = useStore((s) => s.openTask);
  const updateAgent = useStore((s) => s.updateAgent);
  const toast = useStore((s) => s.toast);
  const [editing, setEditing] = useState(false);

  if (!agent) {
    return (
      <div className="px-4 py-6 sm:px-6">
        <div className="rounded-lg border border-dashed border-line-2">
          <EmptyState
            icon={<Bot />}
            title="This agent doesn't exist"
            body="It may have been removed when the demo data was reset."
            action={
              <a href={href("/agents")} className="inline-flex h-9 items-center rounded-md border border-line-2 bg-surface px-3.5 text-label hover:bg-paper">
                Back to agents workspace
              </a>
            }
          />
        </div>
      </div>
    );
  }

  const status = agentStatus(agent, tasks);
  const mine = tasks.filter((t) => t.agentId === agent.id).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  const history = activity.filter((e) => e.agentId === agent.id).slice(0, 10);
  const total = agent.stats.succeeded7d + agent.stats.failed7d;
  const tools = integrations.filter((i) => agent.tools.includes(i.id));

  return (
    <div className="mx-auto max-w-340 space-y-6 px-4 py-6 sm:px-6">
      <a href={href("/agents")} className="inline-flex items-center gap-1.5 rounded text-label font-normal text-ink-2 hover:text-ink">
        <ArrowLeft className="size-4" />
        Agents workspace
      </a>

      <div className="flex flex-wrap items-start gap-x-4 gap-y-4">
        <AgentMark agent={agent} size="lg" />
        <div className="min-w-0 flex-1 basis-72">
          <h1 className="text-title">{agent.name}</h1>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-ink-2">
            <AgentStatusLabel status={status} />
            <span aria-hidden="true" className="text-line-2">/</span>
            <span>{departments.find((d) => d.id === agent.departmentId)?.name ?? "No department"}</span>
            <span aria-hidden="true" className="text-line-2">/</span>
            <span>Last activity {relative(agent.lastActivityAt).toLowerCase()}</span>
          </div>
          <p className="mt-3 max-w-[65ch] text-body text-ink-2">{agent.purpose}</p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            icon={agent.paused ? <Play className="size-4" /> : <Pause className="size-4" />}
            disabled={!agent.enabled}
            onClick={() => {
              updateAgent(agent.id, { paused: !agent.paused });
              toast(agent.paused ? `${agent.name} resumed` : `${agent.name} paused`, "info");
            }}
          >
            {agent.paused ? "Resume agent" : "Pause agent"}
          </Button>
          <Button variant="primary" icon={<Pencil className="size-4" />} onClick={() => setEditing(true)}>
            Edit agent
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line lg:grid-cols-4">
        <Stat label="Completed today" value={agent.stats.completedToday} />
        <Stat label="Open tasks" value={mine.filter(isOpen).length} />
        <Stat label="Succeeded, 7 days" value={agent.stats.succeeded7d} />
        <Stat label="Failed, 7 days" value={agent.stats.failed7d} tone={agent.stats.failed7d > 0 ? "bad" : undefined} />
      </div>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <div className="space-y-6">
          <Panel title="Recent tasks" flush>
            {mine.length === 0 ? (
              <EmptyState compact title="No tasks yet" body="Tasks this agent picks up will be listed here." />
            ) : (
              <ul className="divide-y divide-line">
                {mine.map((task) => (
                  <li key={task.id} className="flex items-center gap-3 px-4 py-2.5">
                    <span className="mono w-18 shrink-0 text-caption text-ink-2 max-sm:hidden">{task.id}</span>
                    <button type="button" onClick={() => openTask(task.id)} className="min-w-0 flex-1 truncate rounded text-start text-label hover:underline hover:underline-offset-4">
                      {task.title}
                    </button>
                    <StatusBadge status={task.status} />
                    <span className="w-20 shrink-0 text-end text-caption text-ink-2 max-sm:hidden">{relative(task.updatedAt)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Activity history" flush>
            {history.length === 0 ? (
              <EmptyState compact title="No activity yet" body="What this agent does will be logged here." />
            ) : (
              <ol className="divide-y divide-line">
                {history.map((event) => (
                  <li key={event.id} className="flex items-baseline gap-2.5 px-4 py-2.5">
                    <span className="relative -top-px"><ToneDot tone={event.outcome} /></span>
                    <p className="min-w-0 flex-1 text-label font-normal">{event.message}</p>
                    <time dateTime={event.at} className="shrink-0 text-caption text-ink-2">{relative(event.at)}</time>
                  </li>
                ))}
              </ol>
            )}
          </Panel>
        </div>

        <div className="space-y-6">
          <Panel title="Configuration" aside={<Button size="sm" onClick={() => setEditing(true)}>Edit</Button>}>
            <dl>
              <FactRow label="State">{agent.enabled ? (agent.paused ? "Enabled, paused" : "Enabled") : "Disabled"}</FactRow>
              <FactRow label={<span className="inline-flex items-center gap-1">Model provider <Tip text="Mock setting. The prototype makes no AI calls and never asks for an API key." /></span>}>
                {PROVIDER_LABEL[agent.provider]}
              </FactRow>
              <FactRow label="Success rate, 7 days">
                <span className="tnum">{total ? `${Math.round((agent.stats.succeeded7d / total) * 100)}%` : "No runs yet"}</span>
              </FactRow>
            </dl>
            <div className="mt-4 rounded-md bg-paper px-3 py-2.5">
              <p className="text-caption text-ink-2">Approval policy</p>
              <p className="mt-0.5 text-label">{POLICY_LABEL[agent.approvalPolicy]}</p>
              <p className="mt-0.5 text-caption text-ink-2">{POLICY_HELP[agent.approvalPolicy]}</p>
            </div>
          </Panel>

          <Panel title="Tools and integrations" flush>
            {tools.length === 0 ? (
              <EmptyState compact title="No tools connected" body="Edit the agent to choose which integrations it can use." />
            ) : (
              <ul className="divide-y divide-line">
                {tools.map((tool) => (
                  <li key={tool.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                    <div className="min-w-0">
                      <p className="text-label">{tool.name}</p>
                      <p className="truncate text-caption text-ink-2">{tool.account ?? "Not connected yet"}</p>
                    </div>
                    <span className={cn("shrink-0 text-caption", tool.status === "connected" ? "text-ok" : tool.status === "attention" ? "font-medium text-bad" : "text-ink-2")}>
                      {tool.status === "connected" ? "Connected" : tool.status === "attention" ? "Needs attention" : "Not connected"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <div className="border-t border-line px-4 py-2.5">
              <a href={href("/integrations")} className="text-label text-accent hover:underline hover:underline-offset-4">
                Manage integrations
              </a>
            </div>
          </Panel>
        </div>
      </div>

      {editing && <AgentConfigModal agentId={agent.id} onClose={() => setEditing(false)} />}
    </div>
  );
}
