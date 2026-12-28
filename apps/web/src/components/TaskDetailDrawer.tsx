import {
  ArrowRightLeft,
  Ban,
  Bot,
  CircleAlert,
  CircleCheck,
  Copy,
  FileText,
  Hand,
  Maximize2,
  MessageSquare,
  Paperclip,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  SkipForward,
  SquarePen,
  Undo2,
  Upload,
  User,
  Waypoints,
  Wrench,
  X,
} from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ACCEPT, ACCEPTED, MAX_MB } from "../lib/files";
import { useFileDrop } from "../lib/useFileDrop";
import { useUploads, type Uploads } from "../lib/useUploads";
import { useCan, useMembership } from "../store/useSession";
import { APPROVER_WHO, approvalCount, mayDecide } from "../lib/approvals";
import { cn, fullTime, money, pluralize, relative } from "../lib/format";
import { moveWords, onceMoreTo, stageNow } from "../lib/flows";
import { useTask, useTaskLog } from "../api/details";
import { href, navigate } from "../lib/route";
import { CLOSED_STATUSES, hasReported, needsHelp, stepsOf, taskRef, waitWords } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Agent, Approval, Integration, LinkedTask, Task } from "../types";
import { AgentConversation } from "./AgentChatDrawer";
import { ApprovalActions } from "./ApprovalActions";
import { AgentMark, PriorityBadge, StatusBadge } from "./Badges";
import { FactRow } from "./Common";
import { FileCard, FileCards, UploadTray } from "./Files";
import { FlowStages } from "./FlowStages";
import { Folded } from "./Folded";
import { RunAgainModal } from "./RunAgainModal";
import { Doing, ExecutionTimeline, TaskProgressStepper } from "./TaskTimeline";
import { TOOL_COLOR, TOOL_ICON, TOOL_STATUS } from "./Tools";
import { Button, IconButton } from "./ui/Button";
import { Field, Progress, Select, Textarea } from "./ui/Fields";
import { useOverlay } from "./ui/Overlay";

function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h3 className="text-heading">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** How many of the agent's notes are shown before the person asks for the rest. */
const FACTS_SHOWN = 6;

/** What the agent wrote down while it worked: the first few, and a button for the rest. */
function Facts({ fields, className }: { fields: NonNullable<Task["fields"]>; className?: string }) {
  const [all, setAll] = useState(false);
  const shown = all ? fields : fields.slice(0, FACTS_SHOWN);
  return (
    <div className={className}>
      <h4 className="text-label text-ink-2">What the agent noted</h4>
      <dl className="mt-1">
        {shown.map((f) => (
          <FactRow key={f.label} label={f.label} strong={f.emphasis}>
            <span className={f.mono ? "num" : undefined}>{f.value}</span>
          </FactRow>
        ))}
      </dl>
      {fields.length > FACTS_SHOWN && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll((now) => !now)}
          className="mt-2 rounded text-caption font-medium text-accent hover:underline hover:underline-offset-4"
        >
          {all ? "Show fewer" : `Show all ${fields.length}`}
        </button>
      )}
    </div>
  );
}

const MAX_FILES = 20;
/** A task that is over takes no more files. One attached by mistake can still be taken off. */
const CLOSED: Task["status"][] = ["completed", "cancelled"];

/** Files on their way onto a task: each one is attached as soon as the server has checked it. */
function useTaskUploads(task: Task) {
  const attachFiles = useStore((s) => s.attachFiles);
  const mayAdd = useCan("files.add");
  const mayManage = useCan("tasks.manage");
  const canAdd = mayAdd && mayManage && !CLOSED.includes(task.status);
  const files = useUploads(Math.max(0, MAX_FILES - (task.attachments?.length ?? 0)));
  const { uploads, forget, fail } = files;
  const [hint, setHint] = useState("");
  const attaching = useRef(new Set<string>());

  useEffect(() => {
    for (const upload of uploads) {
      if (upload.state !== "ready" || !upload.file || attaching.current.has(upload.key)) continue;
      attaching.current.add(upload.key);
      void attachFiles(task.id, [upload.file]).then((saved) => {
        if (saved.ok) forget([upload.key]);
        else fail(upload.key, `“${upload.name}” was not attached. ${saved.message}`);
      });
    }
  }, [uploads, attachFiles, forget, fail, task.id]);

  return { canAdd, files, hint, add: (picked: FileList | File[] | null) => setHint(files.add(picked) ?? "") };
}

type TaskUploads = { canAdd: boolean; files: Uploads; hint: string; add: (picked: FileList | File[] | null) => void };

/** The task's files: open one, attach more, take one off. */
function TaskFiles({ task, uploading }: { task: Task; uploading: TaskUploads }) {
  const removeTaskFile = useStore((s) => s.removeTaskFile);
  const canManage = useCan("tasks.manage");
  const { canAdd, files, hint, add } = uploading;
  const attached = task.attachments ?? [];
  const fileInput = useRef<HTMLInputElement>(null);
  const [removing, setRemoving] = useState<string | null>(null);

  const remove = async (fileId: string) => {
    setRemoving(fileId);
    await removeTaskFile(task.id, fileId);
    setRemoving(null);
  };

  return (
    <Section title="Files" aside={<span className="text-caption text-ink-2">{pluralize(attached.length, "file")}</span>}>
      {attached.length > 0 ? (
        <ul className="grid gap-2 sm:grid-cols-2">
          {attached.map((file) => (
            <li key={file.id} className="min-w-0 [&>span]:flex [&>span]:max-w-none">
              <FileCard file={file} removing={removing === file.id} onRemove={canManage ? () => void remove(file.id) : undefined} />
            </li>
          ))}
        </ul>
      ) : (
        !files.uploads.length && (
          <p className="text-caption text-ink-2">
            {canAdd ? "No files yet. Attach an invoice, a statement or a sheet and the agent reads it." : "This task has no files."}
          </p>
        )
      )}
      <UploadTray uploads={files.uploads} onRemove={files.remove} className="mt-3" />
      {canAdd && (
        <div className="mt-4 flex flex-col items-center gap-2 rounded-lg border border-dashed border-line-2 bg-paper/50 px-4 py-4 text-center">
          <input
            ref={fileInput}
            type="file"
            multiple
            hidden
            aria-label="Files for the task"
            accept={ACCEPT}
            onChange={(e) => {
              add(e.target.files);
              e.target.value = "";
            }}
          />
          <p className="flex flex-wrap items-center justify-center gap-2 text-label font-normal text-ink">
            <Upload className="size-4 text-ink-2" aria-hidden="true" />
            Drag files onto this panel, or
            <Button size="sm" icon={<Paperclip className="size-3.5" />} onClick={() => fileInput.current?.click()}>
              Attach files
            </Button>
          </p>
          <p role={hint ? "status" : undefined} className="text-caption text-ink-2">
            {hint || `${ACCEPTED}, up to ${MAX_MB} MB each.`}
          </p>
        </div>
      )}
    </Section>
  );
}

