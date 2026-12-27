import { ArrowRightLeft, CalendarClock, ChevronDown, ChevronRight, Paperclip, Repeat, Upload, X } from "lucide-react";
import { useId, useMemo, useRef, useState, type FormEvent } from "react";
import { ACCEPT, ACCEPTED, MAX_MB } from "../lib/files";
import { useUploads } from "../lib/useUploads";
import { useCan } from "../store/useSession";
import { cn, pluralize } from "../lib/format";
import { describeRule, describeWhenInline, nextRun, WEEKDAYS } from "../lib/schedule";
import { PRIORITY_LABEL, TASK_DETAILS_MAX, taskWords } from "../lib/selectors";
import { useFileDrop } from "../lib/useFileDrop";
import { useStore } from "../store/useStore";
import type { Priority, RepeatEvery, RepeatRule } from "../types";
import { AgentMark } from "./Badges";
import { UploadTray } from "./Files";
import { FlowChain } from "./FlowChain";
import { Button } from "./ui/Button";
import { Field, Select, Switch, Textarea, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

type RepeatChoice = "none" | RepeatEvery;

/** Before a flow's id in the list of who does the task, where agents stand under their own ids. */
const FLOW = "flow:";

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
  flowId,
  repeat: initialRepeat = "none",
  onClose,
}: {
  agentId?: string;
  /** The flow that is chosen when the form opens. */
  flowId?: string;
  repeat?: RepeatChoice;
  onClose: () => void;
}) {
  const agents = useStore((s) => s.agents).filter((a) => a.enabled);
  const addTask = useStore((s) => s.addTask);
  const addSchedule = useStore((s) => s.addSchedule);
  /** Everything the person asks for, in one box. The task's name comes from it unless they give one. */
  const [request, setRequest] = useState("");
  const [name, setName] = useState("");
  // A flow cannot repeat yet, so a repeating task is offered agents only.
  const flows = useStore((s) => s.flows);
  const offered = initialRepeat === "none" ? flows : [];
  /** Who does it: an agent, or a flow (`FLOW` and its id). */
  const [who, setWho] = useState(flowId ? FLOW + flowId : (agentId ?? agents[0]?.id ?? ""));
  const flow = offered.find((one) => FLOW + one.id === who);
  // A flow that was removed while the form is open leaves the first agent chosen.
  const agent = flow ? "" : who.startsWith(FLOW) ? (agents[0]?.id ?? "") : who;
  const [priority, setPriority] = useState<Priority>("medium");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  /** Why the server refused, in its words. The form stays as typed. */
  const [refused, setRefusal] = useState("");
  const [route, setRoute] = useState<string[]>([]);
  const files = useUploads(MAX_FILES);
  const canAttach = useCan("files.add");
  const fileInput = useRef<HTMLInputElement>(null);
  const form = useRef<HTMLFormElement>(null);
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
  // The choices most tasks leave alone. Open from the start when the form was asked for a repeating task.
  const [more, setMore] = useState(initialRepeat !== "none");
  const moreId = useId();

  const rule: RepeatRule | null = repeat === "none" || flow ? null : { every: repeat, time, weekday, monthDay };
  const next = useMemo(() => (rule ? nextRun(rule).toISOString() : null), [rule?.every, time, weekday, monthDay]); // eslint-disable-line react-hooks/exhaustive-deps

  const words = taskWords(request, name);
  const chosen = allAgents.find((a) => a.id === agent);

  const pick = (picked: FileList | File[] | null) => {
    setFileHint(files.add(picked) ?? "");
    setRefusal("");
  };
  // A repeating task takes no files, so nothing is offered to drop them on.
  const drop = useFileDrop(pick, canAttach && !rule);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (saving) return;
    if (!request.trim()) {
      setError(
        flow
          ? "Say what should be done, for example “Check this bill and write to the supplier”."
          : "Say what the agent should do, for example “Reconcile petty cash for November”.",
      );
      return;
    }
    if (words.description.length > TASK_DETAILS_MAX) {
      const over = (words.description.length - TASK_DETAILS_MAX).toLocaleString("en-IN");
      setError(`That is ${over} characters too long. Keep the request short and attach the rest as a file.`);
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
    const input = { ...words, priority };
    const saved = rule
      ? await addSchedule({ ...input, agentId: agent, repeat: rule, runNow })
      : await addTask({ ...input, ...(flow ? { flowId: flow.id } : { agentId: agent, route: chain }), files: files.ready });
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
          : flow
            ? "It goes from stage to stage by itself, and waits where a person looks first."
            : "The agent starts when its turn comes, and asks for approval where its workflow or your approval rules say so."
      }
      onClose={onClose}
      // At the side, so the board and the agent's column stay in view while the task is written.
      side
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="new-task-form" disabled={saving}>
            {saving ? "Saving…" : rule ? "Schedule task" : files.busy ? "Uploading…" : "Add task"}
          </Button>
        </>
      }
    >
      <form ref={form} id="new-task-form" onSubmit={(e) => void submit(e)} {...drop.handlers} className="grid gap-6">
        {refusal && (
          <p role="alert" className="rounded-md bg-bad-soft px-3 py-2 text-caption text-bad">
            {refusal}
          </p>
        )}
        <Field label={offered.length ? "Flow or agent" : "Agent"}>
          {(id) => {
            const names = agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ));
            return (
              <>
                <Select id={id} value={flow ? who : agent} onChange={(e) => setWho(e.target.value)}>
                  {offered.length > 0 && (
                    <optgroup label="Flows">
                      {offered.map((one) => (
                        <option key={one.id} value={FLOW + one.id}>
                          {one.name}
                        </option>
                      ))}
                    </optgroup>
                  )}
                  {offered.length > 0 ? <optgroup label="Agents">{names}</optgroup> : names}
                </Select>
                {/* What the chosen agent is for, so the task goes to the right one. Its start is enough. */}
                {chosen?.purpose && <p className="line-clamp-2 text-caption text-ink-2">{chosen.purpose}</p>}
                {flow && <FlowChain flow={flow} className="mt-1" />}
              </>
            );
          }}
        </Field>

        <Field label={flow ? "What should be done?" : "What should the agent do?"}>
          {(id) => (
            <>
              <Textarea
                id={id}
                data-autofocus
                value={request}
                aria-invalid={Boolean(error)}
                aria-describedby={`${id}-help`}
                onChange={(e) => {
                  setRequest(e.target.value);
                  setError("");
                }}
                onKeyDown={(e) => {
                  // Enter starts a new line. With Ctrl or Command it adds the task.
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) form.current?.requestSubmit();
                }}
                onPaste={(e) => {
                  // A screenshot or a copied file is attached. Copied words go into the box as usual.
                  if (!canAttach || rule || !e.clipboardData.files.length) return;
                  e.preventDefault();
                  pick(e.clipboardData.files);
                }}
                placeholder={
                  rule
                    ? "Post yesterday's bank entries to Tally"
                    : "Check this bill against the purchase order and tell me whether to pay it."
                }
                className="min-h-28 [field-sizing:content] max-h-[45vh]"
              />
              {error ? (
                <p id={`${id}-help`} className="text-caption text-bad">
                  {error}
                </p>
              ) : (
                <p id={`${id}-help`} className="text-caption text-ink-2">
                  Write it the way you would ask a colleague. The first line becomes the task's name on the board.
                </p>
              )}
            </>
          )}
        </Field>

        {!rule && canAttach && (
          <div className="min-w-0">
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
                pick(e.target.files);
                e.target.value = "";
              }}
            />
            <div
              className={cn(
                "mt-2 flex flex-col items-center gap-2 rounded-lg border border-dashed px-4 py-4 text-center transition-colors",
                drop.over ? "border-accent bg-accent-soft/50" : "border-line-2 bg-paper/50",
              )}
            >
              <p className="flex items-center gap-2 text-label font-normal text-ink">
                <Upload className={cn("size-4", drop.over ? "text-accent" : "text-ink-2")} aria-hidden="true" />
                {drop.over ? "Drop the files to attach them" : "Drag files here, or"}
                {!drop.over && (
                  <Button size="sm" icon={<Paperclip className="size-3.5" />} onClick={() => fileInput.current?.click()}>
                    Attach files
                  </Button>
                )}
              </p>
              <p className="text-caption text-ink-2">
                {fileHint || `${ACCEPTED}, up to ${MAX_MB} MB each. ${flow ? "Every stage can read them." : "The agent reads them."}`}
              </p>
            </div>
            <UploadTray uploads={files.uploads} onRemove={files.remove} className="mt-2" />
          </div>
        )}

        <div className="border-t border-line pt-4">
          <button
            type="button"
            aria-expanded={more}
            aria-controls={moreId}
            onClick={() => setMore((open) => !open)}
            className="flex w-full items-center gap-2 rounded-md text-start text-label text-ink hover:text-accent"
          >
            <ChevronDown className={cn("size-4 shrink-0 text-ink-2 transition-transform", !more && "-rotate-90")} aria-hidden="true" />
            More options
            {!more && (
              <span className="min-w-0 truncate font-normal text-ink-2">
                {[
                  `${PRIORITY_LABEL[priority]} priority`,
                  rule ? describeRule(rule).replace(/^./, (letter) => letter.toLowerCase()) : "runs once",
                  ...(chain.length && !flow ? [`then ${pluralize(chain.length, "more agent")}`] : []),
                ].join(", ")}
              </span>
            )}
          </button>

          <div id={moreId} hidden={!more} className="mt-4 grid gap-5 sm:grid-cols-2">
            <Field label="Task name" optional hint="Leave empty to use the first line of what you wrote.">
              {(id) => (
                <TextInput id={id} value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder={words.title} />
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

            {!rule && !flow && (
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

            {/* Hidden, not taken away: the choice is still there when an agent is chosen again. */}
            <fieldset className="sm:col-span-2" hidden={Boolean(flow)}>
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
          </div>
        </div>
      </form>
    </Modal>
  );
}
