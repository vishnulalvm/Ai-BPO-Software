import {
  ArrowRightLeft,
  Ban,
  Bot,
  CircleAlert,
  CircleCheck,
  Copy,
  Eye,
  FileText,
  MessageSquare,
  Paperclip,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  User,
  X,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ACCEPT } from "../lib/files";
import { useUploads } from "../lib/useUploads";
import { useCan } from "../store/useSession";
import { APPROVER_WHO, approvalCount } from "../lib/approvals";
import { cn, fullTime, money, pluralize, relative } from "../lib/format";
import { useTask, useTaskLog } from "../api/details";
import { href } from "../lib/route";
import { taskRef } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Approval, Task } from "../types";
import { ApprovalActions } from "./ApprovalActions";
import { AgentMark, PriorityBadge, StatusBadge } from "./Badges";
import { FactRow } from "./Common";
import { FileCard, UploadTray } from "./Files";
import { ExecutionTimeline, TaskProgressStepper } from "./TaskTimeline";
import { Button, IconButton } from "./ui/Button";
import { Field, Progress, Textarea } from "./ui/Fields";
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

const MAX_FILES = 20;
/** A task that is over takes no more files. One attached by mistake can still be taken off. */
const CLOSED: Task["status"][] = ["completed", "cancelled"];

