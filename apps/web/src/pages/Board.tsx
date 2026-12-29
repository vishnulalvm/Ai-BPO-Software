import {
  ArrowLeft,
  ArrowLeftToLine,
  ArrowRight,
  ArrowRightLeft,
  Activity,
  Bot,
  CalendarClock,
  Columns3,
  List,
  ListTodo,
  ChevronDown,
  GripVertical,
  CircleAlert,
  CircleCheckBig,
  Ellipsis,
  Hourglass,
  Layers,
  MessageSquare,
  Pause,
  Pencil,
  Play,
  Plus,
  SearchX,
  Waypoints,
  type LucideIcon,
} from "lucide-react";
import {
  closestCenter,
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  pointerWithin,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type Active,
  type CollisionDetection,
  type DragEndEvent,
  type Modifier,
} from "@dnd-kit/core";
import { horizontalListSortingStrategy, SortableContext, sortableKeyboardCoordinates, useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useEffect, useMemo, useState, type CSSProperties, type PointerEventHandler, type ReactNode } from "react";
import { AGENT_ICONS } from "../components/Badges";
import { EmptyState } from "../components/Common";
import { FlowBoard } from "../components/FlowBoard";
import { NewTaskModal } from "../components/NewTaskModal";
import { SchedulesModal } from "../components/SchedulesModal";
import { TaskCard } from "../components/TaskCard";
import { TaskList } from "../components/TaskList";
import { Button, IconButton } from "../components/ui/Button";
import { SearchInput } from "../components/ui/Fields";
import { Menu, MenuAt, type MenuItem } from "../components/ui/Menu";
import { firstTime } from "../lib/entrance";
import { flowToShow, shownFlows } from "../lib/flows";
import { cn, count, isToday, pluralize } from "../lib/format";
import { navigate } from "../lib/route";
import { byBoardOrder, CLOSED_STATUSES, HUES, isOpen, needsHelp, needsPerson, taskRef } from "../lib/selectors";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Agent, Approval, Task, TaskStatus } from "../types";

type Filter = "all" | "running" | "approval" | "failed" | "done";

const MATCH: Record<Filter, (t: Task) => boolean> = {
  all: () => true,
  running: (t) => t.status === "running",
  approval: needsPerson,
  failed: (t) => t.status === "failed" && !needsHelp(t),
  done: (t) => t.status === "completed",
};

/** `motion`: how the icon moves when the card is pointed at (the icon motions in index.css). */
const STATS: { id: Filter; label: string; icon: LucideIcon; motion: string; tone: string; caption: (n: number) => string }[] = [
  { id: "all", label: "All tasks", icon: Layers, motion: "icon-lift", tone: "#5d6b7e", caption: (n) => `${n} still open` },
  { id: "running", label: "Running now", icon: Activity, motion: "icon-draw", tone: "#2f6bed", caption: () => "Agents at work" },
  {
    id: "approval",
    label: "Needs you",
    icon: Hourglass,
    motion: "icon-flip",
    tone: "#c27400",
    caption: () => "Waiting for a decision, or for something that is missing",
  },
  { id: "failed", label: "Stopped", icon: CircleAlert, motion: "icon-shake", tone: "#c8372d", caption: () => "Need a look" },
  { id: "done", label: "Completed", icon: CircleCheckBig, motion: "icon-draw", tone: "#1f8a4c", caption: (n) => `${n} today` },
];

type View = "board" | "list" | "flows";
const VIEWS: { id: View; label: string; icon: LucideIcon; motion: string }[] = [
  { id: "board", label: "Board", icon: Columns3, motion: "icon-draw" },
  { id: "list", label: "List", icon: List, motion: "icon-go" },
  { id: "flows", label: "Flows", icon: Waypoints, motion: "icon-draw" },
];
const VIEW_KEY = "opsdesk-board-view";

function readView(): View {
  try {
    const kept = window.localStorage.getItem(VIEW_KEY);
    return VIEWS.find((view) => view.id === kept)?.id ?? "board";
  } catch {
    return "board";
  }
}

