import { Check, CircleAlert, Clock3, Hand, Pause, RotateCcw, type LucideIcon } from "lucide-react";
import { cellOf, checkWords, lasting, stageNow, type Cell, type CellKind } from "../lib/flows";
import { cn, fullTime, relative } from "../lib/format";
import { useNow } from "../lib/useNow";
import { useStore } from "../store/useStore";
import type { Task } from "../types";
import { AgentMark } from "./Badges";
import { Folded } from "./Folded";

const LOOK: Record<CellKind, { icon?: LucideIcon; tone: string }> = {
  waiting: { tone: "text-ink-2" },
  queued: { icon: Clock3, tone: "text-ink-2" },
  working: { tone: "text-accent" },
  you: { icon: Hand, tone: "text-warn" },
  stopped: { icon: CircleAlert, tone: "text-bad" },
  paused: { icon: Pause, tone: "text-ink-2" },
  done: { icon: Check, tone: "text-ok" },
  ended: { icon: CircleAlert, tone: "text-ink-2" },
};

/** How a stage stands, in one line: "Working for 4 min", "Done 2 hours ago", and which round it is. */
export function StageState({ cell, now, decides, className }: { cell: Cell; now: number; decides?: boolean; className?: string }) {
  const { icon: Icon, tone } = LOOK[cell.kind];
  return (
    <p className={cn("flex flex-wrap items-center gap-x-1.5 gap-y-1 text-caption font-medium", tone, className)}>
      {cell.kind === "working" && (
        <span aria-hidden="true" className="size-1.5 shrink-0 animate-pulse rounded-full bg-accent motion-reduce:animate-none" />
      )}
      {Icon && <Icon className="size-3.5 shrink-0" strokeWidth={2.5} aria-hidden="true" />}
      <span>{decides ? "Waits for you" : cell.words}</span>
      {cell.kind === "working" && cell.since && (
        <span className="font-normal text-ink-2" title={fullTime(cell.since)}>
          for {lasting(cell.since, now)}
        </span>
      )}
      {cell.kind === "done" && cell.since && (
        <time dateTime={cell.since} title={fullTime(cell.since)} className="font-normal text-ink-2">
          {relative(cell.since, now)}
        </time>
      )}
      {cell.round && (
        <span className="inline-flex items-center gap-1 rounded bg-surface px-1 font-normal text-ink-2 shadow-[0_0_0_1px_var(--color-line)]">
          <RotateCcw className="size-2.5" aria-hidden="true" />
          Round {cell.round}
        </span>
      )}
    </p>
  );
}

/**
 * The stages of an open task: who does each, how it stands and what it left. What the present one waits for is
 * told by the panel above it, and what the last one left is the task's result: neither is said twice.
 */
export function FlowStages({ task }: { task: Task }) {
  const agents = useStore((s) => s.agents);
  const now = useNow();
  const stages = task.stages ?? [];
  const here = stageNow(task);
  // Why the work came back to the stage it is in, in the words of the person who sent it.
  const sent = task.handoffs?.at(-1);
  const note = sent?.by === "person" && sent.stage === here?.position ? sent.note : undefined;

  return (
    <ol aria-label="Stages" className="relative">
      {stages.map((stage, i) => {
        const cell = cellOf(task, stage, agents);
        const agent = agents.find((one) => one.id === stage.agentId);
        const last = i === stages.length - 1;
        return (
          <li
            key={stage.position}
            aria-current={stage === here ? "step" : undefined}
            className={cn("relative flex gap-3", !last && "pb-5", cell.kind === "waiting" && !stage.wrong && "opacity-75")}
          >
            {!last && (
              <span
                aria-hidden="true"
                className={cn("absolute start-[11.5px] top-7 bottom-1 w-px", stage.state === "done" ? "bg-ok/40" : "bg-line-2")}
              />
            )}
            {agent ? <AgentMark agent={agent} size="sm" /> : <span className="size-6 shrink-0 rounded-[5px] bg-paper-2" />}
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <p className="text-label text-ink">
                  <span className="tnum text-ink-3">{i + 1}.</span> {stage.name}
                </p>
                <StageState cell={cell} now={now} />
              </div>
              <p className="text-caption text-ink-2">{agent?.name ?? "Removed agent"}</p>
              {stage === here && note && <p className="mt-1.5 rounded-md bg-paper px-2.5 py-1.5 text-caption text-ink">“{note}”</p>}
              {cell.kind === "working" && cell.detail && <p className="mt-1.5 text-caption text-ink-2">{cell.detail}</p>}
              {/* What its check found. The stage that corrects it stands above, and is the one at work. */}
              {stage.state === "waiting" && stage.wrong && (
                <p className="mt-1.5 rounded-md bg-warn-soft px-2.5 py-1.5 text-caption text-ink">{stage.wrong}</p>
              )}
              {stage.state !== "done" && <p className="mt-1.5 text-caption text-ink-2">Must leave: {stage.leaves}</p>}
              {stage.state !== "done" && stage.checks && <p className="mt-0.5 text-caption text-ink-2">{checkWords(stage, stages)}</p>}
              {stage.state === "done" && stage.result && !(last && task.output) && (
                <div className="mt-1.5">
                  <Folded text={stage.result} lines={2} className="max-w-[70ch] text-caption text-ink-2" />
                </div>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
