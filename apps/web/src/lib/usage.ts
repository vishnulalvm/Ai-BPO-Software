import type { Plan, Usage } from "../types";
import { count } from "./format";

/** What a plan includes, as a sentence. */
export function planWords(plan: Plan): string {
  if (plan.actionsIncluded === null) return "No limit on agent actions.";
  const included = `${count(plan.actionsIncluded)} agent actions a month.`;
  return plan.atLimit === "stop"
    ? `${included} When they are used up, agents stop until the next month.`
    : `${included} When they are used up, agents go on working.`;
}

/** How much of the month's actions is used, rounded down like the server's own count. Null: no limit. */
export function usedPercent(usage: Pick<Usage, "actionsUsed" | "actionsLimit">): number | null {
  if (usage.actionsLimit === null) return null;
  return usage.actionsLimit === 0 ? 100 : Math.floor((usage.actionsUsed * 100) / usage.actionsLimit);
}
