import { ChevronDown, Pencil, Plus, Waypoints } from "lucide-react";
import { useMemo, useState, type CSSProperties } from "react";
import { mayDecide } from "../lib/approvals";
import { byUrgency, cellOf, lanesOf, stageNow, type Cell, type CellKind, type Lane, type Shown } from "../lib/flows";
import { cn, pluralize } from "../lib/format";
import { navigate } from "../lib/route";
import { isOpen, taskRef } from "../lib/selectors";
import { useNow } from "../lib/useNow";
import { useCan, useMembership } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Agent, Approval, Task, TaskStage } from "../types";
import { AgentMark } from "./Badges";
import { EmptyState } from "./Common";
import { StageState } from "./FlowStages";
import { TaskMenu } from "./TaskCard";
import { Button } from "./ui/Button";
import { Segmented } from "./ui/Fields";

/** What is behind a cell, so that the ones that need somebody are seen first. */
const BOX: Record<CellKind, string> = {
  waiting: "",
  queued: "bg-paper-2/70",
  working: "bg-accent-soft/60",
  you: "bg-warn-soft/70",
  stopped: "bg-bad-soft/60",
  paused: "bg-paper-2/70",
  done: "",
  ended: "bg-paper-2/70",
};

/** One stage of one task: how it stands, and what the agent does or left. */
function StageCell({
  cell,
  stage,
  agent,
  now,
  decides,
  onOpen,
}: {
  cell: Cell;
  stage: TaskStage;
  /** Named only where it is not the one the column names: a person gave this stage to another agent. */
  agent?: Agent;
  now: number;
  /** The task waits for a decision that is this person's to make. */
  decides: boolean;
  onOpen: () => void;
}) {
  return (
    <div className={cn("h-full rounded-lg px-2.5 py-2", BOX[cell.kind])}>
      {/* Where there are no columns, the stage's name says which one it is. */}
      <p className="mb-1 text-caption font-medium text-ink lg:hidden">
        {stage.position + 1}. {stage.name}
      </p>
      <StageState cell={cell} now={now} decides={decides} />
      {agent && (
        <p className="mt-1 flex items-center gap-1 text-caption text-ink-2">
          <AgentMark agent={agent} size="sm" /> {agent.name}
        </p>
      )}
      {cell.detail && <p className="mt-1 line-clamp-3 text-caption break-words text-ink-2">{cell.detail}</p>}
      {(cell.kind === "you" || cell.kind === "stopped") && (
        <Button size="sm" className="mt-2" onClick={onOpen}>
          {decides ? "Look and decide" : "Open"}
        </Button>
      )}
    </div>
  );
}

function FlowRow({ task, lane, now, approval }: { task: Task; lane: Lane; now: number; approval?: Approval }) {
  const agents = useStore((s) => s.agents);
  const openTask = useStore((s) => s.openTask);
  const selected = useStore((s) => s.drawerTaskId === task.id);
  const role = useMembership()?.role;
  /** On a narrow screen a task shows the stage it is in. The others when it is asked for them. */
  const [all, setAll] = useState(false);
  const [menuAt, setMenuAt] = useState<{ x: number; y: number } | null>(null);
  const stages = task.stages ?? [];
  const here = stageNow(task) ?? stages.at(-1);
  const decides = Boolean(approval && mayDecide(role, approval.approver));

  return (
    <tr
      onClick={(e) => {
        if ((e.target as HTMLElement).closest("button, a")) return;
        openTask(task.id);
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        setMenuAt({ x: e.clientX, y: e.clientY });
      }}
      className={cn(
        "group/row cursor-pointer border-line align-top",
        "max-lg:mb-3 max-lg:block max-lg:rounded-xl max-lg:border max-lg:p-2 max-lg:shadow-card",
        "lg:[&:not(:last-child)>*]:border-b lg:[&>*]:border-line",
        selected ? "bg-accent-soft" : "bg-surface hover:bg-paper",
      )}
    >
      <th
        scope="row"
        className={cn(
          "text-start font-normal max-lg:block max-lg:px-2.5 max-lg:py-2",
          // The task stays in sight while its stages are scrolled sideways.
          "lg:sticky lg:start-0 lg:z-1 lg:border-e lg:border-line lg:py-3 lg:ps-4 lg:pe-3",
          selected ? "bg-accent-soft" : "bg-surface group-hover/row:bg-paper",
        )}
      >
        <button
          type="button"
          onClick={() => openTask(task.id)}
          className="text-start text-label text-ink outline-none hover:underline hover:underline-offset-4 focus-visible:underline"
        >
          {task.title}
        </button>
        <p className="mt-0.5 text-caption text-ink-2">
          <span className="mono">{taskRef(task)}</span>
          {here && isOpen(task) && ` · stage ${here.position + 1} of ${stages.length}`}
        </p>
        {menuAt && <TaskMenu key={`${menuAt.x}:${menuAt.y}`} task={task} at={menuAt} onClose={() => setMenuAt(null)} />}
      </th>
      {stages.map((stage, i) => {
        const other = lane.stages[i]?.agentId !== stage.agentId ? agents.find((a) => a.id === stage.agentId) : undefined;
        return (
          <td key={stage.position} className={cn("max-lg:block max-lg:py-0.5 lg:p-1.5", stage !== here && !all && "max-lg:hidden")}>
            <StageCell
              cell={cellOf(task, stage, agents)}
              stage={stage}
              agent={other}
              now={now}
              decides={decides && stage === here}
              onOpen={() => openTask(task.id)}
            />
          </td>
        );
      })}
      {stages.length > 1 && (
        <td className="max-lg:block lg:hidden">
          <button
            type="button"
            aria-expanded={all}
            onClick={() => setAll((now) => !now)}
            className="flex h-8 w-full items-center justify-center gap-1 rounded-lg text-caption font-medium text-ink-2 hover:bg-paper-2 hover:text-ink"
          >
            <ChevronDown className={cn("size-3.5 transition-transform", all && "rotate-180")} aria-hidden="true" />
            {all ? "Show less" : `Show all ${stages.length} stages`}
          </button>
        </td>
      )}
    </tr>
  );
}

