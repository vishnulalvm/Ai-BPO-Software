import { Plus, SearchX } from "lucide-react";
import { useMemo, useState } from "react";
import { AgentMark, PriorityBadge, StatusBadge } from "../components/Badges";
import { EmptyState, PageHeader } from "../components/Common";
import { NewTaskModal } from "../components/NewTaskModal";
import { Button } from "../components/ui/Button";
import { Progress, SearchInput, Select } from "../components/ui/Fields";
import { pluralize, relative } from "../lib/format";
import { byBoardOrder, isOpen, PRIORITY_RANK } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { TaskStatus } from "../types";

type StatusFilter = "all" | "open" | TaskStatus;

export function Tasks({ initialStatus }: { initialStatus?: string | null }) {
  const tasks = useStore((s) => s.tasks);
  const agents = useStore((s) => s.agents);
  const labels = useStore((s) => s.settings.statusLabels);
  const openTask = useStore((s) => s.openTask);

  const [status, setStatus] = useState<StatusFilter>(initialStatus && (initialStatus === "open" || initialStatus in labels) ? (initialStatus as StatusFilter) : "all");
  const [agentId, setAgentId] = useState("all");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<"status" | "updated" | "priority">("status");
  const [adding, setAdding] = useState(false);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return tasks
      .filter((t) => (status === "all" ? true : status === "open" ? isOpen(t) : t.status === status))
      .filter((t) => agentId === "all" || t.agentId === agentId)
      .filter((t) => !q || `${t.id} ${t.title} ${t.description} ${t.category}`.toLowerCase().includes(q))
      .sort((a, b) => {
        if (sort === "updated") return b.updatedAt.localeCompare(a.updatedAt);
        if (sort === "priority") return PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority] || byBoardOrder(a, b);
        return byBoardOrder(a, b);
      });
  }, [tasks, status, agentId, query, sort]);

  const filtered = status !== "all" || agentId !== "all" || Boolean(query.trim());

  return (
    <div className="mx-auto max-w-340 space-y-4 px-4 py-6 sm:px-6">
      <PageHeader
        title="Tasks"
        summary={`${pluralize(tasks.length, "task")} across ${pluralize(agents.length, "agent")}. ${tasks.filter(isOpen).length} are still open.`}
        actions={
          <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setAdding(true)}>
            Add task
          </Button>
        }
      />

      <div className="flex flex-wrap items-center gap-2">
        <SearchInput value={query} onChange={setQuery} placeholder="Search by title or task ID" label="Search tasks" className="w-full sm:w-72" />
        <Select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value as StatusFilter)} className="w-52">
          <option value="all">All statuses</option>
          <option value="open">All open tasks</option>
          {(Object.keys(labels) as TaskStatus[]).map((s) => (
            <option key={s} value={s}>
              {labels[s]}
            </option>
          ))}
        </Select>
        <Select aria-label="Filter by agent" value={agentId} onChange={(e) => setAgentId(e.target.value)} className="w-52">
          <option value="all">All agents</option>
          {agents.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </Select>
        <Select aria-label="Sort tasks" value={sort} onChange={(e) => setSort(e.target.value as typeof sort)} className="ms-auto w-44">
          <option value="status">Sort by status</option>
          <option value="updated">Sort by last update</option>
          <option value="priority">Sort by priority</option>
        </Select>
      </div>

      <div className="overflow-hidden rounded-lg border border-line bg-surface">
        <div className="overflow-x-auto">
          <table className="w-full min-w-200">
            <thead>
              <tr className="border-b border-line bg-paper/60 text-caption text-ink-2">
                <th className="w-24 px-4 py-2 text-start font-medium">ID</th>
                <th className="px-3 py-2 text-start font-medium">Task</th>
                <th className="px-3 py-2 text-start font-medium">Agent</th>
                <th className="px-3 py-2 text-start font-medium">Status</th>
                <th className="px-3 py-2 text-start font-medium">Priority</th>
                <th className="w-32 px-3 py-2 text-start font-medium">Progress</th>
                <th className="px-4 py-2 text-end font-medium">Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((task) => {
                const agent = agents.find((a) => a.id === task.agentId);
                return (
                  <tr key={task.id} className="h-13 transition-colors hover:bg-paper/50">
                    <td className="mono px-4 text-caption text-ink-2">{task.id}</td>
                    <td className="max-w-90 px-3">
                      <button type="button" onClick={() => openTask(task.id)} className="block max-w-full truncate rounded text-start text-label hover:underline hover:underline-offset-4">
                        {task.title}
                      </button>
                      <span className="block truncate text-caption text-ink-2">{task.category}</span>
                    </td>
                    <td className="px-3">
                      {agent && (
                        <span className="flex items-center gap-2">
                          <AgentMark agent={agent} size="sm" />
                          <span className="truncate text-label font-normal">{agent.name}</span>
                        </span>
                      )}
                    </td>
                    <td className="px-3"><StatusBadge status={task.status} /></td>
                    <td className="px-3"><PriorityBadge priority={task.priority} /></td>
                    <td className="px-3">
                      {isOpen(task) && task.progress > 0 ? (
                        <span className="flex items-center gap-2">
                          <Progress value={task.progress} label={`${task.title} progress`} tone={task.status === "failed" ? "bad" : task.status === "waiting_approval" ? "warn" : "accent"} />
                          <span className="tnum w-8 text-end text-caption text-ink-2">{task.progress}%</span>
                        </span>
                      ) : (
                        <span className="text-caption text-ink-3" aria-label="No progress to show">–</span>
                      )}
                    </td>
                    <td className="px-4 text-end text-caption whitespace-nowrap text-ink-2">{relative(task.updatedAt)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {rows.length === 0 && (
          <EmptyState
            icon={<SearchX />}
            title={filtered ? "No tasks match these filters" : "No tasks yet"}
            body={filtered ? "Clear the filters to see every task." : "Tasks appear here when an agent picks up work or you add one."}
            action={
              filtered ? (
                <Button
                  onClick={() => {
                    setQuery("");
                    setStatus("all");
                    setAgentId("all");
                  }}
                >
                  Clear filters
                </Button>
              ) : (
                <Button variant="primary" onClick={() => setAdding(true)}>
                  Add task
                </Button>
              )
            }
          />
        )}
      </div>

      {adding && <NewTaskModal onClose={() => setAdding(false)} />}
    </div>
  );
}
