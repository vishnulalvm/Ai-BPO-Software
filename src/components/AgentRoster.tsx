import { ArrowDown, ArrowUp, Pencil } from "lucide-react";
import { useState } from "react";
import { useStore } from "../store/useStore";
import { AgentConfigModal } from "./AgentConfigModal";
import { AgentMark } from "./Badges";
import { Button, IconButton } from "./ui/Button";
import { Switch } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

/** Reorder, enable, disable and edit agents. Used in Settings and in the "Configure agents" dialog. */
export function AgentRoster() {
  const agents = useStore((s) => s.agents);
  const departments = useStore((s) => s.company.departments);
  const moveAgent = useStore((s) => s.moveAgent);
  const updateAgent = useStore((s) => s.updateAgent);
  const [editing, setEditing] = useState<string | null>(null);

  return (
    <>
      <ul className="divide-y divide-line">
        {agents.map((agent, i) => (
          <li key={agent.id} className="flex items-center gap-3 py-2.5">
            <div className="flex flex-col">
              <IconButton label={`Move ${agent.name} up`} size="sm" className="h-5" disabled={i === 0} onClick={() => moveAgent(agent.id, -1)}>
                <ArrowUp className="size-3.5" />
              </IconButton>
              <IconButton label={`Move ${agent.name} down`} size="sm" className="h-5" disabled={i === agents.length - 1} onClick={() => moveAgent(agent.id, 1)}>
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
            <IconButton label={`Edit ${agent.name}`} size="sm" onClick={() => setEditing(agent.id)}>
              <Pencil className="size-3.5" />
            </IconButton>
            <Switch checked={agent.enabled} onChange={(enabled) => updateAgent(agent.id, { enabled })} label={`${agent.name} enabled`} />
          </li>
        ))}
      </ul>
      {editing && <AgentConfigModal agentId={editing} onClose={() => setEditing(null)} />}
    </>
  );
}

export function ConfigureAgentsModal({ onClose, onAdd }: { onClose: () => void; onAdd: () => void }) {
  return (
    <Modal
      title="Configure agents"
      description="Set the column order, switch agents on or off, or edit one. The workspace is built from this list."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onAdd}>Add agent</Button>
          <Button variant="primary" data-autofocus onClick={onClose}>
            Done
          </Button>
        </>
      }
    >
      <AgentRoster />
    </Modal>
  );
}
