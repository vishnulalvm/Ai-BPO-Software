import { Plus, SearchX, SlidersHorizontal } from "lucide-react";
import { useMemo, useState } from "react";
import { AgentConfigModal } from "../components/AgentConfigModal";
import { ConfigureAgentsModal } from "../components/AgentRoster";
import { AgentSection } from "../components/AgentSection";
import { EmptyState, PageHeader } from "../components/Common";
import { NewTaskModal } from "../components/NewTaskModal";
import { Button } from "../components/ui/Button";
import { SearchInput, Segmented, Select } from "../components/ui/Fields";
import { agentStatus, byBoardOrder, isOpen } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Approval } from "../types";

type Filter = "all" | "working" | "approval" | "idle" | "attention";
type Sort = "board" | "name" | "open" | "recent";

type Dialog = { kind: "add" } | { kind: "configure" } | { kind: "edit"; agentId: string } | { kind: "task"; agentId: string } | null;

export function AgentsWorkspace({ initialFilter }: { initialFilter?: string | null }) {
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const approvals = useStore((s) => s.approvals);

  const [filter, setFilter] = useState<Filter>(
    initialFilter && ["working", "approval", "idle", "attention"].includes(initialFilter) ? (initialFilter as Filter) : "all",
  );
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>("board");
  const [dialog, setDialog] = useState<Dialog>(null);

  const approvalByTask = useMemo(() => {
    const map = new Map<string, Approval>();
    for (const a of approvals) if (a.status === "pending") map.set(a.taskId, a);
    return map;
  }, [approvals]);

  const columns = useMemo(() => {
    const q = query.trim().toLowerCase();
    return agents
      .filter((a) => a.enabled)
      .map((agent) => {
        const all = tasks.filter((t) => t.agentId === agent.id);
        const visible = (q ? all.filter((t) => `${t.id} ${t.title} ${t.description} ${t.category}`.toLowerCase().includes(q)) : all).sort(byBoardOrder);
        return { agent, all, visible, status: agentStatus(agent, tasks), approvals: all.filter((t) => t.status === "waiting_approval").length };
      });
  }, [agents, tasks, query]);

  const counts: Record<Filter, number> = {
    all: columns.length,
    working: columns.filter((c) => c.status === "working").length,
    approval: columns.filter((c) => c.approvals > 0).length,
    idle: columns.filter((c) => c.status === "idle" || c.status === "paused").length,
    attention: columns.filter((c) => c.status === "attention").length,
  };

  const shown = columns
    .filter((c) => {
      if (query.trim() && c.visible.length === 0) return false;
      if (filter === "working") return c.status === "working";
      if (filter === "approval") return c.approvals > 0;
      if (filter === "idle") return c.status === "idle" || c.status === "paused";
      if (filter === "attention") return c.status === "attention";
      return true;
    })
    .sort((a, b) => {
      if (sort === "name") return a.agent.name.localeCompare(b.agent.name);
      if (sort === "open") return b.all.filter(isOpen).length - a.all.filter(isOpen).length;
      if (sort === "recent") return b.agent.lastActivityAt.localeCompare(a.agent.lastActivityAt);
      return 0;
    });

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 space-y-4 px-4 pt-6 pb-4 sm:px-6">
        <PageHeader
          title="Agents workspace"
          actions={
            <>
              <Button icon={<SlidersHorizontal className="size-4" />} onClick={() => setDialog({ kind: "configure" })}>
                Configure agents
              </Button>
              <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setDialog({ kind: "add" })}>
                Add agent
              </Button>
            </>
          }
        />

        <div className="flex flex-wrap items-center gap-2">
          <Segmented<Filter>
            label="Filter agents"
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: "All agents", count: counts.all },
              { value: "working", label: "Working", count: counts.working },
              { value: "approval", label: "Waiting for approval", count: counts.approval },
              { value: "idle", label: "Idle", count: counts.idle },
              { value: "attention", label: "Needs attention", count: counts.attention },
            ]}
          />
          <div className="ms-auto flex w-full items-center gap-2 sm:w-auto">
            <SearchInput value={query} onChange={setQuery} placeholder="Search tasks" label="Search tasks on the board" className="min-w-0 flex-1 sm:w-56" />
            <Select aria-label="Sort agents" value={sort} onChange={(e) => setSort(e.target.value as Sort)} className="w-44 shrink-0">
              <option value="board">Board order</option>
              <option value="name">Name</option>
              <option value="open">Most open tasks</option>
              <option value="recent">Latest activity</option>
            </Select>
          </div>
        </div>
      </div>

      {shown.length === 0 ? (
        <div className="mx-4 rounded-lg border border-dashed border-line-2 sm:mx-6">
          <EmptyState
            icon={<SearchX />}
            title={query.trim() ? `No tasks match “${query.trim()}”` : "No agents match this filter"}
            body={query.trim() ? "Check the spelling, or search by task ID or vendor name." : "Agents move between filters as their tasks change."}
            action={
              <Button
                onClick={() => {
                  setQuery("");
                  setFilter("all");
                }}
              >
                Show all agents
              </Button>
            }
          />
        </div>
      ) : (
        <div className="quiet-scroll min-h-0 flex-1 snap-x snap-mandatory scroll-px-4 overflow-auto border-t border-line sm:snap-none sm:scroll-px-6">
          <div className="flex min-h-full w-max divide-x divide-line px-1 pb-8 sm:px-3">
            {shown.map((c) => (
              <div key={c.agent.id} className="px-3">
                <AgentSection
                  agent={c.agent}
                  status={c.status}
                  tasks={c.visible}
                  allTasks={c.all}
                  approvalByTask={approvalByTask}
                  searching={Boolean(query.trim())}
                  onAddTask={(agentId) => setDialog({ kind: "task", agentId })}
                  onEdit={(agentId) => setDialog({ kind: "edit", agentId })}
                />
              </div>
            ))}
          </div>
        </div>
      )}

      {dialog?.kind === "add" && <AgentConfigModal onClose={() => setDialog(null)} />}
      {dialog?.kind === "edit" && <AgentConfigModal agentId={dialog.agentId} onClose={() => setDialog(null)} />}
      {dialog?.kind === "configure" && <ConfigureAgentsModal onClose={() => setDialog(null)} onAdd={() => setDialog({ kind: "add" })} />}
      {dialog?.kind === "task" && <NewTaskModal agentId={dialog.agentId} onClose={() => setDialog(null)} />}
    </div>
  );
}
