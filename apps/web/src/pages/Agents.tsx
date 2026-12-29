import { ArrowUpRight, Ellipsis, Eye, MessageSquare, Network, Pause, Pencil, Play, Plus, Sparkles, Workflow } from "lucide-react";
import { AGENT_ICONS } from "../components/Badges";
import { ToolStack } from "../components/Tools";
import { Button, IconButton } from "../components/ui/Button";
import { Switch } from "../components/ui/Fields";
import { Menu, type MenuItem } from "../components/ui/Menu";
import { firstTime } from "../lib/entrance";
import { cn, pluralize } from "../lib/format";
import { plainLine } from "../lib/markdown";
import { href, navigate } from "../lib/route";
import { agentStatus, AGENT_STATUS_LABEL, HUES, isOpen, PROVIDER_LABEL } from "../lib/selectors";
import { LEVEL_LABEL } from "../lib/hierarchy";
import { defaultWorkflow } from "../lib/workflow";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Agent } from "../types";
import { AgentsHeader } from "./AgentsHeader";

export function Agents() {
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const departments = useStore((s) => s.company.departments);
  const updateAgent = useStore((s) => s.updateAgent);
  const on = agents.filter((a) => a.enabled).length;
  const canEdit = useCan("agents.edit");
  const canChat = useCan("chat.use");
  const openAgentChat = useStore((s) => s.openAgentChat);
  const toast = useStore((s) => s.toast);
  const hierarchy = useStore((s) => s.settings.hierarchy);

  /** What can be done with an agent from its card. Only what this person may do, and what works now. */
  const actions = (agent: Agent): MenuItem[] => [
    ...(canChat && agent.enabled ? [{ label: "Chat with agent", icon: <MessageSquare />, onSelect: () => openAgentChat(agent.id) }] : []),
    canEdit
      ? { label: "Edit agent", icon: <Pencil />, onSelect: () => navigate(`/agents/${agent.id}`) }
      : { label: "View agent", icon: <Eye />, onSelect: () => navigate(`/agents/${agent.id}`) },
    ...(canEdit && agent.enabled
      ? [
          agent.paused
            ? {
                label: "Resume agent",
                icon: <Play />,
                hint: "It takes up its queued tasks again",
                onSelect: () => {
                  void updateAgent(agent.id, { paused: false });
                  toast(`${agent.name} resumed`, "info");
                },
              }
            : {
                label: "Pause agent",
                icon: <Pause />,
                hint: "It starts no new task until resumed",
                onSelect: () => {
                  void updateAgent(agent.id, { paused: true });
                  toast(`${agent.name} paused`, "info");
                },
              },
        ]
      : []),
  ];

  return (
    <div className="min-h-full bg-paper">
      <div className="mx-auto max-w-300 px-4 py-6 sm:px-6">
        <div className="mb-6">
          <AgentsHeader
            view="cards"
            summary={`${on} of ${pluralize(agents.length, "agent")} switched on. Each one runs its own workflow and gets a column on the board.`}
          >
            {canEdit && (
              <>
                {!hierarchy && agents.length > 1 && (
                  <Button className="rounded-xl" icon={<Network className="size-4" />} onClick={() => navigate("/agents?view=hierarchy")}>
                    Set up hierarchy
                  </Button>
                )}
                <Button className="rounded-xl" icon={<Sparkles className="size-4" />} onClick={() => navigate("/chat?to=designer")}>
                  Design a team
                </Button>
                <Button variant="primary" className="rounded-xl" icon={<Plus className="size-4" />} onClick={() => navigate("/agents/new")}>
                  New agent
                </Button>
              </>
            )}
          </AgentsHeader>
        </div>

        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {agents.map((agent, i) => {
            const hue = HUES[agent.hue];
            const Icon = AGENT_ICONS[agent.icon];
            const mine = tasks.filter((t) => t.agentId === agent.id);
            const running = mine.filter((t) => t.status === "running").length;
            const open = mine.filter(isOpen).length;
            const steps = (agent.workflow ?? defaultWorkflow(agent)).nodes.length;
            const status = agentStatus(agent, tasks);
            return (
              <li
                key={agent.id}
                data-entering={firstTime(`agent:${agent.id}`)}
                style={{ animationDelay: `${i * 45}ms` }}
                className="lift group relative flex entering:animate-rise-in flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-card hover:border-line-2"
              >
                {/* A wash of the agent's colour across the top of the card. */}
                <div
                  aria-hidden="true"
                  className={cn("absolute inset-x-0 top-0 h-24 transition-opacity", !agent.enabled && "opacity-40")}
                  style={{ background: `linear-gradient(180deg, ${hue.bg} 0%, ${hue.soft} 60%, transparent 100%)` }}
                />
                <div className="relative flex items-start gap-3 p-4 pb-0">
                  <span
                    className={cn(
                      "flex size-11 shrink-0 items-center justify-center rounded-xl transition-transform duration-300 group-hover:scale-105 group-hover:-rotate-3",
                      !agent.enabled && "grayscale",
                    )}
                    style={{ background: hue.pastel, color: hue.fg }}
                  >
                    <Icon className="size-5" strokeWidth={2.25} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <h2 className="flex items-center gap-1 text-heading">
                      <a
                        href={href(`/agents/${agent.id}`)}
                        className="truncate outline-none after:absolute after:inset-0 after:rounded-2xl focus-visible:after:outline-2 focus-visible:after:outline-accent"
                      >
                        {agent.name}
                      </a>
                      <ArrowUpRight className="size-3.5 shrink-0 -translate-x-1 text-ink-3 opacity-0 transition-all group-hover:translate-x-0 group-hover:opacity-100" />
                    </h2>
                    <p className="truncate text-caption text-ink-2">
                      {departments.find((d) => d.id === agent.departmentId)?.name ?? "No department"}
                      {hierarchy && agent.level && agent.level !== "agent" && ` · ${LEVEL_LABEL[agent.level]}`}
                    </p>
                  </div>
                  <span className="relative z-1 flex items-center gap-2">
                    <Switch
                      checked={agent.enabled}
                      onChange={(enabled) => updateAgent(agent.id, { enabled })}
                      label={`${agent.name} enabled`}
                    />
                    <Menu
                      trigger={(props) => (
                        <IconButton label={`${agent.name} actions`} size="sm" {...props}>
                          <Ellipsis className="size-4" />
                        </IconButton>
                      )}
                      items={actions(agent)}
                    />
                  </span>
                </div>

                <p className={cn("relative mt-3 line-clamp-2 min-h-10 flex-1 px-4 text-body", agent.enabled ? "text-ink-2" : "text-ink-3")}>
                  {plainLine(agent.description) || "No description yet."}
                </p>

                <dl className="relative mx-4 mt-4 grid grid-cols-3 divide-x divide-line rounded-xl bg-paper text-center">
                  <div className="py-2">
                    <dt className="text-caption text-ink-3">Running</dt>
                    <dd className="tnum text-label" style={{ color: running ? hue.fg : undefined }}>
                      {running}
                    </dd>
                  </div>
                  <div className="py-2">
                    <dt className="text-caption text-ink-3">Open</dt>
                    <dd className="tnum text-label">{open}</dd>
                  </div>
                  <div className="py-2">
                    <dt className="text-caption text-ink-3">Done today</dt>
                    <dd className="tnum text-label">{agent.stats.completedToday}</dd>
                  </div>
                </dl>

                <div className="relative mt-4 flex items-center justify-between gap-2 border-t border-line px-4 py-3 text-caption text-ink-2">
                  <span className="flex items-center gap-1.5">
                    {agent.enabled ? (
                      <span>{AGENT_STATUS_LABEL[status]}</span>
                    ) : (
                      <span className="rounded-md bg-paper-2 px-1.5 font-medium text-ink-3">Off</span>
                    )}
                    <span aria-hidden="true" className="text-line-2">
                      ·
                    </span>
                    <Workflow className="size-3.5" />
                    {pluralize(steps, "step")}
                    <span aria-hidden="true" className="text-line-2">
                      ·
                    </span>
                    {PROVIDER_LABEL[agent.provider]}
                  </span>
                  <ToolStack toolIds={agent.tools} max={3} />
                </div>
              </li>
            );
          })}
          {canEdit && (
            <li
              data-entering={firstTime("agent:new")}
              style={{ animationDelay: `${agents.length * 45}ms` }}
              className="entering:animate-rise-in"
            >
              <a
                href={href("/agents/new")}
                className="group flex h-full min-h-56 flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-line-2 text-label text-ink-2 transition-colors hover:border-accent hover:bg-accent-soft/40 hover:text-accent"
              >
                <span className="flex size-11 items-center justify-center rounded-xl bg-paper-2 transition-all duration-300 group-hover:rotate-90 group-hover:bg-accent group-hover:text-white">
                  <Plus className="size-5" />
                </span>
                New agent
              </a>
            </li>
          )}
        </ul>
      </div>
    </div>
  );
}
