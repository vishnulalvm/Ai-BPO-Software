import { ChevronRight, Eye, Undo2 } from "lucide-react";
import { cn } from "../lib/format";
import { APPROVER_WHO } from "../lib/approvals";
import { checkWords } from "../lib/flows";
import { useStore } from "../store/useStore";
import type { Approver, Flow } from "../types";
import { AgentMark } from "./Badges";

const lookWords = (who: Approver) => `${APPROVER_WHO[who]} looks at what it left before the task goes on`;

/** A flow at a glance: its stages in order, who does each, which one checks, and where a person looks first. */
export function FlowChain({ flow, className }: { flow: Pick<Flow, "name" | "stages">; className?: string }) {
  const agents = useStore((s) => s.agents);
  return (
    <ol aria-label={`The stages of ${flow.name}`} className={cn("flex flex-wrap items-center gap-x-1 gap-y-1.5", className)}>
      {flow.stages.map((stage, i) => {
        const agent = agents.find((one) => one.id === stage.agentId);
        return (
          <li key={stage.name} className="flex max-w-full min-w-0 items-center gap-1">
            {i > 0 && <ChevronRight className="size-3.5 shrink-0 text-ink-3" aria-hidden="true" />}
            <span
              title={agent ? `${stage.name}: ${agent.name}` : stage.name}
              className="flex h-7 min-w-0 items-center gap-1.5 rounded-lg border border-line bg-surface ps-1 pe-2 text-caption text-ink"
            >
              {agent && <AgentMark agent={agent} size="sm" />}
              <span className="truncate">{stage.name}</span>
              {agent && <span className="sr-only">, done by {agent.name}</span>}
            </span>
            {stage.checks && (
              <span className="flex shrink-0 items-center gap-1 ps-0.5 text-caption text-ink-2" title={checkWords(stage, flow.stages)}>
                <Undo2 className="size-3.5" aria-hidden="true" />
                Checks
                <span className="sr-only">, wrong work goes back to {flow.stages[stage.checks.backTo]?.name}</span>
              </span>
            )}
            {stage.looks && (
              <span className="flex shrink-0 items-center gap-1 ps-0.5 text-caption text-warn" title={lookWords(stage.looks)}>
                <Eye className="size-3.5" aria-hidden="true" />A person looks
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}
