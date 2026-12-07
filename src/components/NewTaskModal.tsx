import { CalendarClock, Repeat } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { cn } from "../lib/format";
import { describeRule, describeWhenInline, nextRun, WEEKDAYS } from "../lib/schedule";
import { PRIORITY_LABEL } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Priority, RepeatEvery, RepeatRule } from "../types";
import { Button } from "./ui/Button";
import { Field, Select, Switch, Textarea, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

type RepeatChoice = "none" | RepeatEvery;

const REPEAT_OPTIONS: { value: RepeatChoice; label: string }[] = [
  { value: "none", label: "Once" },
  { value: "day", label: "Daily" },
  { value: "weekday", label: "Weekdays" },
  { value: "week", label: "Weekly" },
  { value: "month", label: "Monthly" },
];

export function NewTaskModal({ agentId, repeat: initialRepeat = "none", onClose }: { agentId?: string; repeat?: RepeatChoice; onClose: () => void }) {
  const agents = useStore((s) => s.agents).filter((a) => a.enabled);
  const addTask = useStore((s) => s.addTask);
  const addSchedule = useStore((s) => s.addSchedule);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [agent, setAgent] = useState(agentId ?? agents[0]?.id ?? "");
  const [priority, setPriority] = useState<Priority>("medium");
  const [error, setError] = useState("");

  const [repeat, setRepeat] = useState<RepeatChoice>(initialRepeat);
  const [time, setTime] = useState("09:00");
  const [weekday, setWeekday] = useState(new Date().getDay() || 1);
  const [monthDay, setMonthDay] = useState(Math.min(new Date().getDate(), 28));
  const [runNow, setRunNow] = useState(true);

  const rule: RepeatRule | null = repeat === "none" ? null : { every: repeat, time, weekday, monthDay };
  const next = useMemo(() => (rule ? nextRun(rule).toISOString() : null), [rule?.every, time, weekday, monthDay]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      setError("Say what the agent should do, for example “Reconcile petty cash for November”.");
      return;
    }
    if (rule) addSchedule({ title: title.trim(), description: description.trim(), agentId: agent, priority, repeat: rule, runNow });
    else addTask({ title: title.trim(), description: description.trim(), agentId: agent, priority });
    onClose();
  };

  return (
    <Modal
      title={rule ? "Add a repeating task" : "Add a task"}
      description={rule ? "The agent gets a fresh copy of this task on every run." : "The task joins the agent's queue. In this prototype it stays queued and nothing runs."}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="new-task-form">
            {rule ? "Schedule task" : "Add task"}
          </Button>
        </>
      }
    >
      <form id="new-task-form" onSubmit={submit} className="grid gap-5 sm:grid-cols-2">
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
                className={cn("h-8 rounded-lg text-label transition-colors", repeat === opt.value ? "bg-surface text-ink shadow-card" : "font-normal text-ink-2 hover:text-ink")}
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
                <Field label="At">{(id) => <TextInput id={id} type="time" required value={time} onChange={(e) => setTime(e.target.value || "09:00")} />}</Field>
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
