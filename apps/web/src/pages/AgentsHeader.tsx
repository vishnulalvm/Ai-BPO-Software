import type { ReactNode } from "react";
import { Segmented } from "../components/ui/Fields";
import { navigate } from "../lib/route";
import { useStore } from "../store/useStore";

type View = "cards" | "flows" | "hierarchy";

const PATHS: Record<View, string> = { cards: "/agents", flows: "/agents?view=flows", hierarchy: "/agents?view=hierarchy" };

/**
 * The top of the Agents page, the same over the cards, the flows and the hierarchy. `children`: the buttons at its
 * end. A company that has no flow sees nothing of flows: agents work together through their hierarchy.
 */
export function AgentsHeader({ view, summary, children }: { view: View; summary: string; children?: ReactNode }) {
  const on = useStore((s) => s.settings.hierarchy);
  const flows = useStore((s) => s.flows.length > 0);
  const views = [
    { value: "cards" as const, label: "Cards" },
    ...(flows || view === "flows" ? [{ value: "flows" as const, label: "Flows" }] : []),
    // While it is off, no agent has a place in it.
    ...(on || view === "hierarchy" ? [{ value: "hierarchy" as const, label: "Hierarchy" }] : []),
  ];
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-title">Agents</h1>
        <p className="mt-1 text-body text-ink-2">{summary}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {views.length > 1 && (
          <Segmented<View> label="Show agents as" value={view} onChange={(next) => navigate(PATHS[next])} options={views} />
        )}
        {children}
      </div>
    </div>
  );
}