/** How an app the agent uses stands, and what to do when it is not connected. */
function AppRow({ app, onLeave }: { app: Integration; onLeave: () => void }) {
  const connect = useStore((s) => s.connectIntegration);
  const office = useStore((s) => s.office);
  const canManage = useCan("integrations.manage");
  const [leaving, setLeaving] = useState(false);
  const Icon = TOOL_ICON[app.kind] ?? Wrench;
  const color = TOOL_COLOR[app.kind] ?? "#5d6b7e";
  const status = TOOL_STATUS[app.status];
  const connected = app.status === "connected";
  const byComputer = app.way === "computer";

  const begin = async () => {
    setLeaving(true);
    const saved = await connect(app.id);
    // The provider's own sign-in page. The person comes back to Settings, which says how it went.
    if (saved.ok) window.location.assign(saved.value);
    else setLeaving(false);
  };
  const settings = () => {
    onLeave();
    navigate("/settings?section=integrations");
  };

  // Why there is no button to connect it here, when there is none.
  const why = connected
    ? app.account
    : app.note
      ? app.note
      : !canManage
        ? "Ask an admin or an owner to connect it."
        : byComputer
          ? office
            ? `Set it up on ${office.name}, the office computer.`
            : "Connects through the office computer. Pair one first."
          : !app.connectable
            ? app.setup
            : null;

  return (
    <li className="flex items-center gap-3 py-2.5">
      <span
        className="flex size-8 shrink-0 items-center justify-center rounded-lg"
        style={{ background: `${color}1a`, color }}
        aria-hidden="true"
      >
        <Icon className="size-4" strokeWidth={2} />
      </span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-label text-ink">
          {app.name}
          <span className={cn("rounded-full px-2 py-0.5 text-caption font-medium", status.className)}>{status.label}</span>
        </p>
        {why && <p className="mt-0.5 text-caption break-words text-ink-2">{why}</p>}
      </div>
      {/* Signing in starts here. What the office computer brings is set up under Settings. Where neither can be done, the line says why. */}
      {!connected && canManage && !byComputer && app.connectable && (
        <Button variant="primary" size="sm" disabled={leaving} onClick={() => void begin()}>
          {leaving ? "Opening sign-in…" : `Connect ${app.name}`}
        </Button>
      )}
      {!connected && canManage && byComputer && (
        <Button size="sm" aria-label={`Set up ${app.name} in Settings`} onClick={settings}>
          Set up
        </Button>
      )}
    </li>
  );
}

/** The apps the task's agent works in: which are connected, and connecting the ones that are not. */
function AgentApps({ agent, onLeave }: { agent: Agent; onLeave: () => void }) {
  const integrations = useStore((s) => s.integrations);
  const apps = agent.tools.flatMap((id) => integrations.find((one) => one.id === id) ?? []);
  const missing = apps.filter((app) => app.status !== "connected").length;

  return (
    <Section
      title="Apps this agent uses"
      aside={apps.length > 0 && <span className="text-caption text-ink-2">{missing ? `${missing} not connected` : "All connected"}</span>}
    >
      {apps.length === 0 ? (
        <p className="text-caption text-ink-2">None. {agent.name} works from the task and its files only.</p>
      ) : (
        <>
          {missing > 0 && (
            <p className="mb-1 max-w-[65ch] text-caption text-ink-2">
              {agent.name} cannot read or write in an app that is not connected. It works from the files on the task and says what it could
              not reach.
            </p>
          )}
          <ul className="divide-y divide-line">
            {apps.map((app) => (
              <AppRow key={app.id} app={app} onLeave={onLeave} />
            ))}
          </ul>
        </>
      )}
    </Section>
  );
}

