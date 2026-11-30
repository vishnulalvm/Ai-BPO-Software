import { SearchX } from "lucide-react";
import { useMemo, useState } from "react";
import { AgentMark, TONE_LABEL, ToneDot } from "../components/Badges";
import { EmptyState, PageHeader } from "../components/Common";
import { Button } from "../components/ui/Button";
import { SearchInput, Select } from "../components/ui/Fields";
import { clock, fullTime, isToday, pluralize, shortDate } from "../lib/format";
import { useStore } from "../store/useStore";
import type { ActivityType, EventTone } from "../types";

const TYPE_LABEL: Record<ActivityType, string> = {
  task: "Task",
  approval: "Approval",
  agent: "Agent",
  integration: "Integration",
  system: "System",
};

export function Activity() {
  const activity = useStore((s) => s.activity);
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const openTask = useStore((s) => s.openTask);

  const [query, setQuery] = useState("");
  const [type, setType] = useState<"all" | ActivityType>("all");
  const [agentId, setAgentId] = useState("all");
  const [outcome, setOutcome] = useState<"all" | EventTone>("all");

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return activity
      .filter((e) => type === "all" || e.type === type)
      .filter((e) => agentId === "all" || e.agentId === agentId)
      .filter((e) => outcome === "all" || e.outcome === outcome)
      .filter((e) => !q || `${e.message} ${e.taskId ?? ""}`.toLowerCase().includes(q))
      .sort((a, b) => b.at.localeCompare(a.at));
  }, [activity, query, type, agentId, outcome]);

  const filtered = Boolean(query.trim()) || type !== "all" || agentId !== "all" || outcome !== "all";
  const clear = () => {
    setQuery("");
    setType("all");
    setAgentId("all");
    setOutcome("all");
  };

  return (
    <div className="mx-auto max-w-340 space-y-4 px-4 py-6 sm:px-6">
      <PageHeader title="Activity" summary={`Everything agents and people did, newest first. Showing ${pluralize(rows.length, "event")}.`} />

      <div className="flex flex-wrap items-center gap-2">
        <SearchInput value={query} onChange={setQuery} placeholder="Search events or task IDs" label="Search activity" className="w-full sm:w-72" />
        <Select aria-label="Filter by event type" value={type} onChange={(e) => setType(e.target.value as typeof type)} className="w-44">
          <option value="all">All event types</option>
          {(Object.keys(TYPE_LABEL) as ActivityType[]).map((t) => (
            <option key={t} value={t}>
              {TYPE_LABEL[t]}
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
        <Select aria-label="Filter by outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as typeof outcome)} className="w-44">
          <option value="all">All outcomes</option>
          {(Object.keys(TONE_LABEL) as EventTone[]).map((t) => (
            <option key={t} value={t}>
              {TONE_LABEL[t]}
            </option>
          ))}
        </Select>
        {filtered && (
          <Button variant="ghost" onClick={clear}>
            Clear filters
          </Button>
        )}
      </div>

      <div className="overflow-hidden rounded-lg border border-line bg-surface">
        <div className="overflow-x-auto">
          <table className="w-full min-w-190">
            <thead>
              <tr className="border-b border-line bg-paper/60 text-caption text-ink-2">
                <th className="w-32 px-4 py-2 text-start font-medium">Time</th>
                <th className="w-28 px-3 py-2 text-start font-medium">Type</th>
                <th className="px-3 py-2 text-start font-medium">Event</th>
                <th className="px-3 py-2 text-start font-medium">Agent</th>
                <th className="w-24 px-3 py-2 text-start font-medium">Task</th>
                <th className="w-36 px-4 py-2 text-start font-medium">Outcome</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((event) => {
                const agent = agents.find((a) => a.id === event.agentId);
                const taskExists = event.taskId ? tasks.some((t) => t.id === event.taskId) : false;
                return (
                  <tr key={event.id} className="h-11">
                    <td className="mono px-4 text-caption whitespace-nowrap text-ink-2">
                      <time dateTime={event.at} title={fullTime(event.at)}>
                        {isToday(event.at) ? clock(event.at) : `${shortDate(event.at)}, ${clock(event.at)}`}
                      </time>
                    </td>
                    <td className="px-3 text-caption text-ink-2">{TYPE_LABEL[event.type]}</td>
                    <td className="px-3 py-2 text-label font-normal">{event.message}</td>
                    <td className="px-3">
                      {agent ? (
                        <span className="flex items-center gap-2">
                          <AgentMark agent={agent} size="sm" />
                          <span className="truncate text-label font-normal">{agent.name}</span>
                        </span>
                      ) : (
                        <span className="text-caption text-ink-2">System</span>
                      )}
                    </td>
                    <td className="px-3">
                      {event.taskId && taskExists ? (
                        <button type="button" onClick={() => openTask(event.taskId ?? null)} className="mono rounded text-caption text-accent underline underline-offset-4">
                          {event.taskId}
                        </button>
                      ) : (
                        <span className="text-caption text-ink-3" aria-label="No task">–</span>
                      )}
                    </td>
                    <td className="px-4">
                      <span className="flex items-center gap-2 text-caption text-ink">
                        <ToneDot tone={event.outcome} />
                        {TONE_LABEL[event.outcome]}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {rows.length === 0 && (
          <EmptyState icon={<SearchX />} title="No events match these filters" body="Widen the filters or clear them to see the full log." action={<Button onClick={clear}>Clear filters</Button>} />
        )}
      </div>
    </div>
  );
}
