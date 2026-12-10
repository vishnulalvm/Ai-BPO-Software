import { CirclePause } from "lucide-react";
import { href } from "../lib/route";
import { useMembership } from "../store/useSession";
import { useStore } from "../store/useStore";

/**
 * Says so on every page when the company's plan has stopped its agents for the month. Without it, a task
 * that failed at its first step looks like a fault.
 */
export function UsageNotice() {
  const companyId = useMembership()?.company.id ?? "";
  const loaded = useStore((s) => s.workspaceId) === companyId && Boolean(companyId);
  const usage = useStore((s) => s.usage);
  if (!loaded || !usage.stopped) return null;

  return (
    <div
      role="status"
      className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-bad/20 bg-bad-soft px-4 py-2 text-caption text-bad sm:px-6"
    >
      <CirclePause aria-hidden="true" className="size-4 shrink-0" />
      <span className="font-medium">This month's agent actions are used up.</span>
      <span>Agents do no more work until {usage.nextPeriod}, or until Opsdesk raises your plan.</span>
      <a href={href("/settings?section=billing")} className="font-medium underline underline-offset-2">
        See usage
      </a>
    </div>
  );
}
