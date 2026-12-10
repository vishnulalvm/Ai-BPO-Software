import { useQuery } from "@tanstack/react-query";
import { CircleAlert, CirclePause, Download } from "lucide-react";
import { useEffect, useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { dayLabel, monthLabel } from "../api/adapt";
import { exportUsage, usageQuery } from "../api/usage";
import { errorMessage } from "../lib/api";
import { cn, count, money, pluralize } from "../lib/format";
import { PROVIDER_LABEL } from "../lib/selectors";
import { useCan, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { ModelProvider, Plan, Usage } from "../types";
import { Button } from "./ui/Button";
import { Field, Progress, Select, Tip } from "./ui/Fields";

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

const compact = new Intl.NumberFormat("en-IN", { notation: "compact", maximumFractionDigits: 1 });

/** The top of the scale: the next round number that halves to a round number. */
function roundTop(most: number): number {
  for (let ten = 1; ; ten *= 10) {
    for (const step of [2, 4, 6, 8, 10]) if (step * ten >= most) return step * ten;
  }
}

interface Day {
  /** "2026-12-09" */
  day: string;
  actions: number;
  cost: number;
}

/** Every day of the month, with the days nothing happened on. */
function daysOf(month: string, byDay: Day[]): Day[] {
  // Day 0 of the next month is the last day of this one.
  const length = new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5, 7)), 0)).getUTCDate();
  const known = new Map(byDay.map((row) => [row.day, row]));
  return Array.from({ length }, (_, index) => {
    const day = `${month}-${String(index + 1).padStart(2, "0")}`;
    return known.get(day) ?? { day, actions: 0, cost: 0 };
  });
}

const said = (day: Day) => pluralize(day.actions, "action");

/**
 * Actions on each day of the month, as columns. One series, so no legend: the heading says what is drawn.
 * Pointing at a day, or moving to it with the arrow keys, shows its numbers; the table under the chart has
 * them all.
 */
function DayChart({ month, byDay }: { month: string; byDay: Day[] }) {
  const days = daysOf(month, byDay);
  const [active, setActive] = useState<number | null>(null);
  const top = roundTop(Math.max(1, ...days.map((day) => day.actions)));
  const ticks = [top, top / 2, 0];
  const tick = (value: number) => (top >= 10_000 ? compact.format(value) : count(value));
  const shown = active === null ? null : days[active];
  const lastBusy = days.reduce((last, day, index) => (day.actions > 0 ? index : last), 0);
  const place = active === null ? "middle" : active < days.length / 4 ? "start" : active >= (days.length * 3) / 4 ? "end" : "middle";

  const move = (event: KeyboardEvent) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    const end = { Home: 0, End: days.length - 1 }[event.key];
    if (step === undefined && end === undefined) return;
    event.preventDefault();
    setActive(end ?? Math.min(days.length - 1, Math.max(0, (active ?? lastBusy) + (step ?? 0))));
  };

  return (
    <div className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2">
      <div aria-hidden="true" className="tnum relative h-40 w-9 text-end text-caption text-ink-2">
        {ticks.map((value, index) => (
          <span key={value} className="absolute end-0 -translate-y-1/2" style={{ top: `${index * 50}%` }}>
            {tick(value)}
          </span>
        ))}
      </div>
      <div
        role="group"
        tabIndex={0}
        aria-label={`Actions per day in ${monthLabel(month)}. Use the left and right arrow keys to read a day.`}
        className="relative h-40 rounded-sm outline-offset-4"
        onKeyDown={move}
        onFocus={() => setActive((now) => now ?? lastBusy)}
        onBlur={() => setActive(null)}
        onPointerLeave={() => setActive(null)}
      >
        {ticks.map((value, index) => (
          <span
            key={value}
            aria-hidden="true"
            className={cn("absolute inset-x-0 h-px", value === 0 ? "bg-line-2" : "bg-line")}
            style={{ top: `${index * 50}%` }}
          />
        ))}
        <div className="absolute inset-0 flex items-end">
          {days.map((day, index) => (
            // The whole slot answers to the pointer, not only the painted column.
            <div key={day.day} className="flex h-full min-w-0 flex-1 items-end px-px" onPointerEnter={() => setActive(index)}>
              {day.actions > 0 && (
                <div
                  className={cn("mx-auto w-full max-w-6 rounded-t", index === active ? "bg-accent-strong" : "bg-accent")}
                  style={{ height: `max(2px, ${(day.actions / top) * 100}%)` }}
                />
              )}
            </div>
          ))}
        </div>
        {shown && active !== null && (
          <div
            aria-live="polite"
            className={cn(
              "pointer-events-none absolute bottom-full z-(--z-tooltip) mb-1 rounded-md bg-ink px-2.5 py-1.5 whitespace-nowrap text-paper shadow-lg",
              place === "middle" && "-translate-x-1/2",
            )}
            // Over its column, and kept inside the chart at both ends of the month.
            style={
              place === "start"
                ? { left: `${(active / days.length) * 100}%` }
                : place === "end"
                  ? { right: `${((days.length - 1 - active) / days.length) * 100}%` }
                  : { left: `${((active + 0.5) / days.length) * 100}%` }
            }
          >
            <p className="tnum text-label">{said(shown)}</p>
            <p className="text-caption text-paper/75">
              {dayLabel(shown.day)}
              {shown.cost > 0 && <span className="tnum"> · {money(shown.cost)}</span>}
            </p>
          </div>
        )}
      </div>
      <div aria-hidden="true" className="tnum col-start-2 mt-1.5 flex text-caption text-ink-2">
        {days.map((day, index) => (
          <span key={day.day} className="flex min-w-0 flex-1 justify-center">
            {/* A label a week: wider than its slot on a phone, so it may reach over its neighbours. */}
            {index % 7 === 0 && <span className="whitespace-nowrap">{index + 1}</span>}
          </span>
        ))}
      </div>
    </div>
  );
}

