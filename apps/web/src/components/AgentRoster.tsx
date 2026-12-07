import { ArrowDown, ArrowUp, Pencil } from "lucide-react";
import { useStore } from "../store/useStore";
import { AgentMark } from "./Badges";
import { navigate } from "../lib/route";
import { IconButton } from "./ui/Button";
import { Switch } from "./ui/Fields";

/** Reorder, enable, disable and edit agents. The board builds its columns from this order. Edit opens the workflow builder. */
export function AgentRoster() {
  const agents = useStore((s) => s.agents);
  const departments = useStore((s) => s.company.departments);
  const moveAgent = useStore((s) => s.moveAgent);
  const updateAgent = useStore((s) => s.updateAgent);

  return (
    <>
      <ul className="divide-y divide-line">
        {agents.map((agent, i) => (
          <li key={agent.id} className="flex items-center gap-3 py-2.5">
            <div className="flex flex-col">
              <IconButton
                label={`Move ${agent.name} up`}
                size="sm"
                className="h-5"
                disabled={i === 0}
                onClick={() => moveAgent(agent.id, -1)}
              >
                <ArrowUp className="size-3.5" />
              </IconButton>
              <IconButton
                label={`Move ${agent.name} down`}
                size="sm"
                className="h-5"
                disabled={i === agents.length - 1}
                onClick={() => moveAgent(agent.id, 1)}
              >
                <ArrowDown className="size-3.5" />
              </IconButton>
            </div>
            <AgentMark agent={agent} />
            <div className="min-w-0 flex-1">
              <p className={agent.enabled ? "truncate text-label" : "truncate text-label text-ink-2"}>{agent.name}</p>
              <p className="truncate text-caption text-ink-2">
                {departments.find((d) => d.id === agent.departmentId)?.name ?? "No department"}
                {!agent.enabled && ", disabled"}
              </p>
            </div>
            <IconButton label={`Edit ${agent.name}`} size="sm" onClick={() => navigate(`/agents/${agent.id}`)}>
              <Pencil className="size-3.5" />
            </IconButton>
            <Switch checked={agent.enabled} onChange={(enabled) => updateAgent(agent.id, { enabled })} label={`${agent.name} enabled`} />
          </li>
        ))}
      </ul>
    </>
  );
}