/** Tasks as rows and stages as columns. On a narrow screen each task is a card. */
function LaneTable({
  lane,
  name,
  now,
  approvals,
  onGive,
}: {
  lane: Lane;
  name: string;
  now: number;
  approvals: Map<string, Approval>;
  onGive?: () => void;
}) {
  const agents = useStore((s) => s.agents);
  const [showFinished, setShowFinished] = useState(false);
  const open = lane.tasks.filter(isOpen);
  const finished = lane.tasks.filter((task) => !isOpen(task)).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  const rows = [...open.sort(byUrgency), ...(showFinished ? finished : [])];

  return (
    <div className="board-scroll lg:overflow-x-auto lg:rounded-2xl lg:border lg:border-line lg:bg-surface lg:shadow-card">
      <table
        aria-label={`Tasks in ${name}`}
        className="w-full border-separate border-spacing-0 max-lg:block lg:min-w-(--lane) lg:table-fixed"
        style={{ "--lane": `${15 + lane.stages.length * 13}rem` } as CSSProperties}
      >
        <colgroup className="max-lg:hidden">
          <col style={{ width: "15rem" }} />
        </colgroup>
        <thead className="max-lg:hidden">
          <tr className="align-top">
            <th
              scope="col"
              className="sticky start-0 z-1 border-e border-b border-line bg-paper py-3 ps-4 pe-3 text-start text-caption font-medium text-ink-2"
            >
              Task
            </th>
            {lane.stages.map((stage, i) => {
              const agent = agents.find((a) => a.id === stage.agentId);
              return (
                <th key={stage.name} scope="col" className="border-b border-line bg-paper px-4 py-3 text-start">
                  <span className="block text-label text-ink">
                    <span className="tnum text-ink-3">{i + 1}.</span> {stage.name}
                  </span>
                  <span className="mt-1 flex items-center gap-1.5 text-caption font-normal text-ink-2">
                    {agent && <AgentMark agent={agent} size="sm" />}
                    <span className="truncate">{agent?.name ?? "Removed agent"}</span>
                  </span>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody className="max-lg:block">
          {rows.map((task) => (
            <FlowRow key={task.id} task={task} lane={lane} now={now} approval={approvals.get(task.id)} />
          ))}
          {open.length === 0 && !showFinished && (
            <tr className="max-lg:block">
              <td colSpan={lane.stages.length + 1} className="px-4 py-6 text-center text-caption text-ink-2 max-lg:block">
                Nothing is on its way through this flow.
                {onGive && (
                  <div className="mt-3">
                    <Button icon={<Plus className="size-4" />} onClick={onGive}>
                      Give it a task
                    </Button>
                  </div>
                )}
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {finished.length > 0 && (
        <button
          type="button"
          aria-expanded={showFinished}
          onClick={() => setShowFinished((now) => !now)}
          className="flex h-10 w-full items-center justify-center gap-1.5 border-line text-caption font-medium text-ink-2 transition-colors hover:bg-paper hover:text-ink lg:border-t"
        >
          <ChevronDown className={cn("size-3.5 transition-transform", showFinished && "rotate-180")} aria-hidden="true" />
          {showFinished ? "Hide finished" : pluralize(finished.length, "finished task")}
        </button>
      )}
    </div>
  );
}

/**
 * The board's third view: one flow at a time, with where each of its tasks is, what came out so far, and what
 * needs a person. `shown`: the flows to choose from; `here`: the one on screen.
 */
export function FlowBoard({
  shown,
  here,
  onPick,
  onGive,
  query,
}: {
  shown: Shown[];
  here: Shown | undefined;
  onPick: (flowId: string) => void;
  /** Opens the form for a new task with this flow chosen. */
  onGive: (flowId: string) => void;
  query: string;
}) {
  const tasks = useStore((s) => s.tasks);
  const approvals = useStore((s) => s.approvals);
  const canCreate = useCan("tasks.create");
  const canEdit = useCan("agents.edit");
  const now = useNow();
  const waiting = useMemo(() => new Map(approvals.filter((a) => a.status === "pending").map((a) => [a.taskId, a])), [approvals]);

  if (!here) {
    return (
      <div className="mx-4 rounded-2xl border border-dashed border-line-2 bg-surface sm:mx-6">
        <EmptyState
          icon={<Waypoints />}
          title="No flows yet"
          body="A flow takes one task through several agents, stage by stage. A person can look between the stages."
          action={
            canEdit ? (
              <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => navigate("/agents?view=flows&flow=new")}>
                Make a flow
              </Button>
            ) : (
              <p className="text-caption text-ink-2">An admin or the owner can make one.</p>
            )
          }
        />
      </div>
    );
  }

  const words = query.trim().toLowerCase();
  const own = tasks.filter(
    (task) => task.flow?.id === here.id && (!words || `${taskRef(task)} ${task.title} ${task.description}`.toLowerCase().includes(words)),
  );
  const lanes = lanesOf(here.flow, own);
  const numbers = [
    { label: here.needYou === 1 ? "needs you" : "need you", value: here.needYou, tone: here.needYou ? "text-warn" : "text-ink" },
    { label: "working", value: here.working, tone: "text-ink" },
    ...(here.flow ? [{ label: "finished this week", value: here.flow.finishedThisWeek, tone: "text-ink" }] : []),
  ];

  return (
    <div className="board-scroll min-h-0 flex-1 space-y-4 overflow-auto px-4 pb-6 sm:px-6">
      {shown.length > 1 && (
        <Segmented
          label="Flow"
          value={here.id}
          onChange={onPick}
          // The number on a flow is how many of its tasks need somebody: that is what makes one look there.
          options={shown.map((one) => ({ value: one.id, label: one.name, count: one.needYou || undefined }))}
        />
      )}
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h2 className="text-title">{here.name}</h2>
          <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">
            {here.flow ? here.flow.purpose : "This flow was removed. The tasks that were under way go on to their end."}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <ul aria-label={`How ${here.name} stands`} className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
            {numbers.map((number) => (
              <li key={number.label} className="flex items-baseline gap-1.5 text-label font-normal text-ink-2">
                <span className={cn("tnum text-heading", number.tone)}>{number.value}</span> {number.label}
              </li>
            ))}
          </ul>
          {here.flow && canEdit && (
            <Button icon={<Pencil className="size-3.5" />} onClick={() => navigate(`/agents?view=flows&flow=${here.id}`)}>
              Edit flow
            </Button>
          )}
        </div>
      </div>
      {words && own.length === 0 ? (
        <p className="py-6 text-center text-caption text-ink-2">No task in this flow matches “{query.trim()}”.</p>
      ) : (
        lanes.map((lane) => (
          <section key={lane.stages.map((stage) => stage.name).join("\n")} className="space-y-2">
            {lane.before && here.flow && (
              <h3 className="text-label font-normal text-ink-2">Started before the flow was changed, and go on as they were</h3>
            )}
            <LaneTable
              lane={lane}
              name={here.name}
              now={now}
              approvals={waiting}
              onGive={here.flow && !lane.before && canCreate ? () => onGive(here.id) : undefined}
            />
          </section>
        ))
      )}
    </div>
  );
}