function Numbers({ caption, head, children }: { caption: string; head: { label: string; number?: boolean }[]; children: ReactNode }) {
  return (
    <div className="quiet-scroll overflow-x-auto rounded-md border border-line">
      <table className="w-full border-collapse text-start">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-line bg-paper text-caption text-ink-2">
            {head.map((column) => (
              <th key={column.label} scope="col" className={cn("px-3 py-2 font-medium", column.number ? "text-end" : "text-start")}>
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line text-label font-normal">{children}</tbody>
      </table>
    </div>
  );
}

const cell = "px-3 py-2";
const figure = "num px-3 py-2 text-end whitespace-nowrap";

function Part({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="mt-6">
      <h3 className="text-label">{title}</h3>
      {note && <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">{note}</p>}
      <div className="mt-2">{children}</div>
    </section>
  );
}

/**
 * What the agents did in a month against the company's plan: the total, each day, and where it went. The
 * running month is read again while it is on screen.
 */
export function UsagePanel() {
  const companyId = useSession((s) => s.companyId) ?? "";
  const loaded = useStore((s) => s.usage);
  const agents = useStore((s) => s.agents);
  const integrations = useStore((s) => s.integrations);
  const canBill = useCan("billing.manage");
  const [month, setMonth] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const tableId = useId();
  const query = useQuery({ ...usageQuery(companyId, month), enabled: Boolean(companyId) });
  // Until the screen's own read is there, the running month as the company was loaded with it.
  const usage = query.data ?? loaded;
  const waiting = query.isPlaceholderData || (month !== null && !query.data);

  // The company was told something about its month (a mark passed, a new plan): read it again now.
  const { refetch } = query;
  useEffect(() => {
    void refetch();
  }, [loaded, refetch]);

  const percent = usedPercent(usage);
  const over = percent !== null && percent >= 100;
  const months = usage.months.includes(usage.month) ? usage.months : [usage.month, ...usage.months];
  const agentName = (id: string | null) =>
    id ? (agents.find((agent) => agent.id === id)?.name ?? "An agent that was deleted") : "No agent";
  const connectionName = (kind: string) => integrations.find((one) => one.kind === kind)?.name ?? kind;

  const save = async () => {
    setExporting(true);
    setExportError("");
    try {
      const file = await exportUsage(usage.month);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = `opsdesk-model-usage-${usage.month}.csv`;
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (error) {
      setExportError(errorMessage(error));
    } finally {
      setExporting(false);
    }
  };

  if (query.isError && !query.data) {
    return (
      <div role="alert" className="rounded-md bg-bad-soft px-3 py-2.5 text-label font-normal text-bad">
        <p>The usage could not be loaded. {errorMessage(query.error)}</p>
        <Button size="sm" className="mt-2" onClick={() => void query.refetch()}>
          Try again
        </Button>
      </div>
    );
  }

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <Field label="Month" className="w-48">
          {(id) => (
            <Select
              id={id}
              value={usage.month}
              onChange={(event) => setMonth(event.target.value === loaded.month ? null : event.target.value)}
            >
              {months.map((one) => (
                <option key={one} value={one}>
                  {one ? monthLabel(one) : ""}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {canBill && (
          <Button icon={<Download aria-hidden="true" className="size-4" />} disabled={exporting} onClick={() => void save()}>
            {exporting ? "Preparing the file" : "Download model usage (CSV)"}
          </Button>
        )}
      </div>
      {exportError && (
        <p role="alert" className="mt-2 text-caption text-bad">
          The file could not be made. {exportError}
        </p>
      )}

      <div className={cn("mt-5 transition-opacity", waiting && "opacity-50")} aria-busy={waiting}>
        <div className="flex flex-wrap items-baseline justify-between gap-3">
          <p className="tnum text-label font-normal">
            <span className="font-semibold">{count(usage.actionsUsed)}</span>
            {usage.actionsLimit === null ? " actions used, no monthly limit" : ` of ${count(usage.actionsLimit)} actions used`}
          </p>
          <p className="flex items-center gap-1.5 text-label font-normal text-ink-2">
            Cost of the AI models <span className="num font-semibold text-ink">{money(usage.cost)}</span>
            <Tip text="What the AI providers charge for these calls at their list prices, in rupees. An estimate, not an invoice." />
          </p>
        </div>
        {percent !== null && (
          <div className="mt-2">
            <Progress
              value={Math.min(100, percent)}
              tone={over ? (usage.plan.atLimit === "stop" ? "bad" : "warn") : percent >= 80 ? "warn" : "accent"}
              label={`Actions used in ${usage.periodLabel}`}
            />
          </div>
        )}
        {usage.current && usage.stopped && (
          <p role="status" className="mt-3 flex items-start gap-2 rounded-md bg-bad-soft px-3 py-2 text-caption text-bad">
            <CirclePause aria-hidden="true" className="mt-px size-4 shrink-0" />
            <span>
              This month's actions are used up, so agents do no more work until {usage.nextPeriod}. To go on sooner, ask Opsdesk to raise
              your plan.
            </span>
          </p>
        )}
        {usage.current && !usage.stopped && percent !== null && percent >= 80 && (
          <p role="status" className="mt-3 flex items-start gap-2 rounded-md bg-warn-soft px-3 py-2 text-caption text-warn">
            <CircleAlert aria-hidden="true" className="mt-px size-4 shrink-0" />
            <span>
              {over
                ? "This month's actions are used up. Agents go on working, above what your plan includes."
                : usage.plan.atLimit === "stop"
                  ? `${percent}% of this month's actions are used. At 100% agents stop until ${usage.nextPeriod}.`
                  : `${percent}% of this month's actions are used.`}
            </span>
          </p>
        )}
        <p className="mt-3 max-w-[65ch] text-caption text-ink-2">
          <span className="font-medium text-ink">{usage.plan.name ? `${usage.plan.name} plan. ` : ""}</span>
          {planWords(usage.plan)} Opsdesk sets the plan with you; it cannot be changed here.
          {usage.ownKeyCost > 0 && ` ${money(usage.ownKeyCost)} of the cost was on your own keys, which you pay the providers directly.`}
        </p>

        <Part title="Actions per day">
          {usage.actionsUsed === 0 ? (
            <p className="text-caption text-ink-2">Agents did nothing in {usage.periodLabel}.</p>
          ) : (
            <>
              {/* A day's numbers appear above the chart, over this gap and the heading. */}
              <div className="pt-4">
                <DayChart month={usage.month} byDay={usage.byDay} />
              </div>
              <details className="mt-3">
                <summary className="cursor-pointer text-caption text-ink-2 hover:text-ink">Show the days as a table</summary>
                <div className="mt-2" id={tableId}>
                  <Numbers
                    caption={`Actions per day in ${usage.periodLabel}`}
                    head={[{ label: "Day" }, { label: "Actions", number: true }, { label: "Cost", number: true }]}
                  >
                    {usage.byDay.map((day) => (
                      <tr key={day.day}>
                        <td className={cell}>{dayLabel(day.day)}</td>
                        <td className={figure}>{count(day.actions)}</td>
                        <td className={figure}>{money(day.cost)}</td>
                      </tr>
                    ))}
                  </Numbers>
                </div>
              </details>
            </>
          )}
        </Part>

        {usage.byAgent.length > 0 && (
          <Part title="By agent" note="An action is one step an agent did with an AI model, or one answer in a chat.">
            <Numbers
              caption={`Usage by agent in ${usage.periodLabel}`}
              head={[
                { label: "Agent" },
                { label: "Actions", number: true },
                { label: "Tokens", number: true },
                { label: "Cost", number: true },
              ]}
            >
              {usage.byAgent.map((row) => (
                <tr key={row.agentId ?? "none"}>
                  <td className={cell}>{agentName(row.agentId)}</td>
                  <td className={figure}>{count(row.actions)}</td>
                  <td className={figure}>{count(row.tokensIn + row.tokensOut)}</td>
                  <td className={figure}>{money(row.cost)}</td>
                </tr>
              ))}
            </Numbers>
          </Part>
        )}

        {usage.byModel.length > 0 && (
          <Part
            title="By AI model"
            note="Every call to a provider. The download has the same numbers per day, to check against the provider's own bill."
          >
            <Numbers
              caption={`Model calls in ${usage.periodLabel}`}
              head={[
                { label: "Model" },
                { label: "Account" },
                { label: "Calls", number: true },
                { label: "Tokens in", number: true },
                { label: "Tokens out", number: true },
                { label: "Cost", number: true },
              ]}
            >
              {usage.byModel.map((row) => (
                <tr key={`${row.model}:${row.ownKey}`}>
                  <td className={cell}>
                    <span className="block">{PROVIDER_LABEL[row.provider as ModelProvider] ?? row.provider}</span>
                    <span className="mono block text-caption text-ink-2">{row.model}</span>
                  </td>
                  <td className={cell}>{row.ownKey ? "Your own key" : "Opsdesk"}</td>
                  <td className={figure}>
                    {count(row.calls)}
                    {row.failed > 0 && <span className="block text-caption text-ink-2">{count(row.failed)} failed</span>}
                  </td>
                  <td className={figure}>{count(row.tokensIn)}</td>
                  <td className={figure}>{count(row.tokensOut)}</td>
                  <td className={figure}>{money(row.cost)}</td>
                </tr>
              ))}
            </Numbers>
          </Part>
        )}

        {usage.byConnection.length > 0 && (
          <Part title="By connection" note="How often agents read from a connected system or wrote to it.">
            <Numbers
              caption={`Use of connections in ${usage.periodLabel}`}
              head={[{ label: "Connection" }, { label: "Times used", number: true }]}
            >
              {usage.byConnection.map((row) => (
                <tr key={row.kind}>
                  <td className={cell}>{connectionName(row.kind)}</td>
                  <td className={figure}>{count(row.calls)}</td>
                </tr>
              ))}
            </Numbers>
          </Part>
        )}
      </div>
    </div>
  );
}
