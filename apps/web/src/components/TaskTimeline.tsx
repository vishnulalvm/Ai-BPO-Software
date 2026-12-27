import { Check, Minus, X } from "lucide-react";
import { clock, cn, fullTime } from "../lib/format";
import type { TaskEvent, TaskStep } from "../types";
import { ToneDot } from "./Badges";

function StepMarker({ state, index }: { state: TaskStep["state"]; index: number }) {
  if (state === "done")
    return (
      <span className="flex size-5 items-center justify-center rounded-full bg-ok text-white">
        <Check className="size-3" strokeWidth={3} />
      </span>
    );
  if (state === "failed")
    return (
      <span className="flex size-5 items-center justify-center rounded-full bg-bad text-white">
        <X className="size-3" strokeWidth={3} />
      </span>
    );
  if (state === "skipped")
    return (
      <span className="flex size-5 items-center justify-center rounded-full bg-line-2 text-ink-2">
        <Minus className="size-3" strokeWidth={3} />
      </span>
    );
  if (state === "current")
    return (
      <span className="flex size-5 items-center justify-center rounded-full border-2 border-accent bg-surface">
        <span className="size-1.5 rounded-full bg-accent" />
      </span>
    );
  return (
    <span className="tnum flex size-5 items-center justify-center rounded-full border border-line-2 bg-surface text-[10px] font-medium text-ink-2">
      {index + 1}
    </span>
  );
}

const STATE_WORD: Record<TaskStep["state"], string> = {
  done: "Done",
  current: "In progress",
  pending: "Pending",
  failed: "Stopped",
  skipped: "Left out",
};

/** What the agent does this moment, with a dot that beats while it does. */
export function Doing({ text, className }: { text: string; className?: string }) {
  return (
    <p className={cn("mt-1 flex min-w-0 items-center gap-1.5 text-caption text-ink-2", className)}>
      <span aria-hidden="true" className="size-1.5 shrink-0 animate-pulse rounded-full bg-accent motion-reduce:animate-none" />
      <span className="truncate" title={text}>
        {text}
      </span>
    </p>
  );
}

/** Vertical stepper: completed, current and pending steps each look different without relying on colour alone. */
export function TaskProgressStepper({ steps }: { steps: TaskStep[] }) {
  return (
    <ol>
      {steps.map((step, i) => {
        const last = i === steps.length - 1;
        return (
          <li key={step.id} className="relative flex gap-3 pb-4 last:pb-0">
            {!last && (
              <span
                aria-hidden="true"
                className={cn("absolute start-[9.5px] top-5 bottom-0 w-px", step.state === "done" ? "bg-ok/40" : "bg-line-2")}
              />
            )}
            <div className="relative shrink-0">
              <StepMarker state={step.state} index={i} />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex items-baseline justify-between gap-3">
                <p
                  className={cn(
                    "text-label",
                    step.state === "pending" || step.state === "skipped"
                      ? "font-normal text-ink-2"
                      : step.state === "current"
                        ? "text-accent"
                        : step.state === "failed"
                          ? "text-bad"
                          : "text-ink",
                  )}
                >
                  {step.label}
                </p>
                <span className="tnum shrink-0 text-caption text-ink-2">
                  {step.state === "done" && step.at ? (
                    <time dateTime={step.at} title={fullTime(step.at)}>
                      {clock(step.at)}
                    </time>
                  ) : (
                    STATE_WORD[step.state]
                  )}
                </span>
              </div>
              {step.detail && step.state !== "pending" && <p className="mt-0.5 text-caption text-ink-2">{step.detail}</p>}
              {step.doing && step.state === "current" && <Doing text={step.doing} />}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** Timestamped execution log, newest last, the way a log is read. */
export function ExecutionTimeline({ events }: { events: TaskEvent[] }) {
  return (
    <ol className="divide-y divide-line">
      {events.map((event) => (
        <li key={event.id} className="flex items-baseline gap-3 py-2">
          <time dateTime={event.at} title={fullTime(event.at)} className="mono w-17 shrink-0 text-caption text-ink-2">
            {clock(event.at)}
          </time>
          <span className="relative top-[-1px]">
            <ToneDot tone={event.tone} />
          </span>
          <p className="min-w-0 flex-1 text-label font-normal text-ink">{event.message}</p>
        </li>
      ))}
    </ol>
  );
}