function ApprovalPanel({ approval, task }: { approval: Approval; task: Task }) {
  const [comment, setComment] = useState("");
  const keyFields = (task.fields ?? []).filter((f) => f.emphasis || /vendor|supplier|number|order/i.test(f.label)).slice(0, 4);

  return (
    <section aria-label="Approval request" className="rounded-lg border border-warn/30 bg-warn-soft/50 p-4">
      <div className="flex items-start gap-3">
        <ShieldCheck className="mt-0.5 size-4.5 shrink-0 text-warn" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-caption font-medium text-warn">The agent is asking to</p>
          <p className="mt-0.5 text-heading">{approval.action}</p>
          {approval.counterparty && <p className="mt-0.5 text-label font-normal text-ink-2">For {approval.counterparty}</p>}
        </div>
        {approval.amount !== undefined && <p className="num shrink-0 text-heading">{money(approval.amount)}</p>}
      </div>

      <div className="mt-3 rounded-md bg-surface px-3 py-2.5">
        <p className="text-caption font-medium text-ink">Why it stopped</p>
        <ul className={cn("mt-1 space-y-1 text-label font-normal text-ink-2", approval.reasons.length > 1 && "list-disc pl-4")}>
          {approval.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
        <p className="mt-2 text-caption text-ink-2">
          {APPROVER_WHO[approval.approver]} decides.
          {approval.needed > 1 && <> Two people must approve: {approvalCount(approval)} so far.</>}
          {approval.escalatedAt && <> Nobody answered in a day, so it was passed up {relative(approval.escalatedAt).toLowerCase()}.</>}
        </p>
        {approval.decisions.length > 0 && (
          <ul className="mt-2 space-y-1 border-t border-line pt-2 text-caption text-ink-2">
            {approval.decisions.map((decision) => (
              <li key={`${decision.name}-${decision.decidedAt}`}>
                <span className="text-ink">{decision.name}</span> {decision.approved ? "approved" : "rejected"}{" "}
                {relative(decision.decidedAt).toLowerCase()}
                {decision.comment && <>: “{decision.comment}”</>}
              </li>
            ))}
          </ul>
        )}
      </div>

      {approval.call && (
        <section aria-label="What it would send" className="mt-3 rounded-md bg-surface px-3 py-2.5">
          <p className="text-caption font-medium text-ink">
            What it would send to {approval.call.server}, with “{approval.call.title}”
          </p>
          {approval.call.values.length === 0 ? (
            <p className="mt-1 text-caption text-ink-2">Nothing but the call itself.</p>
          ) : (
            <dl className="mt-1 divide-y divide-line">
              {approval.call.values.map((one) => (
                <div key={one.name} className="py-1.5">
                  <dt className="text-caption break-words text-ink-2">{one.name}</dt>
                  {/* All of it, as it would go out: a yes is for exactly this. */}
                  <dd className="plain-scroll max-h-60 overflow-y-auto text-label font-normal break-words whitespace-pre-wrap text-ink">
                    {one.value}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </section>
      )}

      {keyFields.length > 0 && (
        <dl className="mt-3 grid gap-x-6 rounded-md bg-surface px-3 sm:grid-cols-2">
          {keyFields.map((f) => (
            <FactRow key={f.label} label={f.label} strong={f.emphasis}>
              <span className={f.mono ? "num" : undefined}>{f.value}</span>
            </FactRow>
          ))}
        </dl>
      )}

      <Field label="Comment" optional className="mt-3">
        {(id) => (
          <Textarea
            id={id}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Add a note for the audit trail"
            className="min-h-16"
          />
        )}
      </Field>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <p className="text-caption text-ink-2">Nothing is posted, paid or sent yet.</p>
        <ApprovalActions approval={approval} size="md" comment={comment} />
      </div>
    </section>
  );
}

/**
 * A stage of a flow is done and a person looks before the task goes on. What the stage left is here, beside the
 * three answers: go on, have it done again, or end the task. Sending back needs words, because the agent works
 * from them.
 */
function StagePanel({ approval, task }: { approval: Approval; task: Task }) {
  const [comment, setComment] = useState("");
  const [sendingBack, setSendingBack] = useState(false);
  const [error, setError] = useState("");
  const here = stageNow(task);
  const [to, setTo] = useState(here?.position ?? 0);
  const box = useRef<HTMLTextAreaElement>(null);
  const decide = useStore((s) => s.decideApproval);
  const stages = task.stages ?? [];
  const next = stages[(here?.position ?? 0) + 1];
  const chosen = stages.find((stage) => stage.position === to);

  const sendBack = () => {
    if (!comment.trim()) {
      setError("Say what must change. The agent works from your words.");
      box.current?.focus();
      return;
    }
    void decide(approval.id, "sent_back", comment, { stage: to });
  };

  return (
    <section aria-label="Approval request" className="rounded-lg border border-warn/30 bg-warn-soft/50 p-4">
      <div className="flex items-start gap-3">
        <Hand className="mt-0.5 size-4.5 shrink-0 text-warn" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-caption font-medium text-warn">A person looks before it goes on</p>
          <p className="mt-0.5 text-heading">{here ? `Is “${here.name}” done right?` : approval.action}</p>
          <p className="mt-0.5 text-caption text-ink-2">{APPROVER_WHO[approval.approver]} decides.</p>
        </div>
      </div>

      <div className="mt-3 rounded-md bg-surface px-3 py-3">
        <p className="mb-2 text-caption font-medium text-ink">What this stage left</p>
        <ResultBody task={task} plain />
      </div>

      <Field label={sendingBack ? "What must change?" : "Comment"} optional={!sendingBack} className="mt-3">
        {(id) => (
          <>
            <Textarea
              id={id}
              ref={box}
              value={comment}
              maxLength={NOTE_MAX}
              aria-invalid={Boolean(error)}
              onChange={(e) => {
                setComment(e.target.value);
                setError("");
              }}
              placeholder={sendingBack ? "The total leaves out the freight charge. Add it." : "Add a note for the audit trail"}
              className="min-h-16"
            />
            {error && (
              <p role="alert" className="text-caption text-bad">
                {error}
              </p>
            )}
          </>
        )}
      </Field>

      {sendingBack ? (
        <>
          {(here?.position ?? 0) > 0 && (
            <Field label="Which stage does it again?" className="mt-3" hint="That stage and the ones after it are done again.">
              {(id) => (
                <Select id={id} value={to} onChange={(e) => setTo(Number(e.target.value))}>
                  {stages.slice(0, (here?.position ?? 0) + 1).map((stage) => (
                    <option key={stage.position} value={stage.position}>
                      {stage.position + 1}. {stage.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
          <div className="mt-3 flex flex-wrap justify-end gap-2">
            <Button
              onClick={() => {
                setSendingBack(false);
                setError("");
              }}
            >
              Cancel
            </Button>
            <Button variant="primary" icon={<Undo2 className="size-4" />} onClick={sendBack}>
              Send back to “{chosen?.name}”
            </Button>
          </div>
        </>
      ) : (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <p className="max-w-[42ch] text-caption text-ink-2">
            {next ? `Approve, and “${next.name}” begins.` : "Approve, and the task is finished."} Reject ends the task here.
          </p>
          <ApprovalActions
            approval={approval}
            size="md"
            comment={comment}
            onSendBack={() => {
              setSendingBack(true);
              box.current?.focus();
            }}
          />
        </div>
      )}
    </section>
  );
}

function DecisionNote({ approval }: { approval: Approval }) {
  const approved = approval.status === "approved";
  // Whoever said yes, or whoever said no. Nobody when the request ran out of time.
  const by = approval.decisions
    .filter((decision) => decision.approved === approved)
    .map((decision) => decision.name)
    .join(" and ");
  return (
    <div
      className={cn(
        "flex items-start gap-2.5 rounded-lg border px-4 py-3",
        approved ? "border-ok/25 bg-ok-soft/60" : "border-bad/25 bg-bad-soft/60",
      )}
    >
      {approved ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" /> : <CircleAlert className="mt-0.5 size-4 shrink-0 text-bad" />}
      <p className="text-label font-normal text-ink">
        <span className="font-medium">{approved ? "Approved" : approval.status === "sent_back" ? "Sent back" : "Rejected"}</span>
        {by && <> by {by}</>}
        {approval.decidedAt && <> {relative(approval.decidedAt).toLowerCase()}</>}: {approval.action}
        {approval.comment && <span className="block text-ink-2">“{approval.comment}”</span>}
      </p>
    </div>
  );
}

/** Who had the task, who passed it on and why, then who is still to come. */
function HandoffHistory({ task }: { task: Task }) {
  const agents = useStore((s) => s.agents);
  const name = (id: string) => agents.find((a) => a.id === id)?.name ?? "Removed agent";
  const handoffs = task.handoffs ?? [];
  const next = task.route ?? [];
  if (handoffs.length === 0 && next.length === 0) return null;
  const current = agents.find((a) => a.id === task.agentId);

  return (
    <Section title="Handoffs" aside={<span className="text-caption text-ink-2">{handoffs.length} so far</span>}>
      <ol className="relative space-y-3 before:absolute before:start-3 before:top-3 before:bottom-3 before:w-px before:bg-line">
        {handoffs.map((h, i) => {
          const By = h.by === "flow" ? Waypoints : h.by === "agent" ? Bot : User;
          const fromAgent = agents.find((a) => a.id === h.from);
          return (
            <li key={h.id} className="relative flex gap-3">
              {fromAgent ? <AgentMark agent={fromAgent} size="sm" /> : <span className="size-6 rounded-[5px] bg-paper-2" />}
              <div className="min-w-0 flex-1 pt-0.5">
                <p className="text-label font-normal text-ink">
                  <span className="font-medium">{name(h.from)}</span> → <span className="font-medium">{name(h.to)}</span>
                </p>
                <p className="flex items-center gap-1 text-caption text-ink-2">
                  <By className="size-3 shrink-0" />
                  {moveWords(task, i)}
                  <span aria-hidden="true" className="px-1 text-line-2">
                    ·
                  </span>
                  <time dateTime={h.at} title={fullTime(h.at)}>
                    {relative(h.at)}
                  </time>
                </p>
                {h.note && <p className="mt-1 rounded-md bg-paper px-2.5 py-1.5 text-caption text-ink">“{h.note}”</p>}
              </div>
            </li>
          );
        })}
        {current && (
          <li className="relative flex gap-3">
            <AgentMark agent={current} size="sm" />
            <p className="pt-0.5 text-label text-ink">
              {current.name} <span className="font-normal text-ink-2">{task.status === "completed" ? "finished it" : "has it now"}</span>
            </p>
          </li>
        )}
        {next.map((id, i) => {
          const agent = agents.find((a) => a.id === id);
          return (
            <li key={`${id}-${i}`} className="relative flex gap-3 opacity-60">
              {agent ? <AgentMark agent={agent} size="sm" /> : <span className="size-6 rounded-[5px] bg-paper-2" />}
              <p className="pt-0.5 text-label font-normal text-ink-2">
                {name(id)} <span className="text-ink-3">{i === 0 ? "is next" : "after that"}</span>
              </p>
            </li>
          );
        })}
      </ol>
    </Section>
  );
}

/** The longest note the server takes with a retry or a skip. */
const NOTE_MAX = 500;

/**
 * A task that stopped: why, and what a person can do. When something is missing they add it (a file, an app, or
 * an answer in the box) and have the step done again, or the task goes on without that step. A decision the agent
 * could not make is answered here.
 */
function StoppedPanel({ task, note, onNote }: { task: Task; note: string; onNote: (note: string) => void }) {
  const run = useStore((s) => s.runTaskAction);
  const canManage = useCan("tasks.manage");
  const role = useMembership()?.role;
  const step = task.steps.find((s) => s.state === "failed");
  const help = needsHelp(task);
  const wornOut = task.stopped === "rounds";
  // Work that agents could not get right is let pass by someone who may approve things.
  const mayPass = !wornOut || mayDecide(role, "manager");
  // In a flow: a check sent the work back three times. It is not the check that is done again, but the work.
  const back = onceMoreTo(task);
  const choices = step?.choices ?? [];
  const Icon = help ? Hand : CircleAlert;

  return (
    <section
      aria-label="Why this task stopped"
      className={cn("rounded-lg border p-4", help ? "border-warn/30 bg-warn-soft/50" : "border-bad/25 bg-bad-soft/60")}
    >
      <div className="flex items-start gap-3">
        <Icon className={cn("mt-0.5 size-4.5 shrink-0", help ? "text-warn" : "text-bad")} aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className={cn("text-caption font-medium", help ? "text-warn" : "text-bad")}>
            {wornOut ? "The agents could not get this right" : help ? "This task needs you" : "This task stopped"}
            {step && ` at “${step.label}”`}
          </p>
          <p className="mt-0.5 text-body break-words text-ink">{task.failure}</p>
        </div>
      </div>

      {canManage && (
        <>
          <Field label="Note for the agent" optional className="mt-3">
            {(id) => (
              <Textarea
                id={id}
                value={note}
                maxLength={NOTE_MAX}
                onChange={(e) => onNote(e.target.value)}
                placeholder={help ? "What is missing, such as an address or a number" : "What the agent should know this time"}
                className="min-h-16"
              />
            )}
          </Field>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button variant="primary" icon={<RotateCcw className="size-4" />} onClick={() => void run(task.id, "retry", { note })}>
              {back ? "One more round" : "Retry"}
            </Button>
            {mayPass &&
              (choices.length > 0
                ? choices.map((answer) => (
                    <Button key={answer} onClick={() => void run(task.id, "skip", { answer, note })}>
                      Go on with “{answer}”
                    </Button>
                  ))
                : step && (
                    <Button icon={<SkipForward className="size-4" />} onClick={() => void run(task.id, "skip", { note })}>
                      {back ? "Go on anyway" : "Go on without it"}
                    </Button>
                  ))}
          </div>
          <p className="mt-2 text-caption text-ink-2">
            {back && `One more round sends it back to “${back.name}”. `}
            {back && mayPass
              ? "Go on anyway lets the work pass as it is. What the check found is kept with it."
              : !mayPass
                ? "A manager, an admin or the owner can let the task go on as it is."
                : choices.length > 0
                  ? "Retry asks the agent again. Or answer it yourself."
                  : "Add what is missing (a file, an app or a note), then retry. The steps before this one are not done again."}
          </p>
        </>
      )}
    </section>
  );
}

/** The steps the task went on without. They stand before the result, which lacks what they would have given. */
function LeftOut({ task }: { task: Task }) {
  const steps = task.steps.filter((step) => step.state === "skipped");
  if (steps.length === 0) return null;
  return (
    <div className="mb-3 flex items-start gap-2.5 rounded-lg border border-warn/30 bg-warn-soft/50 px-4 py-3">
      <SkipForward className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="text-label text-ink">{steps.length === 1 ? "One step was left out" : `${steps.length} steps were left out`}</p>
        <ul className="mt-1 space-y-1 text-label font-normal text-ink-2">
          {steps.map((step) => (
            <li key={step.id} className="break-words">
              <span className="text-ink">{step.label}</span>
              {step.detail && <>: {step.detail}</>}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/** What came out of the work so far: what was left out, the files, the answer and the agent's notes. */
function ResultBody({ task, plain }: { task: Task; plain?: boolean }) {
  // What agents created on the task is part of its result. The rest is what they were given.
  const created = (task.attachments ?? []).filter((file) => file.made);
  return (
    <>
      <LeftOut task={task} />
      {created.length > 0 && (
        <div className="mb-3">
          <FileCards files={created} />
        </div>
      )}
      {task.output ? (
        <div className={plain ? undefined : "rounded-lg bg-paper px-4 py-3"}>
          {/* A result can be a drafted message: its lines are kept. */}
          <Folded text={task.output} lines={12} className="max-w-[70ch] text-body text-ink" />
        </div>
      ) : (
        !task.fields?.length && (
          <p className="text-caption text-ink-2">
            {CLOSED_STATUSES.includes(task.status)
              ? "This task ended without a written result. The Steps tab says what was done."
              : plain
                ? "The agent wrote no answer. The Steps tab says what was done."
                : "The agent's answer appears here when it has finished."}
          </p>
        )
      )}
      {task.validation && (
        <p className={cn("mt-3 flex items-start gap-2 text-caption", task.validation.ok ? "text-ok" : "text-bad")}>
          {task.validation.ok ? <CircleCheck className="mt-px size-3.5 shrink-0" /> : <CircleAlert className="mt-px size-3.5 shrink-0" />}
          <span className="text-ink">{task.validation.text}</span>
        </p>
      )}
      {task.fields && task.fields.length > 0 && <Facts fields={task.fields} className={task.output ? "mt-5" : undefined} />}
    </>
  );
}

const sentBackWords = (times: number) => (times === 0 ? "" : times === 1 ? "sent back once" : `sent back ${times} times`);

/**
 * In a hierarchy: the task this one is a part of, the parts whose results it needs, and the parts its agent gave
 * away. Each opens.
 */
function TaskTeam({ task }: { task: Task }) {
  const agents = useStore((s) => s.agents);
  const openTask = useStore((s) => s.openTask);
  const parts = task.parts ?? [];
  const buildsOn = task.buildsOn ?? [];
  if (!task.parent && parts.length === 0) return null;
  /** "after DES-1001": what a part waits for, or waited for. */
  const order = (part: LinkedTask) => {
    const refs = parts.filter((one) => part.after?.includes(one.id)).map((one) => one.ref);
    return refs.length ? `after ${refs.join(", ")}` : "";
  };

  const line = (linked: LinkedTask, about: string) => {
    const agent = agents.find((a) => a.id === linked.agentId);
    return (
      <button
        type="button"
        onClick={() => openTask(linked.id)}
        className="flex w-full items-center gap-3 px-3 py-2.5 text-start transition-colors hover:bg-paper"
      >
        {agent ? <AgentMark agent={agent} size="sm" /> : <span className="size-6 rounded-[5px] bg-paper-2" />}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-label">{linked.title}</span>
          <span className="block truncate text-caption text-ink-2">{[agent?.name, linked.ref, about].filter(Boolean).join(" · ")}</span>
        </span>
        <StatusBadge status={linked.status} />
      </button>
    );
  };

  return (
    <>
      {task.parent && (
        <Section title="Part of">
          <div className="overflow-hidden rounded-lg border border-line">{line(task.parent, "gets the report")}</div>
        </Section>
      )}
      {buildsOn.length > 0 && (
        <Section title="Builds on">
          <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line">
            {buildsOn.map((on) => (
              <li key={on.id}>{line(on, hasReported(on) ? "its result is used here" : "its result is needed first")}</li>
            ))}
          </ul>
        </Section>
      )}
      {parts.length > 0 && (
        <Section
          title="Parts given to the team"
          aside={
            <span className="text-caption text-ink-2">
              {parts.filter(hasReported).length} of {parts.length} reported
            </span>
          }
        >
          <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line">
            {parts.map((part) => (
              <li key={part.id}>
                {line(part, [order(part), sentBackWords(part.sentBack) || part.difficulty].filter(Boolean).join(" · "))}
              </li>
            ))}
          </ul>
        </Section>
      )}
    </>
  );
}

export function TaskDetailDrawer() {
  const taskId = useStore((s) => s.drawerTaskId);
  if (!taskId) return null;
  // Keyed so focus handling and the comment box reset when another task opens.
  return <OpenedTask key={taskId} taskId={taskId} />;
}

/**
 * Most tasks that are opened are on the board. One that a notification or a link from an email points at may
 * have finished long ago: it is fetched first, and when it cannot be shown the person is told why.
 */
function OpenedTask({ taskId }: { taskId: string }) {
  const { task, gone, error } = useTask(taskId);
  const close = useStore((s) => s.openTask);
  const toast = useStore((s) => s.toast);
  const problem = gone ? "We couldn't find that task. It may belong to another company." : error;

  useEffect(() => {
    if (!problem) return;
    toast(problem, "failure");
    close(null);
  }, [problem, toast, close]);

  return task ? <DrawerBody task={task} /> : null;
}

type TabId = "overview" | "steps" | "files" | "activity" | "chat";

/** The task's own chat with its agent: the same chat as on the Chat page, where it is listed too. */
function TaskChat({ agent, task, onLeave }: { agent: Agent; task: Task; onLeave: () => void }) {
  const slot = `${agent.id}:${task.id}`;
  const setAgentChat = useStore((s) => s.setAgentChat);
  const chatId = useStore((s) => s.agentChatIds[slot]);
  const chat = useStore((s) => s.chats.find((c) => c.id === chatId));
  return (
    <>
      {chat && (
        <div className="flex min-h-10 shrink-0 items-center gap-1 border-b border-line ps-5 pe-3 sm:ps-6">
          <p className="min-w-0 flex-1 truncate text-caption text-ink-2">This chat is also on the Chat page.</p>
          <IconButton label="Start a new chat" size="sm" onClick={() => setAgentChat(slot, null)}>
            <SquarePen className="size-4" />
          </IconButton>
          <IconButton
            label="Open this chat on the Chat page"
            size="sm"
            onClick={() => {
              onLeave();
              navigate(`/chat/${chat.id}`);
            }}
          >
            <Maximize2 className="size-4" />
          </IconButton>
        </div>
      )}
      <AgentConversation agent={agent} task={task} slot={slot} />
    </>
  );
}

function DrawerBody({ task }: { task: Task }) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useStore((s) => s.openTask);
  const run = useStore((s) => s.runTaskAction);
  const startHandoff = useStore((s) => s.startHandoff);
  const canChat = useCan("chat.use");
  const canManage = useCan("tasks.manage");
  const toast = useStore((s) => s.toast);
  const agent = useStore((s) => s.agents.find((a) => a.id === task.agentId));
  // A decision counts for the time the task was done then. Run again or handed on, the task asks again, and an
  // old "Approved" here would say that someone agreed to what the agent does now. The log keeps it.
  const roundBegan = Date.parse(task.handoffs?.at(-1)?.at ?? "") || 0;
  const approval = useStore(
    (s) =>
      s.approvals
        .filter((a) => a.taskId === task.id && (a.status === "pending" || Date.parse(a.requestedAt) >= roundBegan))
        .sort((a, b) => b.requestedAt.localeCompare(a.requestedAt))[0],
  );
  const log = useTaskLog(task);
  const taskLabel = taskRef(task);
  const tabsId = useId();
  const [tab, setTab] = useState<TabId>("overview");
  // The chat is made when its tab is first opened, and then stays, with what was typed in it.
  const [chatOpened, setChatOpened] = useState(false);
  // Counted up by "Chat about it": the chat opens with the cursor in its box.
  const [asking, setAsking] = useState(0);
  const chatPanel = useRef<HTMLDivElement>(null);
  const [again, setAgain] = useState(false);
  // What the person writes for the agent when the task stopped. Retry sends it from every tab.
  const [note, setNote] = useState("");
  const uploading = useTaskUploads(task);
  const drop = useFileDrop(
    (files) => {
      uploading.add(files);
      setTab("files");
    },
    uploading.canAdd && tab !== "chat",
  );
  useOverlay(ref, () => close(null));

  const current = task.steps.find((s) => s.state === "current" || s.state === "failed");
  // A part of a task whose turn has not come: which agents it waits for.
  const waits = useStore((s) => waitWords(task, s.tasks, s.agents));
  const pending = approval?.status === "pending";
  /** A stage of its flow is done and a person looks: what it left is shown where they decide. */
  const looking = approval?.status === "pending" && approval.canSendBack;
  const here = stageNow(task);
  const over = CLOSED_STATUSES.includes(task.status);
  const stopped = task.status === "failed" && Boolean(task.failure);
  const steps = stepsOf(task);
  const attached = task.attachments?.length ?? 0;
  // What agents created on the task is part of its result. The rest is what they were given.
  const created = (task.attachments ?? []).filter((file) => file.made);
  const can = {
    pause: task.status === "running",
    resume: task.status === "paused",
    retry: task.status === "failed",
    handoff: task.status !== "waiting_approval" && task.status !== "cancelled",
    cancel: ["queued", "running", "paused", "failed"].includes(task.status),
  };
  const anyAction = Object.values(can).some(Boolean);
  // A result a person has read to its end can be asked for again. A failed task is retried, below.
  const canRunAgain = canManage && (task.status === "completed" || task.status === "rejected");
  const hasResult = Boolean(task.output) || Boolean(task.fields?.length);

  const tabs: { id: TabId; label: string; count?: number; mark?: boolean }[] = [
    // Marked when something there waits for the person and they are reading another tab.
    { id: "overview", label: "Overview", mark: pending || stopped },
    { id: "steps", label: "Steps" },
    { id: "files", label: "Files", count: attached },
    { id: "activity", label: "Activity" },
    ...(canChat && agent ? [{ id: "chat" as const, label: "Chat" }] : []),
  ];
  const show = (id: TabId) => {
    setTab(id);
    if (id === "chat") setChatOpened(true);
  };
  useEffect(() => {
    if (asking) chatPanel.current?.querySelector("textarea")?.focus();
  }, [asking]);
  const askAbout = () => {
    show("chat");
    setAsking((n) => n + 1);
  };
  const copyResult = () => {
    // The answer, then what the agent noted, as lines a person can paste anywhere.
    const noted = (task.fields ?? []).map((field) => `${field.label}: ${field.value}`);
    void navigator.clipboard?.writeText([task.output, noted.join("\n")].filter(Boolean).join("\n\n"));
    toast("Result copied", "info");
  };
  /** Left and right move between the tabs, as in every tab bar. */
  const onTabKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = tabs[(tabs.findIndex((one) => one.id === tab) + step + tabs.length) % tabs.length]!;
    show(next.id);
    document.getElementById(`${tabsId}-${next.id}`)?.focus();
  };
  const panel = (id: TabId) => ({
    role: "tabpanel" as const,
    id: `${tabsId}-${id}-panel`,
    "aria-labelledby": `${tabsId}-${id}`,
    hidden: tab !== id,
  });
  const SCROLL = "quiet-scroll min-h-0 flex-1 space-y-8 overflow-y-auto px-5 py-6 sm:px-6";

  return (
    <div className="fixed inset-0 z-(--z-overlay)">
      {/* Subtle overlay: the board stays readable behind the drawer. */}
      <div className="absolute inset-0 animate-fade-in bg-ink/12" onClick={() => close(null)} aria-hidden="true" />
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-label={`Task ${taskLabel}: ${task.title}`}
        tabIndex={-1}
        {...drop.handlers}
        className="absolute inset-y-0 end-0 flex w-full max-w-180 animate-drawer-in flex-col bg-surface shadow-drawer outline-none"
      >
        <header className="border-b border-line px-5 pt-3 sm:px-6">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                void navigator.clipboard?.writeText(taskLabel);
                toast(`Task ID ${taskLabel} copied`, "info");
              }}
              className="mono -ms-2 flex h-7 items-center gap-1.5 rounded-md px-2 text-caption text-ink-2 hover:bg-paper-2 hover:text-ink"
              title="Copy task ID"
            >
              {taskLabel}
              <Copy className="size-3" />
            </button>
            <span className="min-w-0 truncate text-caption text-ink-2">{task.category}</span>
            <IconButton label="Close task details" size="sm" className="ms-auto" onClick={() => close(null)}>
              <X className="size-4" />
            </IconButton>
          </div>
          <h2 className="mt-1 text-title">{task.title}</h2>

          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <StatusBadge status={task.status} needsYou={needsHelp(task)} />
            {agent ? (
              <a
                href={href(`/agents/${agent.id}`)}
                onClick={() => close(null)}
                className="flex min-w-0 items-center gap-2 rounded hover:underline hover:underline-offset-4"
              >
                <AgentMark agent={agent} size="sm" />
                <span className="truncate text-label">{agent.name}</span>
              </a>
            ) : (
              <span className="text-label text-ink-2">Removed agent</span>
            )}
            <PriorityBadge priority={task.priority} />
            <span className="text-caption text-ink-2" title={`Created ${fullTime(task.createdAt)}`}>
              Updated{" "}
              <time dateTime={task.updatedAt} title={fullTime(task.updatedAt)}>
                {relative(task.updatedAt).toLowerCase()}
              </time>
            </span>
          </div>

          <div
            role="tablist"
            aria-label="Parts of the task"
            onKeyDown={onTabKey}
            className="quiet-scroll -mx-2 mt-4 -mb-px flex gap-1 overflow-x-auto"
          >
            {tabs.map((one) => {
              const active = one.id === tab;
              const marked = Boolean(one.mark) && !active;
              return (
                <button
                  key={one.id}
                  type="button"
                  role="tab"
                  id={`${tabsId}-${one.id}`}
                  aria-selected={active}
                  aria-controls={`${tabsId}-${one.id}-panel`}
                  // Said as "Files 5" and "Overview, waits for a decision", not as the letters run together.
                  aria-label={[
                    `${one.label}${one.count ? ` ${one.count}` : ""}`,
                    ...(marked ? [needsHelp(task) ? "needs you" : stopped ? "stopped" : "waits for a decision"] : []),
                  ].join(", ")}
                  tabIndex={active ? 0 : -1}
                  onClick={() => show(one.id)}
                  className={cn(
                    "flex h-10 shrink-0 items-center gap-1.5 border-b-2 px-2 text-label transition-colors",
                    active ? "border-accent text-ink" : "border-transparent font-normal text-ink-2 hover:text-ink",
                  )}
                >
                  {one.label}
                  {one.count !== undefined && one.count > 0 && (
                    <span className="tnum text-caption font-normal text-ink-2">{one.count}</span>
                  )}
                  {marked && (
                    <span aria-hidden="true" className={cn("size-1.5 rounded-full", stopped && !needsHelp(task) ? "bg-bad" : "bg-warn")} />
                  )}
                </button>
              );
            })}
          </div>
        </header>

        <div {...panel("overview")} className={SCROLL}>
          {looking && <StagePanel key={approval.id} approval={approval} task={task} />}
          {pending && approval && !looking && <ApprovalPanel approval={approval} task={task} />}
          {approval && !pending && <DecisionNote approval={approval} />}

          {stopped && <StoppedPanel task={task} note={note} onNote={setNote} />}

          {task.stages && (
            <Section
              title={task.flow?.name ?? "Stages"}
              aside={
                <span className="text-caption text-ink-2">
                  {here ? `Stage ${here.position + 1} of ${task.stages.length}` : pluralize(task.stages.length, "stage")}
                </span>
              }
            >
              <FlowStages task={task} />
            </Section>
          )}

          {/* Once a task is over its status says so: the bar is for work that is still going. */}
          {!over && !task.stages && (
            <Section
              title="Progress"
              aside={
                <span className="text-caption text-ink-2">
                  {task.status === "running" && task.etaMinutes !== undefined ? `About ${task.etaMinutes} min left (estimate)` : null}
                </span>
              }
            >
              <div className="flex items-center gap-3">
                <Progress
                  value={task.progress}
                  label="Task progress"
                  tone={needsHelp(task) || task.status === "waiting_approval" ? "warn" : task.status === "failed" ? "bad" : "accent"}
                />
                <span className="tnum w-10 shrink-0 text-end text-label">{task.progress}%</span>
              </div>
              {waits && <p className="mt-2 text-caption text-ink-2">{waits}. It begins by itself when it has what it needs.</p>}
              {current && !waits && (
                <p className="mt-2 text-caption text-ink-2">
                  <span className="text-ink">{current.state === "failed" ? "Stopped at:" : "Current step:"}</span> {current.label}
                </p>
              )}
              {task.status === "running" && current?.doing && <Doing text={current.doing} />}
            </Section>
          )}

          <TaskTeam task={task} />

          {!looking && (
            <Section
              title="Result"
              aside={
                (hasResult || canRunAgain) && (
                  <div className="-my-1 flex flex-wrap items-center justify-end gap-1">
                    {hasResult && (
                      <Button variant="ghost" size="sm" icon={<Copy className="size-3.5" />} onClick={copyResult}>
                        Copy
                      </Button>
                    )}
                    {hasResult && canChat && agent && (
                      <Button variant="ghost" size="sm" icon={<MessageSquare className="size-3.5" />} onClick={askAbout}>
                        Chat about it
                      </Button>
                    )}
                    {canRunAgain && (
                      <Button variant="ghost" size="sm" icon={<RotateCcw className="size-3.5" />} onClick={() => setAgain(true)}>
                        Run again
                      </Button>
                    )}
                  </div>
                )
              }
            >
              <ResultBody task={task} />
            </Section>
          )}

          {(task.description || task.source) && (
            <Section title="Request">
              {task.description && <Folded text={task.description} lines={4} className="max-w-[70ch] text-body text-ink-2" />}
              {/* A task that was given files shows them under Files. This line is for a source that is only described. */}
              {task.source && attached === created.length && (
                <div className={cn("flex items-center gap-2.5 rounded-md border border-line px-3 py-2", task.description && "mt-3")}>
                  <FileText className="size-4 shrink-0 text-ink-2" aria-hidden="true" />
                  <div className="min-w-0">
                    <p className="truncate text-label">{task.source.document}</p>
                    <p className="truncate text-caption text-ink-2">From {task.source.channel}</p>
                  </div>
                </div>
              )}
            </Section>
          )}

          {agent && <AgentApps agent={agent} onLeave={() => close(null)} />}
        </div>

        <div {...panel("steps")} className={SCROLL}>
          <HandoffHistory task={task} />
          <Section
            title={agent ? `${agent.name}'s steps` : "Steps"}
            aside={
              <span className="text-caption text-ink-2">
                {steps.done} of {steps.total} done{steps.leftOut > 0 && `, ${steps.leftOut} left out`}
              </span>
            }
          >
            {(task.handoffs?.length ?? 0) > 0 && (
              <p className="mb-4 max-w-[65ch] text-caption text-ink-2">
                An agent that takes a task over starts its own steps. What the agents before it did is under Activity.
              </p>
            )}
            <TaskProgressStepper steps={task.steps} />
          </Section>
        </div>

        <div {...panel("files")} className={SCROLL}>
          <TaskFiles task={task} uploading={uploading} />
        </div>

        <div {...panel("activity")} className={SCROLL}>
          <Section
            title="Activity"
            aside={
              log.loading || log.error ? undefined : <span className="text-caption text-ink-2">{pluralize(task.log.length, "event")}</span>
            }
          >
            {log.loading && (
              <p role="status" className="text-caption text-ink-2">
                Loading the log…
              </p>
            )}
            {log.error && (
              <div role="alert" className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-caption text-ink-2">We couldn't load the log. {log.error}</p>
                <Button size="sm" onClick={log.retry}>
                  Try again
                </Button>
              </div>
            )}
            <ExecutionTimeline events={task.log} />
          </Section>
        </div>

        {agent && canChat && (
          <div {...panel("chat")} ref={chatPanel} className="flex min-h-0 flex-1 flex-col">
            {chatOpened && <TaskChat agent={agent} task={task} onLeave={() => close(null)} />}
          </div>
        )}

        {/* What can be done with the task as it stands. In the chat, the box to write in is the bottom of the panel. */}
        {anyAction && tab !== "chat" && (
          <footer className="flex flex-wrap items-center gap-2 border-t border-line px-5 py-3 sm:px-6">
            {can.resume && (
              <Button icon={<Play className="size-4" />} onClick={() => run(task.id, "resume")}>
                Resume task
              </Button>
            )}
            {can.pause && (
              <Button icon={<Pause className="size-4" />} onClick={() => run(task.id, "pause")}>
                Pause task
              </Button>
            )}
            {/* On the first tab Retry stands beside the reason. From the other tabs, where a file was just added, it is here. */}
            {can.retry && !(stopped && tab === "overview") && (
              <Button icon={<RotateCcw className="size-4" />} onClick={() => void run(task.id, "retry", { note })}>
                {onceMoreTo(task) ? "One more round" : "Retry"}
              </Button>
            )}
            {can.handoff && (
              <Button icon={<ArrowRightLeft className="size-4" />} onClick={() => startHandoff(task.id)}>
                Hand off
              </Button>
            )}
            {can.cancel && (
              <Button variant="danger" className="ms-auto" icon={<Ban className="size-4" />} onClick={() => run(task.id, "cancel")}>
                Cancel task
              </Button>
            )}
          </footer>
        )}

        {again && <RunAgainModal task={task} onClose={() => setAgain(false)} />}

        {drop.over && (
          <div className="pointer-events-none absolute inset-0 z-1 flex items-center justify-center gap-2 border-2 border-dashed border-accent bg-accent-soft/80 text-label text-accent">
            <Upload className="size-4" aria-hidden="true" />
            Drop the files to attach them to this task
          </div>
        )}
      </div>
    </div>
  );
}
