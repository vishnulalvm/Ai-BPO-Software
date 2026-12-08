import { useQuery } from "@tanstack/react-query";
import { CirclePause } from "lucide-react";
import { engineQuery } from "../api/workspace";
import { useMembership } from "../store/useSession";
import { useStore } from "../store/useStore";

/**
 * Says so when nothing is running the tasks. Without it, a task that waits in the queue looks like a slow
 * agent. Quiet while agents work, and while the answer is not known.
 */
export function EngineNotice() {
  const companyId = useMembership()?.company.id ?? "";
  const loaded = useStore((s) => s.workspaceId) === companyId && Boolean(companyId);
  const { data } = useQuery({ ...engineQuery(companyId), enabled: loaded });
  if (!loaded || !data || data.running) return null;

  return (
    <div
      role="status"
      className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-warn/20 bg-warn-soft px-4 py-2 text-caption text-warn sm:px-6"
    >
      <CirclePause aria-hidden="true" className="size-4 shrink-0" />
      <span className="font-medium">Agents are not working right now.</span>
      <span>Tasks keep their place and go on when the agents are back.</span>
      {import.meta.env.DEV && (
        <span className="text-ink-2">
          Developer note: start them with <span className="mono">just temporal</span> and <span className="mono">just worker</span>.
        </span>
      )}
    </div>
  );
}