/** The task's files: open one, attach more, take one off. */
function TaskFiles({ task }: { task: Task }) {
  const attachFiles = useStore((s) => s.attachFiles);
  const removeTaskFile = useStore((s) => s.removeTaskFile);
  const canManage = useCan("tasks.manage");
  const canAdd = useCan("files.add") && canManage && !CLOSED.includes(task.status);
  const attached = task.attachments ?? [];
  const { uploads, add, remove: takeBack, forget, fail } = useUploads(Math.max(0, MAX_FILES - attached.length));
  const fileInput = useRef<HTMLInputElement>(null);
  const [hint, setHint] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const attaching = useRef(new Set<string>());

  // A file goes onto the task as soon as the server has checked it.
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

  if (!attached.length && !canAdd) return null;

  const remove = async (fileId: string) => {
    setRemoving(fileId);
    await removeTaskFile(task.id, fileId);
    setRemoving(null);
  };

  return (
    <Section
      title="Files"
      aside={
        canAdd && (
          <>
            <input
              ref={fileInput}
              type="file"
              multiple
              hidden
              aria-label="Files for the task"
              accept={ACCEPT}
              onChange={(e) => {
                setHint(add(e.target.files) ?? "");
                e.target.value = "";
              }}
            />
            <Button size="sm" icon={<Paperclip className="size-3.5" />} onClick={() => fileInput.current?.click()}>
              Attach files
            </Button>
          </>
        )
      }
    >
      {attached.length > 0 ? (
        <ul className="flex flex-wrap gap-1.5">
          {attached.map((file) => (
            <li key={file.id} className="max-w-full min-w-0">
              <FileCard file={file} removing={removing === file.id} onRemove={canManage ? () => void remove(file.id) : undefined} />
            </li>
          ))}
        </ul>
      ) : (
        !uploads.length && (
          <p className="text-caption text-ink-2">No files yet. Attach an invoice, a statement or a sheet and the agent reads it.</p>
        )
      )}
      <UploadTray uploads={uploads} onRemove={takeBack} className="mt-2" />
      {hint && (
        <p role="status" className="mt-2 text-caption text-ink-2">
          {hint}
        </p>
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
        <span className="font-medium">{approved ? "Approved" : "Rejected"}</span>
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
        {handoffs.map((h) => {
          const fromAgent = agents.find((a) => a.id === h.from);
          return (
            <li key={h.id} className="relative flex gap-3">
              {fromAgent ? <AgentMark agent={fromAgent} size="sm" /> : <span className="size-6 rounded-[5px] bg-paper-2" />}
              <div className="min-w-0 flex-1 pt-0.5">
                <p className="text-label font-normal text-ink">
                  <span className="font-medium">{name(h.from)}</span> → <span className="font-medium">{name(h.to)}</span>
                </p>
                <p className="flex items-center gap-1 text-caption text-ink-2">
                  {h.by === "agent" ? <Bot className="size-3" /> : <User className="size-3" />}
                  {h.by === "agent" ? "Passed on by the agent" : "Moved by a person"}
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

function DrawerBody({ task }: { task: Task }) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useStore((s) => s.openTask);
  const run = useStore((s) => s.runTaskAction);
  const startHandoff = useStore((s) => s.startHandoff);
  const openAgentChat = useStore((s) => s.openAgentChat);
  const canChat = useCan("chat.use");
  const toast = useStore((s) => s.toast);
  const agent = useStore((s) => s.agents.find((a) => a.id === task.agentId));
  const department = useStore((s) => s.company.departments.find((d) => d.id === agent?.departmentId)?.name);
  const approval = useStore(
    (s) => s.approvals.filter((a) => a.taskId === task.id).sort((a, b) => b.requestedAt.localeCompare(a.requestedAt))[0],
  );
  const outputRef = useRef<HTMLDivElement>(null);
  const log = useTaskLog(task);
  const taskLabel = taskRef(task);
  useOverlay(ref, () => close(null));

  const current = task.steps.find((s) => s.state === "current" || s.state === "failed");
  const pending = approval?.status === "pending";
  const can = {
    pause: task.status === "running",
    resume: task.status === "paused",
    retry: task.status === "failed",
    cancel: ["queued", "running", "paused", "failed"].includes(task.status),
    output: task.status === "completed" && Boolean(task.output),
  };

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
        className="absolute inset-y-0 end-0 flex w-full max-w-180 animate-drawer-in flex-col bg-surface shadow-drawer outline-none"
      >
        <header className="border-b border-line px-5 pt-4 pb-4 sm:px-6">
          <div className="flex items-center gap-2">
            <span className="text-caption text-ink-2">{task.category}</span>
            <span className="ms-auto flex items-center gap-1">
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(taskLabel);
                  toast(`Task ID ${taskLabel} copied`, "info");
                }}
                className="mono flex h-7 items-center gap-1.5 rounded-md px-2 text-caption text-ink-2 hover:bg-paper-2 hover:text-ink"
                title="Copy task ID"
              >
                {taskLabel}
                <Copy className="size-3" />
              </button>
              {canChat && agent?.enabled && (
                <Button size="sm" icon={<MessageSquare className="size-3.5" />} onClick={() => openAgentChat(agent.id, task.id)}>
                  Chat about this task
                </Button>
              )}
              <IconButton label="Close task details" size="sm" onClick={() => close(null)}>
                <X className="size-4" />
              </IconButton>
            </span>
          </div>
          <h2 className="mt-1 text-title">{task.title}</h2>
          <p className="mt-1 max-w-[65ch] text-body text-ink-2">{task.description}</p>

          <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
            <div className="col-span-2 min-w-0 sm:col-span-1">
              <dt className="text-caption text-ink-2">Agent</dt>
              <dd className="mt-1">
                {agent ? (
                  <a
                    href={href(`/agents/${agent.id}`)}
                    onClick={() => close(null)}
                    className="flex items-center gap-2 rounded hover:underline hover:underline-offset-4"
                  >
                    <AgentMark agent={agent} size="sm" />
                    <span className="min-w-0">
                      <span className="block truncate text-label">{agent.name}</span>
                    </span>
                  </a>
                ) : (
                  <span className="text-label text-ink-2">Removed agent</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-caption text-ink-2">Department</dt>
              <dd className="mt-1 flex h-6 items-center text-label font-normal">{department ?? "None"}</dd>
            </div>
            <div>
              <dt className="text-caption text-ink-2">Status</dt>
              <dd className="mt-1 flex h-6 items-center">
                <StatusBadge status={task.status} />
              </dd>
            </div>
            <div>
              <dt className="text-caption text-ink-2">Priority</dt>
              <dd className="mt-1 flex h-6 items-center">
                <PriorityBadge priority={task.priority} />
              </dd>
            </div>
          </dl>
          <p className="mt-3 text-caption text-ink-2">
            Created{" "}
            <time dateTime={task.createdAt} title={fullTime(task.createdAt)}>
              {relative(task.createdAt).toLowerCase()}
            </time>
            <span aria-hidden="true" className="px-1.5 text-line-2">
              /
            </span>
            Updated{" "}
            <time dateTime={task.updatedAt} title={fullTime(task.updatedAt)}>
              {relative(task.updatedAt).toLowerCase()}
            </time>
          </p>
        </header>

        <div className="quiet-scroll min-h-0 flex-1 space-y-7 overflow-y-auto px-5 py-5 sm:px-6">
          {pending && approval && <ApprovalPanel approval={approval} task={task} />}
          {approval && !pending && <DecisionNote approval={approval} />}

          {task.status === "failed" && task.failure && (
            <div className="flex items-start gap-2.5 rounded-lg border border-bad/25 bg-bad-soft/60 px-4 py-3">
              <CircleAlert className="mt-0.5 size-4 shrink-0 text-bad" />
              <div className="min-w-0 flex-1">
                <p className="text-label text-ink">This task stopped</p>
                <p className="mt-0.5 text-label font-normal text-ink-2">{task.failure}</p>
              </div>
            </div>
          )}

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
                tone={
                  task.status === "failed" || task.status === "rejected"
                    ? "bad"
                    : task.status === "completed"
                      ? "ok"
                      : task.status === "waiting_approval"
                        ? "warn"
                        : "accent"
                }
              />
              <span className="tnum w-10 shrink-0 text-end text-label">{task.progress}%</span>
            </div>
            {current && (
              <p className="mt-2 text-caption text-ink-2">
                <span className="text-ink">{current.state === "failed" ? "Stopped at:" : "Current step:"}</span> {current.label}
              </p>
            )}
          </Section>

          <HandoffHistory task={task} />

          <TaskFiles task={task} />

          <div className="grid gap-7 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            <Section title="Execution steps">
              <TaskProgressStepper steps={task.steps} />
            </Section>

            <Section title="Input and output">
              {/* A task with files shows them above. This line is for a source that is only described. */}
              {task.source && !task.attachments?.length && (
                <div className="mb-3 flex items-center gap-2.5 rounded-md border border-line px-3 py-2">
                  <FileText className="size-4 shrink-0 text-ink-2" aria-hidden="true" />
                  <div className="min-w-0">
                    <p className="truncate text-label">{task.source.document}</p>
                    <p className="truncate text-caption text-ink-2">From {task.source.channel}</p>
                  </div>
                </div>
              )}
              {task.fields && task.fields.length > 0 ? (
                <dl>
                  {task.fields.map((f) => (
                    <FactRow key={f.label} label={f.label} strong={f.emphasis}>
                      <span className={f.mono ? "num" : undefined}>{f.value}</span>
                    </FactRow>
                  ))}
                </dl>
              ) : (
                !task.output && <p className="text-caption text-ink-2">Extracted data appears here once the agent has read the source.</p>
              )}
              {task.validation && (
                <p className={cn("mt-3 flex items-start gap-2 text-caption", task.validation.ok ? "text-ok" : "text-bad")}>
                  {task.validation.ok ? (
                    <CircleCheck className="mt-px size-3.5 shrink-0" />
                  ) : (
                    <CircleAlert className="mt-px size-3.5 shrink-0" />
                  )}
                  <span className="text-ink">{task.validation.text}</span>
                </p>
              )}
              {task.output && (
                <div
                  ref={outputRef}
                  tabIndex={-1}
                  className="mt-3 rounded-md bg-paper px-3 py-2.5 outline-none focus:ring-2 focus:ring-accent/30"
                >
                  <p className="text-caption text-ink-2">Result</p>
                  {/* A result can be a drafted message: its lines are kept. */}
                  <p className="mt-0.5 text-label font-normal break-words whitespace-pre-wrap text-ink">{task.output}</p>
                </div>
              )}
            </Section>
          </div>

          <Section
            title="Execution log"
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

        <footer className="flex flex-wrap items-center gap-2 border-t border-line px-5 py-3 sm:px-6">
          {task.status === "paused" ? (
            <Button icon={<Play className="size-4" />} onClick={() => run(task.id, "resume")}>
              Resume task
            </Button>
          ) : (
            <Button icon={<Pause className="size-4" />} disabled={!can.pause} onClick={() => run(task.id, "pause")}>
              Pause task
            </Button>
          )}
          <Button
            icon={<ArrowRightLeft className="size-4" />}
            disabled={task.status === "waiting_approval" || task.status === "cancelled"}
            title={task.status === "waiting_approval" ? "Approve or reject the request first" : undefined}
            onClick={() => startHandoff(task.id)}
          >
            Hand off
          </Button>
          <Button icon={<RotateCcw className="size-4" />} disabled={!can.retry} onClick={() => run(task.id, "retry")}>
            Retry
          </Button>
          <Button
            icon={<Eye className="size-4" />}
            disabled={!can.output}
            onClick={() => {
              outputRef.current?.scrollIntoView({ block: "center", behavior: "smooth" });
              outputRef.current?.focus({ preventScroll: true });
            }}
          >
            View output
          </Button>
          <Button
            variant="danger"
            className="ms-auto"
            icon={<Ban className="size-4" />}
            disabled={!can.cancel}
            onClick={() => run(task.id, "cancel")}
          >
            Cancel task
          </Button>
        </footer>
      </div>
    </div>
  );
}
