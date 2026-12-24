import type { ReactNode } from "react";
import { Segmented } from "../components/ui/Fields";
import { navigate } from "../lib/route";
import { useStore } from "../store/useStore";

type View = "cards" | "hierarchy";

/** The top of the Agents page, the same over the cards and over the hierarchy. `children`: the buttons at its end. */
export function AgentsHeader({ view, summary, children }: { view: View; summary: string; children?: ReactNode }) {
  const on = useStore((s) => s.settings.hierarchy);
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-title">Agents</h1>
        <p className="mt-1 text-body text-ink-2">{summary}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {/* While it is off there is one way to work, and nothing to switch between. */}
        {(on || view === "hierarchy") && (
          <Segmented<View>
            label="Show agents as"
            value={view}
            onChange={(next) => navigate(next === "hierarchy" ? "/agents?view=hierarchy" : "/agents")}
            options={[
              { value: "cards", label: "Cards" },
              { value: "hierarchy", label: "Hierarchy" },
            ]}
          />
        )}
        {children}
      </div>
    </div>
  );
}
