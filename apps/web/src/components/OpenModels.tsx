import { CircleAlert, CircleCheck, CircleHelp, CircleX } from "lucide-react";
import { useState } from "react";
import { judgeDevice, readDevice, type DeviceReport, type Mark } from "../lib/device";
import { cn } from "../lib/format";
import { useShell } from "../platform/shell";
import { Button } from "./ui/Button";

const MARK = {
  ok: { icon: CircleCheck, tone: "text-ok", words: "Fine" },
  warn: { icon: CircleAlert, tone: "text-warn", words: "Slow" },
  bad: { icon: CircleX, tone: "text-bad", words: "Not enough" },
  unknown: { icon: CircleHelp, tone: "text-ink-3", words: "Not known" },
} satisfies Record<Mark, object>;

const VERDICT_TONE = { good: "text-ok", slow: "text-warn", no: "text-bad", unknown: "text-ink" };

/**
 * Open models that run on a person's own computer: not built yet, and said so. What works today is the
 * check of this computer, which reads only what the browser says about it (`lib/device.ts`).
 */
export function OpenModels() {
  const { desktop } = useShell();
  const [report, setReport] = useState<DeviceReport>();
  const [checking, setChecking] = useState(false);

  const check = async () => {
    setChecking(true);
    setReport(judgeDevice(await readDevice()));
    setChecking(false);
  };

  return (
    <section aria-labelledby="open-models" className="mt-6 rounded-lg border border-dashed border-line-2 bg-paper/60 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id="open-models" className="text-label">
          Open models on your own computer
        </h3>
        <span className="inline-flex h-5.5 items-center rounded bg-accent-soft px-1.5 text-caption font-medium text-accent">
          Coming soon
        </span>
      </div>
      <p className="mt-1.5 max-w-[65ch] text-caption text-ink-2">
        Opsdesk will be able to download an open model to a computer and answer simple questions with it there, at no cost per answer. It
        will work in the Opsdesk desktop app only, on a computer that is strong enough. It is not available yet: your agents use the
        providers above.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <Button size="sm" onClick={() => void check()} disabled={checking}>
          {checking ? "Checking…" : report ? "Check again" : "Check this computer"}
        </Button>
        <p className="text-caption text-ink-3">Reads only what this computer says about itself. Nothing is downloaded or sent.</p>
      </div>
      {report && (
        <div role="status" className="mt-4 rounded-md border border-line bg-surface p-3.5">
          <p className={cn("text-label", VERDICT_TONE[report.fit])}>{report.verdict}</p>
          <ul className="mt-2.5 space-y-2.5">
            {report.lines.map((line) => {
              const { icon: Icon, tone, words } = MARK[line.mark];
              return (
                <li key={line.label} className="flex items-start gap-2.5">
                  <Icon className={cn("mt-0.5 size-4 shrink-0", tone)} aria-hidden="true" />
                  <div className="min-w-0">
                    <p className="text-caption text-ink">
                      <span className="font-medium">{line.label}:</span> {line.value}
                      <span className="sr-only"> ({words})</span>
                    </p>
                    <p className="max-w-[60ch] text-caption text-ink-2">{line.note}</p>
                  </div>
                </li>
              );
            })}
          </ul>
          <p className="mt-3 max-w-[65ch] border-t border-line pt-2.5 text-caption text-ink-3">
            An estimate. A model is a download of about 5 GB, so the computer needs that much free space too.
            {!desktop && " You are in a browser: the model will run in the desktop app on this computer, not in this tab."}
          </p>
        </div>
      )}
    </section>
  );
}
