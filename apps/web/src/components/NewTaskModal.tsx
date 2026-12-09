import { ArrowRightLeft, CalendarClock, ChevronRight, Paperclip, Repeat, X } from "lucide-react";
import { useMemo, useRef, useState, type FormEvent } from "react";
import { ACCEPT, ACCEPTED, MAX_MB } from "../lib/files";
import { useUploads } from "../lib/useUploads";
import { useCan } from "../store/useSession";
import { cn } from "../lib/format";
import { describeRule, describeWhenInline, nextRun, WEEKDAYS } from "../lib/schedule";
import { PRIORITY_LABEL } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Priority, RepeatEvery, RepeatRule } from "../types";
import { AgentMark } from "./Badges";
import { UploadTray } from "./Files";
import { Button } from "./ui/Button";
import { Field, Select, Switch, Textarea, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

type RepeatChoice = "none" | RepeatEvery;

const MAX_FILES = 10;
const WAIT = "Wait until your files are uploaded, then add the task.";

const REPEAT_OPTIONS: { value: RepeatChoice; label: string }[] = [
  { value: "none", label: "Once" },
  { value: "day", label: "Daily" },
  { value: "weekday", label: "Weekdays" },
  { value: "week", label: "Weekly" },
  { value: "month", label: "Monthly" },
];

export function NewTaskModal({
  agentId,
  repeat: initialRepeat = "none",
  onClose,
}: {
  agentId?: string;
  repeat?: RepeatChoice;
  onClose: () => void;
}) {
  const agents = useStore((s) => s.agents).filter((a) => a.enabled);
  const addTask = useStore((s) => s.addTask);
  const addSchedule = useStore((s) => s.addSchedule);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [agent, setAgent] = useState(agentId ?? agents[0]?.id ?? "");
  const [priority, setPriority] = useState<Priority>("medium");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  /** Why the server refused, in its words. The form stays as typed. */
  const [refused, setRefusal] = useState("");
  const [route, setRoute] = useState<string[]>([]);
  const files = useUploads(MAX_FILES);
  const canAttach = useCan("files.add");
  const fileInput = useRef<HTMLInputElement>(null);
  const [fileHint, setFileHint] = useState("");
  // Asked to wait for the files: once they are there, there is nothing left to say.
  const refusal = refused === WAIT && !files.busy ? "" : refused;
  const allAgents = useStore((s) => s.agents);
  const chain = route.filter((id) => id !== agent);
  // What the chosen agent's own workflow would do if no chain is picked here.
  const workflowNext = (allAgents.find((a) => a.id === agent)?.workflow?.nodes ?? [])
    .filter((n) => n.kind === "handoff" && n.config.agent)
    .map((n) => allAgents.find((a) => a.id === n.config.agent)?.name)
    .filter(Boolean);

  const [repeat, setRepeat] = useState<RepeatChoice>(initialRepeat);
  const [time, setTime] = useState("09:00");
  const [weekday, setWeekday] = useState(new Date().getDay() || 1);
  const [monthDay, setMonthDay] = useState(Math.min(new Date().getDate(), 28));
  const [runNow, setRunNow] = useState(true);

  const rule: RepeatRule | null = repeat === "none" ? null : { every: repeat, time, weekday, monthDay };
  const next = useMemo(() => (rule ? nextRun(rule).toISOString() : null), [rule?.every, time, weekday, monthDay]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (saving) return;
    if (!title.trim()) {
      setError("Say what the agent should do, for example “Reconcile petty cash for November”.");
      return;
    }
    if (!rule && files.busy) {
      setRefusal(WAIT);
      return;
    }
    if (!rule && files.failed) {
      // Added now, the task would start without a file the person meant to give it.
      setRefusal("One file was not attached. Dismiss it or attach it again, then add the task.");
      return;
    }
    setSaving(true);
    setRefusal("");
    const input = { title: title.trim(), description: description.trim(), agentId: agent, priority };
    const saved = rule
      ? await addSchedule({ ...input, repeat: rule, runNow })
      : await addTask({ ...input, route: chain, files: files.ready });
    if (saved.ok) {
      // The files are the task's now. For a repeating task they are left behind and taken back.
      if (!rule) files.forget();
      onClose();
      return;
    }
    setSaving(false);
    setRefusal(saved.message);
  };

  return (
    <Modal
      title={rule ? "Add a repeating task" : "Add a task"}
      description={
        rule
          ? "The agent gets a fresh copy of this task on every run."
          : "The task joins the agent's queue. The agent works through its steps and asks for approval where its workflow says so."
      }
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="new-task-form" disabled={saving}>
            {saving ? "Saving…" : rule ? "Schedule task" : files.busy ? "Uploading…" : "Add task"}
          </Button>
        </>
      }
    >
      <form id="new-task-form" onSubmit={(e) => void submit(e)} className="grid gap-5 sm:grid-cols-2">
        {refusal && (
          <p role="alert" className="rounded-md bg-bad-soft px-3 py-2 text-caption text-bad sm:col-span-2">
            {refusal}
          </p>
        )}
        <Field label="What should the agent do?" className="sm:col-span-2">
          {(id) => (
            <>
              <TextInput
                id={id}
                data-autofocus
                value={title}
                aria-invalid={Boolean(error)}
                onChange={(e) => {
                  setTitle(e.target.value);
                  setError("");
                }}
                placeholder={rule ? "Post yesterday's bank entries to Tally" : "Reconcile petty cash for November"}
              />
              {error && <p className="text-caption text-bad">{error}</p>}
            </>
          )}
        </Field>
        <Field label="Details" optional className="sm:col-span-2">
          {(id) => <Textarea id={id} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        {!rule && canAttach && (
          <div className="min-w-0 sm:col-span-2">
            <p className="text-label text-ink">
              Files <span className="font-normal text-ink-2">(optional)</span>
            </p>
            <input
              ref={fileInput}
              type="file"
              multiple
              hidden
              aria-label="Files for the task"
              accept={ACCEPT}
              onChange={(e) => {
                setFileHint(files.add(e.target.files) ?? "");
                setRefusal("");
                e.target.value = "";
              }}
            />
            <div className="mt-1.5 flex flex-wrap items-center gap-2">
              <Button size="sm" icon={<Paperclip className="size-3.5" />} onClick={() => fileInput.current?.click()}>
                Attach files
              </Button>
              <p className="text-caption text-ink-2">{fileHint || `${ACCEPTED}, up to ${MAX_MB} MB each. The agent reads them.`}</p>
            </div>
            <UploadTray uploads={files.uploads} onRemove={files.remove} className="mt-2" />
          </div>
        )}
        <Field label="Agent">
          {(id) => (
            <Select id={id} value={agent} onChange={(e) => setAgent(e.target.value)}>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Priority">
          {(id) => (
            <Select id={id} value={priority} onChange={(e) => setPriority(e.target.value as Priority)}>
              {(Object.keys(PRIORITY_LABEL) as Priority[]).map((p) => (
                <option key={p} value={p}>
                  {PRIORITY_LABEL[p]}
                </option>
              ))}
            </Select>
          )}
        </Field>

        {!rule && (
          <fieldset className="sm:col-span-2">
            <legend className="mb-1.5 flex items-center gap-1.5 text-label">
              <ArrowRightLeft className="size-3.5 text-ink-2" />
              Then hand off to
              <span className="font-normal text-ink-2">(optional)</span>
            </legend>
            <div className="flex flex-wrap items-center gap-1.5">
              {chain.map((id, i) => {
                const a = allAgents.find((x) => x.id === id);
                if (!a) return null;
                return (
                  <span key={id} className="flex animate-pop-in items-center gap-1.5">
                    {i > 0 && <ChevronRight className="size-3.5 text-ink-3" />}
                    <span className="flex h-8 items-center gap-1.5 rounded-lg border border-line bg-surface ps-1 pe-1 text-label font-normal text-ink">
                      <AgentMark agent={a} size="sm" />
                      {a.name}
                      <button
                        type="button"
                        aria-label={`Remove ${a.name}`}
                        onClick={() => setRoute((r) => r.filter((x) => x !== id))}
                        className="flex size-6 items-center justify-center rounded-md text-ink-3 hover:bg-paper-2 hover:text-ink"
                      >
                        <X className="size-3.5" />
                      </button>
                    </span>
                  </span>
                );
              })}
              {agents.some((a) => a.id !== agent && !chain.includes(a.id)) && (
                <Select
                  aria-label="Add an agent to hand off to"
                  value=""
                  onChange={(e) => e.target.value && setRoute((r) => [...r.filter((x) => x !== agent), e.target.value])}
                  className="h-8 w-auto min-w-36 text-label"
                >
                  <option value="">{chain.length ? "+ Then…" : "+ Add agent"}</option>
                  {agents
                    .filter((a) => a.id !== agent && !chain.includes(a.id))
                    .map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                </Select>
              )}
            </div>
            <p className="mt-1.5 text-caption text-ink-2">
              {chain.length
                ? "Each agent passes the task on by itself when its part is done."
                : workflowNext.length
                  ? `Leave empty and the agent's workflow hands it to ${workflowNext.join(", then ")}.`
                  : "Leave empty to keep the task with one agent."}
            </p>
          </fieldset>
        )}

        <fieldset className="sm:col-span-2">
          <legend className="mb-1.5 flex items-center gap-1.5 text-label">
            <Repeat className="size-3.5 text-ink-2" />
            Repeat
          </legend>
          <div role="radiogroup" aria-label="Repeat" className="grid grid-cols-5 gap-0.5 rounded-xl bg-paper-2 p-0.5">
            {REPEAT_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                role="radio"
                aria-checked={repeat === opt.value}
                onClick={() => setRepeat(opt.value)}
                className={cn(
                  "h-8 rounded-lg text-label transition-colors",
                  repeat === opt.value ? "bg-surface text-ink shadow-card" : "font-normal text-ink-2 hover:text-ink",
                )}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {rule && (
            <div className="mt-3 animate-rise-in space-y-3 rounded-xl border border-line bg-paper/60 p-3">
              <div className="grid gap-3 sm:grid-cols-2">
                {repeat === "week" && (
                  <Field label="On">
                    {(id) => (
                      <Select id={id} value={weekday} onChange={(e) => setWeekday(Number(e.target.value))}>
                        {WEEKDAYS.map((d, i) => (
                          <option key={d} value={i}>
                            {d}
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                )}
                {repeat === "month" && (
                  <Field label="Day of the month">
                    {(id) => (
                      <Select id={id} value={monthDay} onChange={(e) => setMonthDay(Number(e.target.value))}>
                        {Array.from({ length: 28 }, (_, i) => i + 1).map((d) => (
                          <option key={d} value={d}>
                            {d}
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                )}
                <Field label="At">
                  {(id) => <TextInput id={id} type="time" required value={time} onChange={(e) => setTime(e.target.value || "09:00")} />}
                </Field>
              </div>
              <p className="flex items-center gap-1.5 text-caption text-ink-2">
                <CalendarClock className="size-3.5 shrink-0" />
                {describeRule(rule)}. Next run: {next && describeWhenInline(next)}.
              </p>
              <div className="flex items-center justify-between gap-3 border-t border-line pt-3">
                <span className="text-label font-normal text-ink-2">Also start the first one now</span>
                <Switch checked={runNow} onChange={setRunNow} label="Also start the first one now" />
              </div>
            </div>
          )}
        </fieldset>
      </form>
    </Modal>
  );
}