/** Board or List, with a white pill that slides between them. Flows too, for a company that has one (`flows`). */
function ViewSwitch({ view, flows, onChange }: { view: View; flows: boolean; onChange: (v: View) => void }) {
  const views = VIEWS.filter((one) => flows || one.id !== "flows");
  return (
    <div
      role="group"
      aria-label="View"
      className={cn("relative grid shrink-0 rounded-xl bg-paper-2 p-1", flows ? "grid-cols-3" : "grid-cols-2")}
    >
      <span
        aria-hidden="true"
        className="absolute inset-y-1 start-1 rounded-lg bg-surface shadow-[0_1px_2px_rgb(20_24_31/0.08),0_0_0_1px_rgb(20_24_31/0.04)] transition-transform duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)]"
        style={{
          width: `calc((100% - 0.5rem) / ${views.length})`,
          transform: `translateX(${views.findIndex((one) => one.id === view) * 100}%)`,
        }}
      />
      {views.map(({ id, label, icon: Icon, motion }) => (
        <button
          key={id}
          type="button"
          aria-pressed={view === id}
          onClick={() => onChange(id)}
          className={cn(
            "relative z-1 flex h-7 items-center justify-center gap-1.5 px-3 text-label transition-colors",
            view === id ? "text-ink" : "font-normal text-ink-2 hover:text-ink",
          )}
        >
          <Icon className={cn(motion, "size-4", view === id && "text-accent")} />
          <span className="max-sm:sr-only">{label}</span>
        </button>
      ))}
    </div>
  );
}

/**
 * The main screen: a row of headline numbers, then one column per enabled agent, or one table of every task. Or
 * one flow with its stages, for a company that has one: the others see nothing of flows. `flow`: the flow to open
 * it on.
 */
export function Board({ initialFilter, flow }: { initialFilter?: string | null; flow?: string | null }) {
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const approvals = useStore((s) => s.approvals);
  const taskCounts = useStore((s) => s.taskCounts);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>(initialFilter && initialFilter in MATCH ? (initialFilter as Filter) : "all");
  const [adding, setAdding] = useState<{ agentId?: string; flowId?: string; repeat?: "day" } | null>(null);
  const canCreate = useCan("tasks.create");
  const [showSchedules, setShowSchedules] = useState(false);
  const scheduleCount = useStore((s) => s.schedules.filter((x) => !x.paused).length);
  const [chosen, setViewState] = useState<View>(() => (flow ? "flows" : readView()));
  const flows = useStore((s) => s.flows);
  const shown = useMemo(() => shownFlows(flows, tasks), [flows, tasks]);
  const view = chosen === "flows" && shown.length === 0 ? "board" : chosen;
  const [flowId, setFlowId] = useState<string | null>(() => flow ?? flowToShow(shown));
  const flowHere = shown.find((one) => one.id === flowId) ?? shown[0];
  const setView = (v: View) => {
    setViewState(v);
    if (v === "flows" && view !== "flows") setFlowId(flowToShow(shown, flowId));
    try {
      window.localStorage.setItem(VIEW_KEY, v);
    } catch {
      // Blocked storage only means the choice is not remembered.
    }
  };
  const reorderAgent = useStore((s) => s.reorderAgent);
  const handoffTask = useStore((s) => s.handoffTask);
  const [draggingTask, setDraggingTask] = useState<string | null>(null);
  const sensors = useSensors(
    // A short travel before a drag starts, so clicks on the header still work.
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const enabled = useMemo(() => agents.filter((a) => a.enabled), [agents]);
  // Agents that have work come first and the free ones last. In each of the two groups the order is the
  // person's own, which is what dragging a column and "Move left" change.
  const busy = useMemo(() => new Set(tasks.filter(isOpen).map((t) => t.agentId)), [tasks]);
  const inOrder = useMemo(() => [...enabled.filter((a) => busy.has(a.id)), ...enabled.filter((a) => !busy.has(a.id))], [enabled, busy]);

  /** The agents a column can change places with: a free agent does not go before one that has work. */
  const groupOf = (agentId: string) => inOrder.filter((a) => busy.has(a.id) === busy.has(agentId)).map((a) => a.id);
  /** Whose place a dropped column takes. Dropped on the other group, it stops at the near end of its own. */
  const placeFor = (agentId: string, overId: string) => {
    const group = groupOf(agentId);
    if (group.includes(overId)) return overId;
    return busy.has(agentId) ? group[group.length - 1] : group[0];
  };

  // Finished tasks older than the loaded ones: the server finds them when the person searches, and the
  // next page loads when they ask for it.
  const olderTasks = useStore((s) => s.olderTasks);
  const loadOlderTasks = useStore((s) => s.loadOlderTasks);
  const findTasks = useStore((s) => s.findTasks);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const loadedFinished = tasks.filter((t) => !isOpen(t)).length;
  const allFinished = Math.max(
    loadedFinished,
    taskCounts.filter((c) => CLOSED_STATUSES.includes(c.status)).reduce((sum, c) => sum + c.count, 0),
  );
  useEffect(() => {
    const text = query.trim();
    if (text.length < 2 || !olderTasks) return;
    const search = new AbortController();
    const timer = setTimeout(() => void findTasks(text, search.signal), 300);
    return () => {
      clearTimeout(timer);
      search.abort();
    };
  }, [query, olderTasks, findTasks]);
  const visibleTasks = useMemo(() => tasks.filter((t) => enabled.some((a) => a.id === t.agentId)), [tasks, enabled]);

  const approvalByTask = useMemo(() => {
    const map = new Map<string, Approval>();
    for (const a of approvals) if (a.status === "pending") map.set(a.taskId, a);
    return map;
  }, [approvals]);

  const openCount = visibleTasks.filter(isOpen).length;
  // Every open task is loaded, so those are counted here. Of the finished ones only the newest are loaded:
  // their totals are the server's (and never less than what is on screen, while a new count is on its way).
  const closedCount = (status: TaskStatus) =>
    Math.max(
      visibleTasks.filter((t) => t.status === status).length,
      taskCounts.filter((c) => c.status === status && enabled.some((a) => a.id === c.agentId)).reduce((sum, c) => sum + c.count, 0),
    );
  const counts: Record<Filter, number> = {
    all: openCount + CLOSED_STATUSES.reduce((sum, status) => sum + closedCount(status), 0),
    running: visibleTasks.filter(MATCH.running).length,
    approval: visibleTasks.filter(MATCH.approval).length,
    failed: visibleTasks.filter(MATCH.failed).length,
    done: closedCount("completed"),
  };
  const doneToday = visibleTasks.filter((t) => t.status === "completed" && isToday(t.updatedAt)).length;

  const narrowed = Boolean(query.trim()) || filter !== "all";
  const columns = useMemo(() => {
    const q = query.trim().toLowerCase();
    return inOrder
      .map((agent) => ({
        agent,
        all: tasks.filter((t) => t.agentId === agent.id),
        tasks: tasks
          .filter((t) => t.agentId === agent.id)
          .filter(MATCH[filter])
          .filter((t) => !q || `${taskRef(t)} ${t.title} ${t.description} ${t.category}`.toLowerCase().includes(q))
          .sort(byBoardOrder),
      }))
      .filter((c) => !narrowed || c.tasks.length > 0);
  }, [inOrder, tasks, query, filter, narrowed]);
  const listRows = useMemo(() => columns.flatMap((c) => c.tasks), [columns]);
  const empty = view === "list" ? listRows.length === 0 : columns.length === 0;

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="shrink-0 space-y-3 px-4 pt-4 pb-3 sm:px-6">
        {/* A flow has numbers of its own: these are every agent's. */}
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5" hidden={view === "flows"}>
          {STATS.map((stat, i) => {
            const active = filter === stat.id && stat.id !== "all";
            const Icon = stat.icon;
            const value = counts[stat.id];
            return (
              <button
                key={stat.id}
                type="button"
                aria-pressed={active}
                title={stat.caption(stat.id === "done" ? doneToday : openCount)}
                onClick={() => setFilter(active ? "all" : stat.id)}
                data-entering={firstTime(`stat:${stat.id}`)}
                style={{
                  animationDelay: `${i * 40}ms`,
                  ...(active ? { borderColor: stat.tone, boxShadow: `0 0 0 3px ${stat.tone}1f` } : {}),
                }}
                className="flex entering:animate-rise-in items-center gap-3 rounded-xl border border-line bg-surface px-3 py-2.5 text-start shadow-card transition-[border-color,box-shadow] duration-200 hover:border-line-2"
              >
                <span
                  className="flex size-8 shrink-0 items-center justify-center rounded-lg"
                  style={{ background: `${stat.tone}14`, color: stat.tone }}
                >
                  <Icon className={cn(stat.motion, "size-4")} />
                </span>
                <span className="min-w-0 flex-1 truncate text-label font-normal text-ink-2">{stat.label}</span>
                <Figure value={value} />
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2">
          <SearchInput
            value={query}
            onChange={setQuery}
            placeholder="Search tasks"
            label="Search tasks on the board"
            className="min-w-0 flex-1 sm:max-w-72 [&_input]:rounded-xl [&_input]:bg-surface"
          />
          {filter !== "all" && view !== "flows" && (
            <button
              type="button"
              onClick={() => setFilter("all")}
              className="flex h-9 animate-pop-in items-center gap-1.5 rounded-xl bg-surface px-3 text-label font-normal text-ink-2 shadow-card hover:text-ink"
            >
              Showing: {STATS.find((s) => s.id === filter)?.label}
              <span aria-hidden="true">×</span>
            </button>
          )}
          <span className="ms-auto" />
          <button
            type="button"
            onClick={() => setShowSchedules(true)}
            title="Repeating tasks"
            className="flex h-9 items-center gap-1.5 rounded-xl bg-surface px-3 text-label font-normal text-ink-2 shadow-card transition-colors hover:text-ink"
          >
            <CalendarClock className="icon-wiggle size-4" />
            <span className="max-sm:hidden">Repeating</span>
            {scheduleCount > 0 && <span className="tnum rounded-md bg-accent-soft px-1.5 text-caption text-accent">{scheduleCount}</span>}
          </button>
          <ViewSwitch view={view} flows={shown.length > 0} onChange={setView} />
          {canCreate && (
            <Button
              variant="primary"
              className="rounded-xl"
              icon={<Plus className="icon-turn size-4" />}
              onClick={() => setAdding({ flowId: view === "flows" ? flowHere?.flow?.id : undefined })}
              aria-label="New task"
            >
              <span className="max-sm:hidden">New task</span>
            </Button>
          )}
        </div>
      </div>

      {view === "flows" && flowHere ? (
        <FlowBoard shown={shown} here={flowHere} onPick={setFlowId} onGive={(id) => setAdding({ flowId: id })} query={query} />
      ) : empty ? (
        <div className="mx-4 rounded-2xl border border-dashed border-line-2 bg-surface sm:mx-6">
          {narrowed ? (
            <EmptyState
              icon={<SearchX />}
              title={query.trim() ? `No tasks match “${query.trim()}”` : "Nothing here right now"}
              body="Try another search, or show every task."
              action={
                <Button
                  onClick={() => {
                    setQuery("");
                    setFilter("all");
                  }}
                >
                  Show all tasks
                </Button>
              }
            />
          ) : enabled.length > 0 ? (
            // Only the list can be empty here: the columns show an agent also when it has nothing to do.
            <EmptyState
              icon={<ListTodo />}
              title="No tasks yet"
              body="This list shows tasks only. To see your agents, switch to Board."
              action={
                canCreate && (
                  <Button variant="primary" onClick={() => setAdding({})}>
                    Give an agent a task
                  </Button>
                )
              }
            />
          ) : (
            <EmptyState
              icon={<Bot />}
              title="No agents switched on"
              body="Each agent gets its own column here. Create one or switch one on."
              action={
                <Button variant="primary" onClick={() => navigate("/agents")}>
                  Go to agents
                </Button>
              }
            />
          )}
        </div>
      ) : view === "list" ? (
        <div key="list" className="board-scroll min-h-0 flex-1 overflow-auto px-4 pb-6 sm:px-6">
          <TaskList tasks={listRows} agents={enabled} />
        </div>
      ) : (
        <div key="board" className="board-scroll min-h-0 flex-1 scroll-px-4 overflow-auto max-sm:snap-x max-sm:snap-mandatory">
          <DndContext
            sensors={sensors}
            collisionDetection={detectCollisions}
            modifiers={[horizontalOnly]}
            onDragStart={({ active }) => setDraggingTask(active.data.current?.type === "task" ? String(active.data.current.taskId) : null)}
            onDragCancel={() => setDraggingTask(null)}
            onDragEnd={({ active, over }: DragEndEvent) => {
              setDraggingTask(null);
              lastDragEnd = Date.now();
              if (!over) return;
              if (active.data.current?.type === "task") {
                // A card dropped on another agent's column is a handoff.
                const to = over.data.current?.agentId as string | undefined;
                if (to && to !== active.data.current.agentId) void handoffTask(String(active.data.current.taskId), to);
                return;
              }
              const moved = String(active.id);
              const target = placeFor(moved, String(over.id));
              if (target && target !== moved) reorderAgent(moved, target);
            }}
          >
            <SortableContext items={columns.map((c) => c.agent.id)} strategy={horizontalListSortingStrategy}>
              <div className="flex min-h-full w-max gap-4 px-4 pb-4 sm:px-6">
                {columns.map((c, i) => {
                  const group = groupOf(c.agent.id);
                  const at = group.indexOf(c.agent.id);
                  return (
                    <Column
                      onMove={(where) => {
                        const target = where === "first" ? group[0] : group[at + (where === "left" ? -1 : 1)];
                        if (target && target !== c.agent.id) reorderAgent(c.agent.id, target);
                      }}
                      isFirst={at === 0}
                      isLast={at === group.length - 1}
                      key={c.agent.id}
                      index={i}
                      agent={c.agent}
                      tasks={c.tasks}
                      allTasks={c.all}
                      approvalByTask={approvalByTask}
                      narrowed={narrowed}
                      onAddTask={() => setAdding({ agentId: c.agent.id })}
                    />
                  );
                })}
              </div>
            </SortableContext>
            <DragOverlay dropAnimation={{ duration: 180, easing: "cubic-bezier(0.2, 0, 0, 1)" }}>
              {draggingTask && <CardPreview taskId={draggingTask} approvalByTask={approvalByTask} />}
            </DragOverlay>
          </DndContext>
        </div>
      )}

      {olderTasks && (
        <div className="mt-auto flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-1 border-t border-line bg-surface px-4 py-2 sm:px-6">
          <p className="text-caption text-ink-2">
            Showing the newest {count(loadedFinished)} of {pluralize(allFinished, "finished task")}.
          </p>
          <Button
            size="sm"
            disabled={loadingOlder}
            onClick={() => {
              setLoadingOlder(true);
              void loadOlderTasks().finally(() => setLoadingOlder(false));
            }}
          >
            {loadingOlder ? "Loading…" : "Show older tasks"}
          </Button>
        </div>
      )}

      {adding && <NewTaskModal agentId={adding.agentId} flowId={adding.flowId} repeat={adding.repeat} onClose={() => setAdding(null)} />}
      {showSchedules && (
        <SchedulesModal
          onClose={() => setShowSchedules(false)}
          onNew={() => {
            setShowSchedules(false);
            setAdding({ repeat: "day" });
          }}
        />
      )}
    </div>
  );
}

/** Columns only slide sideways while dragged; cards move freely. */
const horizontalOnly: Modifier = ({ transform, active }) => (active?.data.current?.type === "task" ? transform : { ...transform, y: 0 });

/** Cards land on whichever column is under the pointer; columns reorder by nearest centre. */
const detectCollisions: CollisionDetection = (args) => {
  const type = args.active.data.current?.type;
  if (type === "task")
    return pointerWithin({ ...args, droppableContainers: args.droppableContainers.filter((c) => c.data.current?.type === "column-drop") });
  return closestCenter({ ...args, droppableContainers: args.droppableContainers.filter((c) => c.data.current?.type !== "column-drop") });
};

/** Set when a drag ends, so the click that follows a drop does not also open the task. */
let lastDragEnd = 0;

function DraggableCard({ task, children }: { task: Task; children: ReactNode }) {
  const { setNodeRef, listeners, isDragging } = useDraggable({
    id: `task:${task.id}`,
    data: { type: "task", taskId: task.id, agentId: task.agentId },
    // A task waiting on a person's decision stays with the agent that asked.
    disabled: task.status === "waiting_approval",
  });
  return (
    <div
      ref={setNodeRef}
      // Pointer only: keyboard users hand off from the status menu, so Space and Enter on the card's buttons stay theirs.
      onPointerDown={listeners?.onPointerDown as PointerEventHandler | undefined}
      onClickCapture={(e) => {
        if (Date.now() - lastDragEnd < 250) e.stopPropagation();
      }}
      className={cn("touch-manipulation transition-opacity duration-150", isDragging && "opacity-35")}
    >
      {children}
    </div>
  );
}

function CardPreview({ taskId, approvalByTask }: { taskId: string; approvalByTask: Map<string, Approval> }) {
  const task = useStore((s) => s.tasks.find((t) => t.id === taskId));
  const agent = useStore((s) => s.agents.find((a) => a.id === task?.agentId));
  if (!task || !agent) return null;
  return (
    <div className="w-80 rotate-2 cursor-grabbing rounded-2xl shadow-[0_24px_48px_-16px_rgb(20_24_31/0.35)]">
      <TaskCard task={task} agent={agent} approval={approvalByTask.get(task.id)} />
    </div>
  );
}

/** True when a task from another agent is being dragged. dnd-kit's `data.current` is a plain object, not a React ref. */
function isHandoffFrom(active: Active | null, agentId: string) {
  const data = active?.data.current;
  return data?.type === "task" && data.agentId !== agentId;
}

/** A number that pops when it changes while it is looked at, and not when the page is opened. */
function Figure({ value }: { value: number }) {
  const [shown, setShown] = useState({ value, changes: 0 });
  if (shown.value !== value) setShown({ value, changes: shown.changes + 1 });
  return (
    <span
      key={shown.changes}
      className={cn("tnum text-[1.25rem] leading-none font-semibold tracking-tight text-ink", shown.changes > 0 && "animate-pop-in")}
    >
      {value}
    </span>
  );
}

/** A four-pointed star around the middle of its own box. */
const STAR = "M0-6C.9-2.1 2.1-.9 6 0 2.1.9.9 2.1 0 6-.9 2.1-2.1.9-6 0-2.1-.9-.9-2.1 0-6Z";

/** An agent with nothing to do: a tick that is drawn once, in the agent's own colour. Decoration only. */
function FreeAgent({ id, hue }: { id: string; hue: (typeof HUES)[keyof typeof HUES] }) {
  return (
    <svg viewBox="0 0 160 120" aria-hidden="true" className="h-27 w-36" fill="none">
      <ellipse cx="80" cy="106" rx="46" ry="5" fill={hue.bg} />
      <ellipse cx="80" cy="106" rx="24" ry="2.5" fill={hue.pastel} opacity="0.6" />
      <circle cx="80" cy="58" r="44" fill={hue.bg} />
      <circle cx="80" cy="58" r="24" fill="#fff" fillOpacity="0.7" stroke={hue.fg} strokeOpacity="0.7" strokeWidth="4" />
      <path
        className="free-tick"
        data-entering={firstTime(`tick:${id}`)}
        d="M69 58l8 8 15-16"
        stroke={hue.fg}
        strokeWidth="5"
        strokeLinecap="round"
        strokeLinejoin="round"
        pathLength="1"
      />
      <path d="M113 19l4-9M121 28l9-5" stroke={hue.fg} strokeOpacity="0.7" strokeWidth="4" strokeLinecap="round" />
      <g transform="translate(26 46) scale(1.35)">
        <path className="free-star" d={STAR} fill={hue.pastel} />
      </g>
      <g transform="translate(136 70) scale(1.35)">
        <path className="free-star" style={{ animationDelay: "1.6s" } as CSSProperties} d={STAR} fill={hue.pastel} />
      </g>
    </svg>
  );
}

interface ColumnProps {
  onMove: (where: "first" | "left" | "right") => void;
  isFirst: boolean;
  isLast: boolean;
  agent: Agent;
  index: number;
  tasks: Task[];
  allTasks: Task[];
  approvalByTask: Map<string, Approval>;
  narrowed: boolean;
  onAddTask: () => void;
}

function Column({ agent, index, tasks, allTasks, approvalByTask, narrowed, onAddTask, onMove, isFirst, isLast }: ColumnProps) {
  const canCreate = useCan("tasks.create");
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({
    id: agent.id,
    data: { type: "column" },
  });
  const {
    active: dragging,
    isOver,
    setNodeRef: setDropRef,
  } = useDroppable({ id: `drop:${agent.id}`, data: { type: "column-drop", agentId: agent.id } });
  const incoming = isHandoffFrom(dragging, agent.id);
  const target = incoming && isOver;
  const drawerTaskId = useStore((s) => s.drawerTaskId);
  const updateAgent = useStore((s) => s.updateAgent);
  const openAgentChat = useStore((s) => s.openAgentChat);
  const canChat = useCan("chat.use");
  const toast = useStore((s) => s.toast);
  const [showFinished, setShowFinished] = useState(false);
  /** Where the agent's options were asked for with a right click (a two-finger tap on a trackpad). */
  const [optionsAt, setOptionsAt] = useState<{ x: number; y: number } | null>(null);
  const hue = HUES[agent.hue];
  const Icon = AGENT_ICONS[agent.icon];

  const open = narrowed ? tasks : tasks.filter(isOpen);
  const finished = narrowed ? [] : tasks.filter((t) => !isOpen(t));
  const running = allTasks.filter((t) => t.status === "running").length;
  const queued = allTasks.filter((t) => t.status === "queued").length;
  const statusLine = agent.paused ? "Paused" : running ? `Working on ${running}` : queued ? `${queued} in queue` : "Idle";
  const options: MenuItem[] = [
    ...(canChat ? [{ label: "Chat with agent", icon: <MessageSquare />, onSelect: () => openAgentChat(agent.id) }] : []),
    { label: "Edit workflow", icon: <Pencil />, onSelect: () => navigate(`/agents/${agent.id}`) },
    { label: "Add task", icon: <Plus />, onSelect: onAddTask, disabled: !canCreate },
    { label: "Move to first", icon: <ArrowLeftToLine />, onSelect: () => onMove("first"), disabled: isFirst },
    { label: "Move left", icon: <ArrowLeft />, onSelect: () => onMove("left"), disabled: isFirst },
    { label: "Move right", icon: <ArrowRight />, onSelect: () => onMove("right"), disabled: isLast },
    agent.paused
      ? {
          label: "Resume agent",
          icon: <Play />,
          onSelect: () => {
            updateAgent(agent.id, { paused: false });
            toast(`${agent.name} resumed`, "info");
          },
        }
      : {
          label: "Pause agent",
          icon: <Pause />,
          onSelect: () => {
            updateAgent(agent.id, { paused: true });
            toast(`${agent.name} paused`, "info");
          },
        },
  ];

  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Translate.toString(transform), transition }}
      className={cn("relative flex shrink-0 snap-start", isDragging && "z-(--z-overlay)")}
    >
      <section
        ref={setDropRef}
        aria-label={agent.name}
        // Anywhere on the column but on a task, which has a menu of its own.
        onContextMenu={(e) => {
          if ((e.target as HTMLElement).closest("article")) return;
          e.preventDefault();
          setOptionsAt({ x: e.clientX, y: e.clientY });
        }}
        data-entering={firstTime(`column:${agent.id}`)}
        style={{
          animationDelay: `${index * 60}ms`,
          background: `linear-gradient(180deg, ${hue.soft} 0%, ${hue.soft} 120px, rgb(255 255 255 / 0.5) 100%)`,
          boxShadow: target ? `inset 0 0 0 2px ${hue.fg}, 0 0 0 4px ${hue.bg}` : `inset 0 0 0 1px ${hue.bg}`,
        }}
        className={cn(
          "relative flex w-[86vw] max-w-84 entering:animate-rise-in flex-col rounded-3xl transition-[box-shadow,rotate,scale] duration-200 sm:w-84",
          target && "scale-[1.01]",
          isDragging && "scale-[1.02] rotate-1 shadow-[0_24px_48px_-16px_rgb(20_24_31/0.3)]",
        )}
      >
        <header className="sticky top-0 z-2 shrink-0 rounded-t-3xl p-2" style={{ background: hue.soft }}>
          <div
            className={cn(
              "group/head flex items-center gap-2 rounded-2xl p-1.5 ps-1.5 transition-colors hover:bg-surface/60",
              isDragging && "bg-surface shadow-card ring-2 ring-accent/30",
            )}
          >
            <div
              ref={setActivatorNodeRef}
              {...attributes}
              {...listeners}
              aria-label={`Reorder ${agent.name}. Press space, then the arrow keys to move it.`}
              className={cn(
                "flex min-w-0 flex-1 touch-none items-center gap-2 rounded-xl outline-none select-none focus-visible:ring-2 focus-visible:ring-accent",
                isDragging ? "cursor-grabbing" : "cursor-grab",
              )}
            >
              <span
                className="relative flex size-9 shrink-0 items-center justify-center overflow-hidden rounded-xl"
                style={{ background: hue.pastel, color: hue.fg }}
              >
                <Icon
                  className="size-4.5 transition-all duration-200 group-hover/head:-translate-y-6 group-hover/head:opacity-0"
                  strokeWidth={2.25}
                />
                <GripVertical
                  className="absolute size-4.5 translate-y-6 opacity-0 transition-all duration-200 group-hover/head:translate-y-0 group-hover/head:opacity-100"
                  strokeWidth={2.25}
                />
              </span>
              <div className="min-w-0 flex-1">
                <h2 className="flex items-center gap-1.5">
                  <span className="truncate text-label">{agent.name}</span>
                  <span
                    className="tnum shrink-0 rounded-md px-1.5 text-caption font-semibold"
                    style={{ background: hue.bg, color: hue.fg }}
                  >
                    {tasks.length}
                  </span>
                </h2>
                <p className="text-caption text-ink-2">{statusLine}</p>
              </div>
            </div>
            {canCreate && (
              <IconButton label={`Add task for ${agent.name}`} size="sm" onClick={onAddTask}>
                <Plus className="icon-turn size-4" />
              </IconButton>
            )}
            <Menu
              trigger={(props) => (
                <IconButton label={`${agent.name} options`} size="sm" {...props}>
                  <Ellipsis className="size-4" />
                </IconButton>
              )}
              items={options}
            />
          </div>
        </header>

        <div className="flex flex-1 flex-col gap-2.5 px-2 pt-1 pb-2">
          {incoming && (
            <div
              className={cn(
                "flex h-12 shrink-0 animate-pop-in items-center justify-center gap-1.5 rounded-2xl border-2 border-dashed text-label transition-colors",
                target ? "bg-surface" : "bg-surface/40",
              )}
              style={{ borderColor: target ? hue.fg : hue.pastel, color: hue.fg }}
            >
              <ArrowRightLeft className="size-4" />
              Hand off to {agent.name}
            </div>
          )}
          {open.map((task, i) => (
            <DraggableCard key={task.id} task={task}>
              <TaskCard index={i} task={task} agent={agent} approval={approvalByTask.get(task.id)} selected={drawerTaskId === task.id} />
            </DraggableCard>
          ))}

          {open.length === 0 && !narrowed && (
            <div
              data-entering={firstTime(`free:${agent.id}`)}
              className="flex shrink-0 entering:animate-rise-in flex-col items-center rounded-2xl bg-surface/70 px-4 pt-8 pb-6 text-center"
            >
              <FreeAgent id={agent.id} hue={hue} />
              <p className="mt-3 text-[0.9375rem] font-semibold text-ink">{agent.paused ? "Paused" : "I’m free!"}</p>
              <p className="mt-0.5 text-caption text-ink-2">No tasks at the moment.</p>
              {canCreate && (
                <button
                  type="button"
                  onClick={onAddTask}
                  className="mt-4 flex min-h-8 items-center gap-1.5 rounded-lg border border-line bg-surface py-1 ps-2.5 pe-3 text-start text-label font-normal text-ink-2 shadow-card transition-colors hover:border-line-2 hover:text-ink"
                >
                  <Plus className="icon-turn size-4 shrink-0" />
                  Give {agent.name} a task
                </button>
              )}
            </div>
          )}

          {finished.length > 0 && (
            <>
              <button
                type="button"
                aria-expanded={showFinished}
                onClick={() => setShowFinished((v) => !v)}
                className="flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl text-caption font-medium text-ink-2 transition-colors hover:bg-surface hover:text-ink"
              >
                <ChevronDown className={cn("size-3.5 transition-transform duration-300", showFinished && "rotate-180")} />
                {showFinished ? "Hide finished" : `${pluralize(finished.length, "finished task")}`}
              </button>
              {showFinished &&
                finished.map((task, i) => (
                  <TaskCard
                    key={task.id}
                    index={i}
                    task={task}
                    agent={agent}
                    approval={approvalByTask.get(task.id)}
                    selected={drawerTaskId === task.id}
                  />
                ))}
            </>
          )}
        </div>
      </section>
      {optionsAt && (
        <MenuAt
          key={`${optionsAt.x}:${optionsAt.y}`}
          at={optionsAt}
          label={`Options for ${agent.name}`}
          heading={agent.name}
          items={options}
          onClose={() => setOptionsAt(null)}
        />
      )}
    </div>
  );
}
