import {
  addEdge,
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  NodeToolbar,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useConnectionStore,
  useEdgesState,
  useNodesState,
  useReactFlow,
  useViewport,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import {
  ArrowLeft,
  ChevronUp,
  CircleQuestionMark,
  Copy,
  Ellipsis,
  PanelLeftClose,
  PanelRightClose,
  Pencil,
  Plus,
  Redo2,
  Settings2,
  Trash2,
  Undo2,
  Wrench,
  X,
} from "lucide-react";
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { AGENT_ICONS, AGENT_ICON_LABEL, AgentMark } from "../components/Badges";
import { ConfirmDialog, EmptyState } from "../components/Common";
import { OfficeSetup } from "../components/IntegrationsPanel";
import { TOOL_COLOR, TOOL_ICON, TOOL_STATUS } from "../components/Tools";
import { Button, IconButton } from "../components/ui/Button";
import { Field, Select, Switch, Textarea, TextInput } from "../components/ui/Fields";
import { Menu, MenuAt, type MenuItem } from "../components/ui/Menu";
import { ApiError } from "../lib/api";
import { cn, uid } from "../lib/format";
import { href, navigate } from "../lib/route";
import { HUES, POLICY_HELP, POLICY_LABEL, PROVIDER_LABEL } from "../lib/selectors";
import {
  defaultWorkflow,
  fieldNote,
  makeNode,
  NODE_KINDS,
  NODE_SPECS,
  starterWorkflow,
  scrollThumb,
  stepsFrom,
  stepSummary,
  type NodeField,
} from "../lib/workflow";
import { useCan } from "../store/useSession";
import { useStore, type AgentDraft, type Saved } from "../store/useStore";
import type { AgentHue, AgentIconKey, ApprovalPolicy, Integration, ModelProvider, Workflow, WorkflowNode } from "../types";

type StepData = Omit<WorkflowNode, "id" | "x" | "y">;
type StepNode = Node<StepData, "step">;
type Meta = Omit<AgentDraft, "workflow">;

const DRAG_TYPE = "application/opsdesk-node";
const NODE_WIDTH = 256;
/** From one step's left edge to the next one's, and from one row of steps to the row under it. */
const STEP_GAP = NODE_WIDTH + 64;
const ROW_GAP = 160;
/** The dots that lines start from and end at sit beside a card's name, however tall the card grows. */
const DOT_TOP = 32;
/** A workflow too long to show whole at this size opens at its start instead: smaller, its cards cannot be read. */
const READABLE = 0.8;
const FRAME_EDGE = 48;
/** How far past the first and the last step the scroll bars reach, and how tall a card is taken to be before it is measured. */
const SCROLL_EDGE = 160;
const CARD_HEIGHT = 120;
/** How many changes can be undone, and how close together two changes of the same thing count as one. */
const HISTORY = 100;
const SAME_EDIT_MS = 1000;
const HELP_KEY = "opsdesk-builder-help";
const ARROW = { type: MarkerType.ArrowClosed, width: 16, height: 16, color: "#8e95a2" };

/* ---------- Conversion between saved workflows and React Flow ---------- */

function toFlow(workflow: Workflow): { nodes: StepNode[]; edges: Edge[] } {
  return {
    nodes: workflow.nodes.map(({ id, x, y, ...data }) => ({ id, type: "step", position: { x, y }, data })),
    edges: workflow.edges.map((e) => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.sourceHandle ?? null })),
  };
}

function fromFlow(nodes: StepNode[], edges: Edge[]): Workflow {
  return {
    nodes: nodes.map((n) => ({ ...n.data, id: n.id, x: Math.round(n.position.x), y: Math.round(n.position.y) })),
    edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.sourceHandle ?? null })),
  };
}

/** The draft as it stood at one moment: what Undo goes back to. */
interface Moment {
  nodes: StepNode[];
  edges: Edge[];
  meta: Meta;
}

/** What a moment would save. Two moments that say the same differ in nothing a person can see. */
const said = (moment: Moment) => JSON.stringify([fromFlow(moment.nodes, moment.edges), moment.meta]);

/* ---------- What the server found wrong with a save ---------- */

interface SaveProblems {
  /** About the agent or the workflow as a whole. Shown under the toolbar. */
  general: string[];
  /** About one step, by node id. Shown on the step's card. */
  byNode: Map<string, string[]>;
}

const NO_PROBLEMS: SaveProblems = { general: [], byNode: new Map() };

/** The server is the judge of a workflow. It answers with one message per step that needs fixing. */
function problemsOf(saved: Extract<Saved<string>, { ok: false }>): SaveProblems {
  const byNode = new Map<string, string[]>();
  const general = [saved.message];
  const listed = saved.error instanceof ApiError && saved.error.code === "invalid-workflow" ? saved.error.problem.errors : [];
  for (const item of Array.isArray(listed) ? (listed as { nodeId?: string | null; message?: string }[]) : []) {
    if (!item.message) continue;
    if (item.nodeId) byNode.set(item.nodeId, [...(byNode.get(item.nodeId) ?? []), item.message]);
    else general.push(item.message);
  }
  return { general, byNode };
}

/** What a card cannot see from its own step: what the server said about it, and how the lines stand. */
interface CanvasFacts {
  problems: SaveProblems["byNode"];
  /** Steps that no line leads to. A task never reaches one. */
  loose: Set<string>;
  /** Answers of a decision that lead nowhere yet, as `stepId:b0`. */
  open: Set<string>;
  /** Steps that no line leaves: the workflow ends there, or is not finished there. */
  ends: Set<string>;
}

const Canvas = createContext<CanvasFacts>({ problems: NO_PROBLEMS.byNode, loose: new Set(), open: new Set(), ends: new Set() });

/** A place on the screen, as the browser counts it. */
interface Point {
  x: number;
  y: number;
}

/** What a person can do to a step from its own card. */
interface CardActions {
  /** Asks which step to add after this one, or after one answer of a decision. The choices open at `at`. */
  addAfter: (stepId: string, answer: number | undefined, at: Point) => void;
  edit: (stepId: string) => void;
  duplicate: (stepId: string) => void;
  remove: (stepId: string) => void;
}

const nothing = () => undefined;
const Actions = createContext<CardActions>({ addAfter: nothing, edit: nothing, duplicate: nothing, remove: nothing });

/** What the canvas asks with a menu: about a step, about a line, or which step to add and where. */
type Asked =
  | { about: "step"; at: Point; id: string }
  | { about: "line"; at: Point; id: string }
  | { about: "add"; at: Point; after?: { id: string; answer?: number }; into?: string; place?: Point };

/* ---------- Canvas node ---------- */

/**
 * The plus after a step, or after one answer of a decision: it adds the step that comes next. It is always
 * there where no line leaves yet, and comes with the pointer, or with the selection, where one does.
 */
function AddNext({ stepId, answer, free, shown, name }: { stepId: string; answer?: number; free: boolean; shown: boolean; name: string }) {
  const { addAfter } = useContext(Actions);
  return (
    <span
      className={cn(
        // It begins past the dot and what catches the pointer around it, so a line can still be drawn from there.
        "nodrag nopan absolute start-full flex h-7 items-center px-1 transition-opacity",
        answer === undefined ? "ms-3.5" : "top-1/2 ms-6 -translate-y-1/2",
        free
          ? "before:absolute before:end-full before:top-1/2 before:w-2 before:border-t before:border-dashed before:border-line-2"
          : // Unseen, it lets the pointer through to the line it lies on.
            !shown &&
              "pointer-events-none opacity-0 group-focus-within/step:pointer-events-auto group-focus-within/step:opacity-100 group-hover/step:pointer-events-auto group-hover/step:opacity-100",
      )}
      style={answer === undefined ? { top: DOT_TOP - 14 } : undefined}
    >
      <button
        type="button"
        aria-label={name}
        title={name}
        onClick={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          addAfter(stepId, answer, { x: box.left, y: box.bottom + 6 });
        }}
        className="flex size-6 items-center justify-center rounded-full border border-line-2 bg-surface text-ink-2 shadow-card transition-colors hover:border-accent hover:bg-accent hover:text-white focus-visible:border-accent"
      >
        <Plus className="size-3.5" strokeWidth={2.5} />
      </button>
    </span>
  );
}

function StepCard({ id, data, selected, dragging }: NodeProps<StepNode>) {
  const spec = NODE_SPECS[data.kind];
  const Icon = spec.icon;
  const { problems, loose, open, ends } = useContext(Canvas);
  const { edit, duplicate, remove } = useContext(Actions);
  const name = data.title || spec.label;
  const tool = "flex h-7 items-center gap-1 rounded-md px-2 text-caption font-medium transition-colors";
  const mine = problems.get(id);
  const agentName = useStore((s) => (data.kind === "handoff" ? s.agents.find((a) => a.id === data.config.agent)?.name : undefined));
  const app = useStore((s) => (data.kind === "action" ? s.integrations.find((one) => one.id === data.config.tool) : undefined));
  // While a line is being drawn, every dot it can end on lights up.
  const joining = useConnectionStore((s) => s.connection.inProgress || s.connectionClickStartHandle !== null);
  const summary = stepSummary(data, { agent: () => agentName });
  const note = data.showOnNode ? data.description.trim() : "";

  return (
    <div
      className={cn(
        "group/step relative rounded-xl border bg-surface shadow-card transition-[border-color,box-shadow]",
        selected ? "border-accent/70 shadow-[0_0_0_4px_rgb(47_107_237/0.15)]" : mine ? "border-bad" : "border-line hover:border-line-2",
      )}
      style={{ width: NODE_WIDTH }}
    >
      {/* What can be done to the step, on the step itself, while it is the selected one. */}
      <NodeToolbar isVisible={selected && !dragging} position={Position.Top} offset={10}>
        <div role="toolbar" aria-label={`“${name}”`} className="flex gap-0.5 rounded-lg border border-line bg-surface p-0.5 shadow-pop">
          <button type="button" className={cn(tool, "text-ink hover:bg-paper-2")} onClick={() => edit(id)}>
            <Pencil className="size-3.5 text-ink-2" />
            Edit
          </button>
          <button type="button" className={cn(tool, "text-ink hover:bg-paper-2")} onClick={() => duplicate(id)}>
            <Copy className="size-3.5 text-ink-2" />
            Duplicate
          </button>
          <button type="button" className={cn(tool, "text-bad hover:bg-bad-soft")} onClick={() => remove(id)}>
            <Trash2 className="size-3.5" />
            Delete
          </button>
        </div>
      </NodeToolbar>
      {data.kind !== "trigger" && (
        <Handle type="target" position={Position.Left} style={{ top: DOT_TOP }} className={cn(joining && "step-dot-open")} />
      )}
      <div className="flex items-start gap-3 p-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-line text-accent">
          <Icon className="size-5" strokeWidth={1.75} />
        </span>
        <span className="flex min-h-10 min-w-0 flex-col justify-center">
          <span className="line-clamp-2 text-[0.9375rem] leading-tight font-semibold break-words text-ink">{name}</span>
          <span className="block truncate text-caption text-ink-2">{spec.label}</span>
        </span>
      </div>

      {/* What the step will do. A note shown on the card that says the same is not said twice. */}
      {summary !== note && <p className="mx-3 mb-3 line-clamp-2 text-caption break-words text-ink-2">{summary}</p>}

      {app && (
        <p className="mx-3 mb-3 flex items-center gap-1.5 text-caption text-ink-2">
          <AppIcon app={app} className="size-5" />
          <span className="truncate">{app.name}</span>
          {app.status !== "connected" && <span className="shrink-0 text-warn">{TOOL_STATUS[app.status].label}</span>}
        </p>
      )}

      {data.kind === "condition" ? (
        <div className="space-y-1.5 px-2.5 pb-2.5">
          {(data.branches ?? []).map((branch, i) => (
            <div
              key={i}
              className={cn(
                "relative flex h-8 items-center gap-2 rounded-md border px-2.5 text-caption text-ink",
                open.has(`${id}:b${i}`) ? "border-dashed border-line-2" : "border-line",
              )}
            >
              <span className="truncate">{branch || `Answer ${i + 1}`}</span>
              {open.has(`${id}:b${i}`) && <span className="ms-auto shrink-0 pe-2 text-ink-3">not joined yet</span>}
              <Handle type="source" position={Position.Right} id={`b${i}`} />
              <AddNext
                stepId={id}
                answer={i}
                free={open.has(`${id}:b${i}`)}
                shown={selected}
                name={`Add a step after the answer “${branch || i + 1}” of “${name}”`}
              />
            </div>
          ))}
        </div>
      ) : (
        <>
          <Handle type="source" position={Position.Right} style={{ top: DOT_TOP }} />
          {/* Nothing of this agent's workflow runs after a hand-off, so nothing is offered after one. */}
          {data.kind !== "handoff" && <AddNext stepId={id} free={ends.has(id)} shown={selected} name={`Add a step after “${name}”`} />}
        </>
      )}

      {note && (
        <p className="mx-2.5 mb-2.5 line-clamp-4 rounded-lg border border-line px-3 py-2 text-caption break-words text-ink-2">{note}</p>
      )}

      {mine ? (
        <ul role="alert" className="mx-2.5 mb-2.5 space-y-1 rounded-lg bg-bad-soft px-3 py-2 text-caption text-bad">
          {mine.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      ) : (
        loose.has(id) && (
          <p className="mx-2.5 mb-2.5 rounded-lg bg-warn-soft px-3 py-2 text-caption text-warn">
            No line leads here, so a task never reaches this step. Drag a line to it from the step before.
          </p>
        )
      )}
    </div>
  );
}

function AppIcon({ app, className }: { app: Integration; className?: string }) {
  const Icon = TOOL_ICON[app.kind] ?? Wrench;
  const color = TOOL_COLOR[app.kind] ?? "#5d6b7e";
  return (
    <span
      className={cn("flex shrink-0 items-center justify-center rounded-md", className)}
      style={{ background: `${color}1a`, color }}
      aria-hidden="true"
    >
      <Icon className="size-3.5" strokeWidth={2} />
    </span>
  );
}

const NODE_TYPES = { step: StepCard };

/* ---------- Panels ---------- */

interface PanelSectionProps {
  title: string;
  about?: string;
  /** Folded at first when false: for what is rarely needed. */
  startsOpen?: boolean;
  /** Something inside needs the person now, so it cannot be folded. */
  held?: boolean;
  children: ReactNode;
}

function PanelSection({ title, about, startsOpen = true, held = false, children }: PanelSectionProps) {
  const [chosen, setOpen] = useState(startsOpen);
  const open = chosen || held;
  return (
    <section className="border-t border-line px-4 py-4">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between text-label text-ink"
      >
        {title}
        <ChevronUp className={cn("size-4 text-ink-2 transition-transform", !open && "rotate-180")} />
      </button>
      {open && (
        <>
          {about && <p className="mt-1 text-caption text-ink-2">{about}</p>}
          <div className="mt-4 space-y-5">{children}</div>
        </>
      )}
    </section>
  );
}

interface StepLibraryProps {
  /** The name of the step a clicked one is put after. */
  after?: string;
  /** A workflow starts from one place: a second start is not offered. */
  hasStart: boolean;
  onAdd: (kind: StepData["kind"]) => void;
  onClose: () => void;
}

function StepLibrary({ after, hasStart, onAdd, onClose }: StepLibraryProps) {
  return (
    <aside
      aria-label="Steps to add"
      className="flex h-full flex-col rounded-xl border border-line bg-surface shadow-card lg:rounded-none lg:border-0 lg:shadow-none"
    >
      <div className="flex h-14 shrink-0 items-center justify-between px-4">
        <h2 className="text-heading">Add a step</h2>
        <Button
          size="sm"
          variant="ghost"
          aria-label="Hide the list of steps"
          icon={<PanelLeftClose className="size-3.5" />}
          onClick={onClose}
        >
          Hide
        </Button>
      </div>
      <p className="px-4 pb-3 text-caption text-ink-2">
        {after ? `Click one to put it after “${after}”.` : "Click one to add it at the end."} Or drag it to where you want it.
      </p>
      <ul className="plain-scroll min-h-0 flex-1 space-y-2 overflow-y-auto px-3 pb-3">
        {NODE_KINDS.map((kind) => {
          const spec = NODE_SPECS[kind];
          const Icon = spec.icon;
          const taken = kind === "trigger" && hasStart;
          return (
            <li key={kind}>
              <button
                type="button"
                draggable={!taken}
                disabled={taken}
                onDragStart={(e) => {
                  e.dataTransfer.setData(DRAG_TYPE, kind);
                  e.dataTransfer.effectAllowed = "move";
                }}
                onClick={() => onAdd(kind)}
                className="flex w-full cursor-grab items-center gap-3 rounded-xl border border-line bg-surface p-2.5 text-start transition-colors hover:border-line-2 hover:bg-paper active:cursor-grabbing disabled:cursor-default disabled:opacity-55 disabled:hover:border-line disabled:hover:bg-surface"
              >
                <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-line text-accent">
                  <Icon className="size-5" strokeWidth={1.75} />
                </span>
                <span className="min-w-0">
                  <span className="block text-[0.9375rem] leading-tight font-semibold">{spec.label}</span>
                  <span className="block text-caption text-ink-2">{taken ? "This workflow already has its start" : spec.help}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </aside>
  );
}

/** The few things nobody can guess about a canvas of steps and lines. */
function HowItWorks({ onClose }: { onClose: () => void }) {
  return (
    <section
      aria-label="How a workflow works"
      className="absolute inset-x-3 bottom-14 z-(--z-dropdown) rounded-xl border border-line bg-surface p-4 shadow-pop sm:start-3 sm:end-auto sm:w-88"
    >
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-heading">How a workflow works</h2>
        <IconButton label="Close this help" size="sm" className="-me-1.5 -mt-1.5" onClick={onClose}>
          <X className="size-4" />
        </IconButton>
      </div>
      <ul className="mt-2 space-y-2 text-caption text-ink-2">
        <li>
          <b className="font-medium text-ink">Steps run in order,</b> along the lines, from left to right. Each card is one step.
        </li>
        <li>
          <b className="font-medium text-ink">To add a step,</b> click the + after the step it should follow and choose what comes next.
          Opsdesk draws the lines.
        </li>
        <li>
          <b className="font-medium text-ink">To draw a line yourself,</b> drag from the dot on the right of one step to the dot on the left
          of the next. Or click the first dot, then the second.
        </li>
        <li>
          <b className="font-medium text-ink">To change, copy or remove a step,</b> click it: Edit, Duplicate and Delete appear above it. A
          right click (a two-finger tap on a trackpad) on a step or a line gives the same choices.
        </li>
        <li>
          <b className="font-medium text-ink">Click a step</b> to say what it should do. The agent's own instructions and the apps it may
          use are under “Agent settings”.
        </li>
      </ul>
      <Button size="sm" variant="primary" className="mt-3" onClick={onClose}>
        Got it
      </Button>
    </section>
  );
}

interface ConfigFieldProps {
  field: NodeField;
  value: string;
  hint?: string;
  onChange: (v: string) => void;
}

function ConfigField({ field, value, hint, onChange }: ConfigFieldProps) {
  const agents = useStore((s) => s.agents);

  if (field.type === "segmented") {
    return (
      <div>
        <p className="mb-1.5 text-label">{field.label}</p>
        <div role="group" aria-label={field.label} className="grid grid-flow-col gap-0.5 rounded-lg bg-paper-2 p-0.5">
          {field.options?.map((opt) => (
            <button
              key={opt}
              type="button"
              aria-pressed={value === opt}
              onClick={() => onChange(opt)}
              className={cn(
                "h-8 rounded-md text-label transition-colors",
                value === opt ? "bg-surface text-ink shadow-card" : "font-normal text-ink-2 hover:text-ink",
              )}
            >
              {opt}
            </button>
          ))}
        </div>
      </div>
    );
  }

  return (
    <Field label={field.label} hint={hint}>
      {(id) =>
        field.type === "textarea" ? (
          <Textarea id={id} value={value} placeholder={field.placeholder} onChange={(e) => onChange(e.target.value)} className="min-h-28" />
        ) : field.type === "text" ? (
          <TextInput id={id} value={value} placeholder={field.placeholder} onChange={(e) => onChange(e.target.value)} />
        ) : field.type === "agent" ? (
          <Select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
            <option value="">Choose an agent</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
                {a.enabled ? "" : " (switched off)"}
              </option>
            ))}
          </Select>
        ) : (
          <Select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
            {field.keepsOther && value && !field.options?.includes(value) && <option>{value}</option>}
            {field.options?.map((opt) => (
              <option key={opt}>{opt}</option>
            ))}
          </Select>
        )
      }
    </Field>
  );
}

interface AppFieldProps {
  label: string;
  value: string;
  /** The apps ticked for this agent. A step can use no other. */
  allowed: string[];
  onChange: (v: string) => void;
  onAllow: (appId: string) => void;
  onConnect: (app: Integration) => void;
}

/**
 * The way to connect an app from here, or why there is none: signing in starts here, and so does pairing
 * the office computer for what it brings (`OfficeSetup`). Nothing sends the person to Settings.
 */
function ConnectApp({ app, onConnect }: { app: Integration; onConnect: (app: Integration) => void }) {
  const canManage = useCan("integrations.manage");
  if (app.status === "connected") return null;
  const byComputer = app.way === "computer";
  if (canManage && !byComputer && app.connectable)
    return (
      <Button size="sm" variant="primary" className="self-start" onClick={() => onConnect(app)}>
        {app.status === "attention" ? `Connect ${app.name} again` : `Connect ${app.name}`}
      </Button>
    );
  if (canManage && byComputer) return <OfficeSetup app={app} />;
  const why = app.note ?? (canManage ? app.setup : "Ask an admin or an owner to connect it.");
  return why ? <p className="text-caption text-ink-2">{why}</p> : null;
}

/**
 * The app a step names. The agent has every app that is ticked for it in every step; naming one here tells
 * it which to use. An app that is not ticked for the agent does nothing in a step, so choosing one ticks it.
 */
function AppField({ label, value, allowed, onChange, onAllow, onConnect }: AppFieldProps) {
  const integrations = useStore((s) => s.integrations);
  const app = integrations.find((one) => one.id === value);
  const ticked = allowed.includes(value);
  const link = "font-medium text-accent hover:underline";

  return (
    <Field label={label} optional>
      {(id) => (
        <>
          <Select
            id={id}
            value={value}
            onChange={(e) => {
              onChange(e.target.value);
              if (e.target.value && !allowed.includes(e.target.value)) onAllow(e.target.value);
            }}
          >
            <option value="">No app in particular</option>
            {integrations.map((one) => (
              <option key={one.id} value={one.id}>
                {one.name}
                {one.status === "connected" ? "" : ` (${TOOL_STATUS[one.status].label.toLowerCase()})`}
              </option>
            ))}
          </Select>
          {!app ? (
            <p className="text-caption text-ink-2">
              In every step the agent can use all the apps ticked under Agent settings. Choose one here to say which this step is for.
            </p>
          ) : !ticked ? (
            <p className="text-caption text-warn">
              {app.name} is not ticked for this agent, so this step cannot use it.{" "}
              <button type="button" className={link} onClick={() => onAllow(app.id)}>
                Tick {app.name} for this agent
              </button>
            </p>
          ) : app.status !== "connected" ? (
            <>
              <p className="text-caption text-warn">
                {app.status === "attention" ? `${app.name} needs attention` : `${app.name} is not connected yet`}, so the agent cannot reach
                it.
              </p>
              <ConnectApp app={app} onConnect={onConnect} />
            </>
          ) : (
            <p className="text-caption text-ink-2">The agent is told to use {app.name} for this step.</p>
          )}
        </>
      )}
    </Field>
  );
}

interface NodePanelProps {
  node: StepNode;
  /** The apps ticked for the agent. */
  allowed: string[];
  onChange: (patch: Partial<StepData>) => void;
  onAllow: (appId: string) => void;
  onConnect: (app: Integration) => void;
  onRemoveBranch: (index: number) => void;
  onDuplicate: () => void;
  onDelete: () => void;
  onClose: () => void;
}

/** One step: what it does comes first, its name after, and what is rarely needed is folded away. */
function NodePanel({ node, allowed, onChange, onAllow, onConnect, onRemoveBranch, onDuplicate, onDelete, onClose }: NodePanelProps) {
  const { data } = node;
  const spec = NODE_SPECS[data.kind];
  const Icon = spec.icon;
  const branches = data.branches ?? [];
  const setConfig = (key: string, v: string) => onChange({ config: { ...data.config, [key]: v } });
  const folded = spec.fields.filter((field) => field.more);
  // A note that was written and a choice that was made are not hidden behind a fold.
  const [opened] = useState(
    () =>
      (spec.note.place === "more" && Boolean(data.description.trim())) ||
      folded.some((field) => (data.config[field.key] ?? field.options?.[0]) !== field.options?.[0]),
  );

  const note = (
    <div className="space-y-2">
      <Field label={spec.note.label} optional={spec.note.place !== "first"} hint={spec.note.hint}>
        {(id) => (
          <Textarea
            id={id}
            value={data.description}
            placeholder={spec.note.placeholder}
            onChange={(e) => onChange({ description: e.target.value })}
          />
        )}
      </Field>
      {(data.description.trim() || data.showOnNode) && (
        <div className="flex items-center justify-between gap-3">
          <span className="text-caption text-ink-2">Show this on the step's card</span>
          <Switch
            checked={Boolean(data.showOnNode)}
            onChange={(showOnNode) => onChange({ showOnNode })}
            label="Show this on the step's card"
          />
        </div>
      )}
    </div>
  );

  const asked = (field: NodeField) => {
    const { hint, ...named } = fieldNote(data.kind, field.key, data.config);
    const value = data.config[field.key] ?? "";
    return field.type === "tool" ? (
      <AppField
        key={field.key}
        label={field.label}
        value={value}
        allowed={allowed}
        onChange={(v) => setConfig(field.key, v)}
        onAllow={onAllow}
        onConnect={onConnect}
      />
    ) : (
      <ConfigField key={field.key} field={{ ...field, ...named }} value={value} hint={hint} onChange={(v) => setConfig(field.key, v)} />
    );
  };

  return (
    <>
      <div className="flex items-center gap-3 px-4 pt-3.5">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-line text-accent">
          <Icon className="size-5" strokeWidth={1.75} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-heading">{data.title || spec.label}</p>
          <p className="text-caption text-ink-2">{spec.label} step</p>
        </div>
        <Menu
          trigger={(props) => (
            <IconButton label="Step options" size="sm" {...props}>
              <Ellipsis className="size-4" />
            </IconButton>
          )}
          items={[
            { label: "Duplicate step", icon: <Copy />, onSelect: onDuplicate },
            { label: "Delete step", icon: <Trash2 />, onSelect: onDelete },
          ]}
        />
        <Button size="sm" variant="ghost" aria-label="Hide this panel" icon={<PanelRightClose className="size-3.5" />} onClick={onClose}>
          Hide
        </Button>
      </div>
      <p className="px-4 pt-2 pb-4 text-caption text-ink-2">{spec.about}</p>

      <div className="space-y-5 border-t border-line px-4 py-4">
        {spec.note.place === "first" && note}

        {spec.fields.filter((field) => !field.more).map(asked)}

        {data.kind === "condition" && (
          <div>
            <p className="text-label">Possible answers</p>
            <p className="mt-1 mb-2 text-caption text-ink-2">
              Each answer has its own dot on the card. Draw a line from it to the step that comes next for that answer.
            </p>
            <ul className="space-y-2">
              {branches.map((branch, i) => (
                <li key={i} className="flex items-center gap-1.5">
                  <TextInput
                    aria-label={`Answer ${i + 1}`}
                    value={branch}
                    onChange={(e) => onChange({ branches: branches.map((b, j) => (j === i ? e.target.value : b)) })}
                  />
                  <IconButton
                    label={`Remove the answer ${branch || i + 1}`}
                    size="sm"
                    disabled={branches.length <= 2}
                    onClick={() => onRemoveBranch(i)}
                  >
                    <X className="size-4" />
                  </IconButton>
                </li>
              ))}
            </ul>
            <Button
              size="sm"
              variant="ghost"
              className="mt-2"
              icon={<Plus className="size-3.5" />}
              onClick={() => onChange({ branches: [...branches, `Option ${branches.length + 1}`] })}
            >
              Add an answer
            </Button>
          </div>
        )}

        {spec.note.place === "inline" && note}

        <Field
          label="Step name"
          hint={
            data.kind === "trigger"
              ? "A short name for this card."
              : "A short name. It is shown on the card and in every task's list of steps."
          }
        >
          {(id) => <TextInput id={id} value={data.title} placeholder={spec.label} onChange={(e) => onChange({ title: e.target.value })} />}
        </Field>
      </div>

      {(spec.note.place === "more" || folded.length > 0) && (
        <PanelSection title="More options" startsOpen={opened}>
          {spec.note.place === "more" && note}
          {folded.map(asked)}
        </PanelSection>
      )}
    </>
  );
}

interface AgentPanelProps {
  meta: Meta;
  onChange: (patch: Partial<Meta>) => void;
  error: string;
  onConnect: (app: Integration) => void;
  onClose: () => void;
}

/** The agent itself: who it is and what it is told first, then the apps it may use, and the rest folded away. */
function AgentPanel({ meta, onChange, error, onConnect, onClose }: AgentPanelProps) {
  const departments = useStore((s) => s.company.departments);
  const integrations = useStore((s) => s.integrations);
  const enabledProviders = useStore((s) => s.settings.enabledProviders);
  const placed = departments.some((d) => d.id === meta.departmentId);

  return (
    <>
      <div className="flex items-center gap-3 px-4 py-3.5">
        <AgentMark agent={meta} size="lg" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-heading">{meta.name || "New agent"}</p>
          <p className="text-caption text-ink-2">Agent settings</p>
        </div>
        <Button size="sm" variant="ghost" aria-label="Hide this panel" icon={<PanelRightClose className="size-3.5" />} onClick={onClose}>
          Hide
        </Button>
      </div>

      <div className="space-y-5 border-t border-line px-4 py-4">
        <Field label="Name">
          {(id) => (
            <>
              <TextInput
                id={id}
                value={meta.name}
                aria-invalid={Boolean(error)}
                placeholder="Returns Agent"
                onChange={(e) => onChange({ name: e.target.value })}
              />
              {error && <p className="text-caption text-bad">{error}</p>}
            </>
          )}
        </Field>
        <Field
          label="Job description and rules"
          hint="The agent reads this before every task and every chat. Write its job, the rules it must keep and how it should write, the way you would brief a new employee."
        >
          {(id) => (
            <Textarea
              id={id}
              value={meta.description}
              className="min-h-48"
              placeholder={
                "You handle customer returns.\nCheck each return against the order and the 15-day limit.\nNever promise a refund above ₹5,000: ask a person first.\nWrite short and polite."
              }
              onChange={(e) => onChange({ description: e.target.value })}
            />
          )}
        </Field>
      </div>

      <PanelSection
        title="Apps this agent can use"
        about="Tick the apps it may read and write in. It reaches nothing else outside Opsdesk."
      >
        <fieldset>
          <legend className="sr-only">Apps this agent can use</legend>
          <ul className="divide-y divide-line">
            {integrations.map((app) => {
              const checked = meta.tools.includes(app.id);
              return (
                <li key={app.id} className="flex flex-col gap-2 py-1.5">
                  <label className="flex min-h-8 cursor-pointer items-center gap-2.5">
                    <input
                      type="checkbox"
                      className="size-4 shrink-0 accent-(--color-accent)"
                      checked={checked}
                      onChange={() => onChange({ tools: checked ? meta.tools.filter((t) => t !== app.id) : [...meta.tools, app.id] })}
                    />
                    <AppIcon app={app} className="size-6" />
                    <span className="min-w-0 flex-1 truncate text-label font-normal">{app.name}</span>
                    <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-caption font-medium", TOOL_STATUS[app.status].className)}>
                      {TOOL_STATUS[app.status].label}
                    </span>
                  </label>
                  {/* An app the agent is to use and cannot reach: the way to connect it is right here. */}
                  {checked && app.status !== "connected" && (
                    <div className="flex flex-col gap-2 ps-6.5 pb-1.5">
                      <ConnectApp app={app} onConnect={onConnect} />
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </fieldset>
      </PanelSection>

      <PanelSection title="When it asks a person">
        <Field label="Approvals" hint={POLICY_HELP[meta.approvalPolicy]}>
          {(id) => (
            <Select id={id} value={meta.approvalPolicy} onChange={(e) => onChange({ approvalPolicy: e.target.value as ApprovalPolicy })}>
              {(Object.keys(POLICY_LABEL) as ApprovalPolicy[]).map((p) => (
                <option key={p} value={p}>
                  {POLICY_LABEL[p]}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </PanelSection>

      {/* Folded, unless the agent has no department: it cannot be saved without one. */}
      <PanelSection title="More options" startsOpen={false} held={!placed}>
        <Field label="Department">
          {(id) =>
            departments.length === 0 ? (
              <p id={id} className="text-caption text-ink-2">
                This company has no departments, and an agent belongs to one.{" "}
                <a href="#/settings?section=departments" className="font-medium text-accent hover:underline">
                  Add a department in Settings
                </a>
                , then come back.
              </p>
            ) : (
              <Select id={id} value={meta.departmentId} onChange={(e) => onChange({ departmentId: e.target.value })}>
                {/* The department it had was removed, or the first one was added while this screen was open. */}
                {!placed && <option value="">Choose a department</option>}
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </Select>
            )
          }
        </Field>
        <Field label="AI provider" hint="The AI that does this agent's thinking. Providers are set up under Settings, AI providers.">
          {(id) => (
            <Select id={id} value={meta.provider} onChange={(e) => onChange({ provider: e.target.value as ModelProvider })}>
              {(Object.keys(PROVIDER_LABEL) as ModelProvider[]).map((p) => (
                <option key={p} value={p} disabled={!enabledProviders[p] && p !== meta.provider}>
                  {PROVIDER_LABEL[p]}
                  {!enabledProviders[p] ? " (off in Settings)" : ""}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <div>
          <p className="mb-1.5 text-label">Icon</p>
          <div className="flex flex-wrap gap-1" role="radiogroup" aria-label="Icon">
            {(Object.keys(AGENT_ICONS) as AgentIconKey[]).map((key) => {
              const Icon = AGENT_ICONS[key];
              return (
                <button
                  key={key}
                  type="button"
                  role="radio"
                  aria-checked={meta.icon === key}
                  aria-label={AGENT_ICON_LABEL[key]}
                  title={AGENT_ICON_LABEL[key]}
                  onClick={() => onChange({ icon: key })}
                  className={cn(
                    "flex size-8 items-center justify-center rounded-md border transition-colors",
                    meta.icon === key ? "border-accent bg-accent-soft text-accent" : "border-transparent text-ink-2 hover:bg-paper-2",
                  )}
                >
                  <Icon className="size-4" />
                </button>
              );
            })}
          </div>
        </div>
        <div>
          <p className="mb-2 text-label">Colour</p>
          <div className="flex flex-wrap gap-2.5 ps-0.5" role="radiogroup" aria-label="Colour">
            {(Object.keys(HUES) as AgentHue[]).map((hue) => (
              <button
                key={hue}
                type="button"
                role="radio"
                aria-checked={meta.hue === hue}
                aria-label={HUES[hue].label}
                title={HUES[hue].label}
                onClick={() => onChange({ hue })}
                className={cn("size-5 rounded-full outline-offset-2", meta.hue === hue && "outline-2 outline-ink")}
                style={{ background: HUES[hue].pastel }}
              />
            ))}
          </div>
        </div>
        <div className="flex items-center justify-between gap-3">
          <span className="text-label font-normal text-ink-2">Show on the board</span>
          <Switch checked={meta.enabled} onChange={(enabled) => onChange({ enabled })} label="Agent enabled" />
        </div>
      </PanelSection>
    </>
  );
}

/* ---------- Scroll bars ---------- */

interface ScrollBarProps {
  label: string;
  /** Left to right, or top to bottom. */
  across: boolean;
  /** Where the steps begin and end, and the part of the canvas that is on screen, in the canvas's own measure. */
  content: [number, number];
  view: [number, number];
  /** Asks for the part on screen to begin here. */
  onMove: (to: number) => void;
}

/** A scroll bar of the canvas. It is not shown while everything is on screen. */
function ScrollBar({ label, across, content, view, onMove }: ScrollBarProps) {
  const track = useRef<HTMLDivElement>(null);
  /** A drag of the thumb: where the pointer and the view were when it began, and what the bar then stood for. */
  const drag = useRef<{ from: number; view: number; low: number; high: number; length: number } | null>(null);
  const thumb = scrollThumb(content, view);
  if (!thumb) return null;
  const shown = view[1] - view[0];
  const within = (to: number, low = thumb.low, high = thumb.high) => Math.min(Math.max(to, low), high - shown);
  const at = (e: ReactPointerEvent) => (across ? e.clientX : e.clientY);

  const grab = (e: ReactPointerEvent<HTMLDivElement>) => {
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    const length = across ? track.current!.clientWidth : track.current!.clientHeight;
    drag.current = { from: at(e), view: view[0], low: thumb.low, high: thumb.high, length };
  };
  const pull = (e: ReactPointerEvent) => {
    const held = drag.current;
    if (!held || held.length === 0) return;
    onMove(within(held.view + ((at(e) - held.from) / held.length) * (held.high - held.low), held.low, held.high));
  };
  /** A click beside the thumb moves most of a screen towards the click. */
  const page = (e: ReactPointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const where = across ? (e.clientX - box.left) / box.width : (e.clientY - box.top) / box.height;
    onMove(within(view[0] + (where < thumb.at ? -0.9 : 0.9) * shown));
  };
  const step = (e: ReactKeyboardEvent) => {
    const back = across ? "ArrowLeft" : "ArrowUp";
    const on = across ? "ArrowRight" : "ArrowDown";
    if (e.key !== back && e.key !== on) return;
    e.preventDefault();
    onMove(within(view[0] + (e.key === back ? -80 : 80)));
  };

  return (
    <div
      ref={track}
      role="scrollbar"
      aria-label={label}
      aria-controls="workflow-canvas"
      aria-orientation={across ? "horizontal" : "vertical"}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round((thumb.at / (1 - thumb.size)) * 100)}
      tabIndex={0}
      onKeyDown={step}
      onPointerDown={page}
      className={cn(
        "absolute z-(--z-dropdown) rounded-full bg-ink/5 transition-colors hover:bg-ink/10",
        across ? "inset-x-2 bottom-1 h-2.5 pe-3" : "inset-y-2 end-1 mb-3 w-2.5",
      )}
    >
      <div
        onPointerDown={grab}
        onPointerMove={pull}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
        className="absolute cursor-grab touch-none rounded-full bg-ink-3 transition-colors hover:bg-ink-2 active:cursor-grabbing active:bg-ink-2"
        style={
          across
            ? { insetBlock: 0, left: `${thumb.at * 100}%`, width: `${thumb.size * 100}%` }
            : { insetInline: 0, top: `${thumb.at * 100}%`, height: `${thumb.size * 100}%` }
        }
      />
    </div>
  );
}

/** The canvas's scroll bars: where the part on screen lies among the steps, and a way to move it. */
function CanvasScroll({ nodes, room }: { nodes: StepNode[]; room: RefObject<HTMLDivElement | null> }) {
  const { x, y, zoom } = useViewport();
  const { setViewport } = useReactFlow();
  const [size, setSize] = useState({ width: 0, height: 0 });

  useEffect(() => {
    const canvas = room.current;
    if (!canvas) return;
    const watch = new ResizeObserver(() => setSize({ width: canvas.clientWidth, height: canvas.clientHeight }));
    watch.observe(canvas);
    return () => watch.disconnect();
  }, [room]);

  if (nodes.length === 0 || size.width === 0 || size.height === 0) return null;
  const left = Math.min(...nodes.map((n) => n.position.x)) - SCROLL_EDGE;
  const right = Math.max(...nodes.map((n) => n.position.x + (n.measured?.width ?? NODE_WIDTH))) + SCROLL_EDGE;
  const top = Math.min(...nodes.map((n) => n.position.y)) - SCROLL_EDGE;
  const bottom = Math.max(...nodes.map((n) => n.position.y + (n.measured?.height ?? CARD_HEIGHT))) + SCROLL_EDGE;

  return (
    <>
      <ScrollBar
        label="Scroll the workflow sideways"
        across
        content={[left, right]}
        view={[-x / zoom, (size.width - x) / zoom]}
        onMove={(to) => void setViewport({ x: -to * zoom, y, zoom })}
      />
      <ScrollBar
        label="Scroll the workflow up and down"
        across={false}
        content={[top, bottom]}
        view={[-y / zoom, (size.height - y) / zoom]}
        onMove={(to) => void setViewport({ x, y: -to * zoom, zoom })}
      />
    </>
  );
}

/* ---------- Builder ---------- */

export function AgentBuilder({ agentId }: { agentId?: string }) {
  const exists = useStore((s) => !agentId || s.agents.some((a) => a.id === agentId));
  if (!exists) {
    return (
      <div className="p-6">
        <EmptyState
          title="This agent doesn't exist"
          body="It may have been removed."
          action={<Button onClick={() => navigate("/agents")}>Back to agents</Button>}
        />
      </div>
    );
  }
  return (
    <ReactFlowProvider>
      <Builder agentId={agentId} />
    </ReactFlowProvider>
  );
}

function Builder({ agentId }: { agentId?: string }) {
  const existing = useStore((s) => s.agents.find((a) => a.id === agentId));
  const departments = useStore((s) => s.company.departments);
  const firstDepartment = departments[0]?.id ?? "";
  const defaultProvider = useStore((s) => s.settings.defaultProvider);
  const saveAgent = useStore((s) => s.saveAgent);
  const connectIntegration = useStore((s) => s.connectIntegration);
  const integrations = useStore((s) => s.integrations);
  const { screenToFlowPosition, setCenter, getZoom, fitView, setViewport } = useReactFlow();
  const canvas = useRef<HTMLDivElement>(null);

  const [initial] = useState(() => {
    const kindOf = (toolId: string) => integrations.find((i) => i.id === toolId)?.kind;
    return toFlow(existing ? (existing.workflow ?? defaultWorkflow(existing, kindOf)) : starterWorkflow());
  });
  const [nodes, setNodes, onNodesChangeBase] = useNodesState<StepNode>(initial.nodes);
  const [edges, setEdges, onEdgesChangeBase] = useEdgesState<Edge>(initial.edges);
  const [meta, setMeta] = useState<Meta>(() => ({
    name: existing?.name ?? "",
    description: existing?.description ?? "",
    departmentId: existing?.departmentId ?? firstDepartment,
    enabled: existing?.enabled ?? true,
    provider: existing?.provider ?? defaultProvider,
    approvalPolicy: existing?.approvalPolicy ?? "selected",
    tools: existing?.tools ?? [],
    icon: existing?.icon ?? "file",
    hue: existing?.hue ?? "blue",
  }));
  const [dirty, setDirty] = useState(!existing);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [problems, setProblems] = useState(NO_PROBLEMS);
  const [libraryOpen, setLibraryOpen] = useState(() => window.matchMedia("(min-width: 1024px)").matches);
  // On a wide screen the settings stand beside the canvas until the person hides them.
  const [panelOpen, setPanelOpen] = useState(() => window.matchMedia("(min-width: 1024px)").matches);
  const panel = useRef<HTMLElement>(null);
  /** The menu that is open on the canvas, if one is: its lines are made when it is asked for. */
  const [menu, setMenu] = useState<{ at: Point; label: string; heading?: string; items: MenuItem[] } | null>(null);
  // Shown until the person closes it once, on this computer.
  const [helpOpen, setHelpOpen] = useState(() => window.localStorage.getItem(HELP_KEY) !== "seen");
  /** Where the person asked to go while the agent has unsaved changes. */
  const [leaving, setLeaving] = useState<string | null>(null);
  /** The app the person asked to connect while the agent has unsaved changes. */
  const [connecting, setConnecting] = useState<Integration | null>(null);

  /** What Undo goes back to, oldest first, and what Redo brings again. */
  const [past, setPast] = useState<Moment[]>([]);
  const [future, setFuture] = useState<Moment[]>([]);
  const lastEdit = useRef({ tag: "", at: 0 });

  const selectedNodes = nodes.filter((n) => n.selected);
  const selected = selectedNodes.length === 1 ? selectedNodes[0] : undefined;

  /**
   * Keeps the draft as it is, just before a change, so that the change can be undone. Every change to the
   * workflow or the agent calls it first. Changes of the same thing in quick succession (`tag`: typing in
   * one box, dragging one step) are one change.
   */
  const remember = (tag = "") => {
    const now = Date.now();
    const goesOn = tag !== "" && tag === lastEdit.current.tag && now - lastEdit.current.at < SAME_EDIT_MS;
    lastEdit.current = { tag, at: now };
    if (goesOn) return;
    setPast((earlier) => [...earlier.slice(1 - HISTORY), { nodes, edges, meta }]);
    setFuture([]);
  };

  /** Puts the draft back as it stood. What is selected stays selected, where it still exists. */
  const restore = (to: Moment) => {
    const chosen = new Set(nodes.filter((n) => n.selected).map((n) => n.id));
    setNodes(to.nodes.map((n) => ({ ...n, selected: chosen.has(n.id) })));
    setEdges(to.edges.map((e) => (e.selected ? { ...e, selected: false } : e)));
    setMeta(to.meta);
    setDirty(true);
    lastEdit.current = { tag: "", at: 0 };
  };

  /** One step back, or forward again. A moment that differs from now in nothing is passed over. */
  const travel = (from: Moment[], setFrom: (moments: Moment[]) => void, to: Moment[], setTo: (moments: Moment[]) => void) => {
    const now = { nodes, edges, meta };
    const same = said(now);
    let at = from.length - 1;
    while (at >= 0 && said(from[at]!) === same) at--;
    setFrom(from.slice(0, Math.max(at, 0)));
    if (at < 0) return;
    restore(from[at]!);
    setTo([...to, now]);
  };
  const undo = () => travel(past, setPast, future, setFuture);
  const redo = () => travel(future, setFuture, past, setPast);

  const onNodesChange = (changeset: Parameters<typeof onNodesChangeBase>[0]) => {
    const changes = changeset.toArray();
    // A step that is dragged sends its place many times: that is one move.
    if (changes.some((c) => c.type === "remove")) remember("delete");
    else if (changes.some((c) => c.type === "position")) remember("move");
    onNodesChangeBase(changeset);
    if (changes.some((c) => c.type === "position" || c.type === "remove" || c.type === "add")) setDirty(true);
    if (changes.some((c) => c.type === "select" && c.selected)) setPanelOpen(true);
  };

  const onEdgesChange = (changeset: Parameters<typeof onEdgesChangeBase>[0]) => {
    const changes = changeset.toArray();
    // A step deleted with its lines is one change: the lines and the step come one after the other.
    if (changes.some((c) => c.type === "remove")) remember("delete");
    onEdgesChangeBase(changeset);
    if (changes.some((c) => c.type === "remove" || c.type === "add")) setDirty(true);
  };

  const onConnect = (connection: Connection) => {
    remember();
    setEdges((eds) => addEdge({ ...connection, id: uid("edge") }, eds));
    setDirty(true);
  };

  /** The first look at the workflow: all of it when its cards can still be read at that size, else its start. */
  const framed = useRef(false);
  const frame = () => {
    if (framed.current) return;
    framed.current = true;
    const first = initial.nodes.reduce<StepNode | undefined>((best, n) => (!best || n.position.x < best.position.x ? n : best), undefined);
    const last = initial.nodes.reduce<StepNode | undefined>((best, n) => (!best || n.position.x > best.position.x ? n : best), undefined);
    const room = canvas.current?.clientWidth ?? 0;
    if (!first || !last) return;
    if (room / (last.position.x - first.position.x + NODE_WIDTH + 2 * FRAME_EDGE) >= READABLE) {
      void fitView({ padding: 0.2, maxZoom: 1 });
      return;
    }
    const height = canvas.current?.clientHeight ?? 0;
    void setViewport({ x: FRAME_EDGE - first.position.x * READABLE, y: height / 2 - (first.position.y + 60) * READABLE, zoom: READABLE });
  };

  /** Every line ends in an arrow, so its direction can be seen. One leaving a decision carries the answer's name. */
  const shownEdges = useMemo(
    () =>
      edges.map((e) => {
        const source = nodes.find((n) => n.id === e.source);
        const index = e.sourceHandle?.startsWith("b") ? Number(e.sourceHandle.slice(1)) : -1;
        const label = source?.data.kind === "condition" && index >= 0 ? source.data.branches?.[index] : undefined;
        return { ...e, markerEnd: ARROW, ...(label ? { label } : {}) };
      }),
    [edges, nodes],
  );

  /** How the lines stand, for the cards: the server says the same when the agent is saved, and by then it is late. */
  const facts = useMemo<CanvasFacts>(() => {
    const reached = new Set(edges.filter((e) => e.source !== e.target).map((e) => e.target));
    const left = new Set(edges.map((e) => `${e.source}:${e.sourceHandle ?? ""}`));
    const loose = new Set(nodes.filter((n) => n.data.kind !== "trigger" && !reached.has(n.id)).map((n) => n.id));
    const open = new Set(
      nodes
        .filter((n) => n.data.kind === "condition")
        .flatMap((n) => (n.data.branches ?? []).map((_, i) => `${n.id}:b${i}`))
        .filter((answer) => !left.has(answer)),
    );
    const left_ = new Set(edges.map((e) => e.source));
    const ends = new Set(nodes.filter((n) => !left_.has(n.id)).map((n) => n.id));
    return { problems: problems.byNode, loose, open, ends };
  }, [nodes, edges, problems.byNode]);

  /**
   * Puts a new step on the canvas and selects it. `from` draws the line that leads to it. `before` is a
   * line that left the same place until now: the new step goes into it, and the steps after it move along
   * to make room.
   */
  const insertNode = (node: WorkflowNode, from?: { id: string; handle: string | null }, before?: Edge) => {
    const { id, x, y, ...data } = node;
    const moved = before ? stepsFrom(edges, before.target, from?.id) : new Set<string>();
    remember();
    setNodes((nds) => [
      ...nds.map((n) => ({
        ...n,
        selected: false,
        position: moved.has(n.id) ? { x: n.position.x + STEP_GAP, y: n.position.y } : n.position,
      })),
      { id, type: "step" as const, position: { x, y }, data, selected: true },
    ]);
    if (from) {
      // A decision goes on along its first answer.
      const onward = before
        ? [{ id: uid("edge"), source: id, target: before.target, sourceHandle: data.kind === "condition" ? "b0" : null }]
        : [];
      setEdges((eds) => [
        ...eds.filter((e) => e.id !== before?.id),
        { id: uid("edge"), source: from.id, target: id, sourceHandle: from.handle },
        ...onward,
      ]);
    }
    setDirty(true);
    setPanelOpen(true);
  };

  /**
   * Adds a step after `anchor` and draws the lines: into the line that was there, onto an answer of a
   * decision (`answer`, or the first free one). `mine` says that the person pointed at the anchor, by
   * selecting it or by its plus: only then is a line that was there taken apart to let the step in.
   */
  const addAfter = (kind: StepData["kind"], anchor: StepNode | undefined, mine: boolean, answer?: number) => {
    // The canvas moves to the new step, wherever it was put.
    const add = (node: WorkflowNode, from?: { id: string; handle: string | null }, before?: Edge) => {
      insertNode(node, from, before);
      setCenter(node.x + NODE_WIDTH / 2, node.y + 40, { zoom: getZoom(), duration: 300 });
    };
    if (kind === "trigger") {
      // Nothing comes before a start: it goes to the left of everything, and the person draws its line.
      const first = nodes.reduce<StepNode | undefined>((best, n) => (!best || n.position.x < best.position.x ? n : best), undefined);
      add(makeNode(kind, first ? first.position.x - STEP_GAP : 0, first?.position.y ?? 120));
      return;
    }
    if (!anchor) {
      add(makeNode(kind, 0, 120));
      return;
    }
    const x = anchor.position.x + STEP_GAP;
    const y = anchor.position.y;
    const leaving = edges.filter((e) => e.source === anchor.id);
    if (anchor.data.kind === "condition") {
      const answers = anchor.data.branches ?? [];
      const index = answer ?? answers.findIndex((_, i) => !leaving.some((e) => e.sourceHandle === `b${i}`));
      if (index < 0) {
        add(makeNode(kind, x, y + answers.length * ROW_GAP));
        return;
      }
      const line = leaving.find((e) => e.sourceHandle === `b${index}`);
      const next = nodes.find((n) => n.id === line?.target);
      // An answer that already leads somewhere: the new step takes that step's place, which moves along.
      if (line && next) add(makeNode(kind, next.position.x, next.position.y), { id: anchor.id, handle: `b${index}` }, line);
      else add(makeNode(kind, x, y + index * ROW_GAP), { id: anchor.id, handle: `b${index}` });
    } else if (leaving.length === 0) {
      add(makeNode(kind, x, y), { id: anchor.id, handle: null });
    } else if (mine && leaving.length === 1) {
      add(makeNode(kind, x, y), { id: anchor.id, handle: null }, leaving[0]);
    } else {
      // Lines already leave it in more than one direction, or lead back: the new step goes underneath.
      add(makeNode(kind, x, y + leaving.length * ROW_GAP), mine ? { id: anchor.id, handle: null } : undefined);
    }
  };

  /** A click in the list of steps: after the selected step, or after the last one when none is selected. */
  const addFromLibrary = (kind: StepData["kind"]) => {
    const last = nodes.reduce<StepNode | undefined>((best, n) => (!best || n.position.x > best.position.x ? n : best), undefined);
    addAfter(kind, selected ?? last, Boolean(selected));
  };

  /** A step put into a line: it takes the place of the step the line led to, which moves along. */
  const addInto = (kind: StepData["kind"], lineId: string) => {
    const line = edges.find((e) => e.id === lineId);
    const next = nodes.find((n) => n.id === line?.target);
    if (!line || !next) return;
    insertNode(makeNode(kind, next.position.x, next.position.y), { id: line.source, handle: line.sourceHandle ?? null }, line);
  };

  /** A step put where the person pointed, with no line: they draw it. */
  const addAt = (kind: StepData["kind"], place: Point) => {
    const pos = screenToFlowPosition(place);
    insertNode(makeNode(kind, pos.x - NODE_WIDTH / 2, pos.y - 30));
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    const kind = e.dataTransfer.getData(DRAG_TYPE) as StepData["kind"];
    if (!kind || !(kind in NODE_SPECS)) return;
    addAt(kind, { x: e.clientX, y: e.clientY });
  };

  const patchSelected = (patch: Partial<StepData>) => {
    if (!selected) return;
    remember(`step:${selected.id}:${Object.keys(patch).join()}`);
    setNodes((nds) => nds.map((n) => (n.id === selected.id ? { ...n, data: { ...n.data, ...patch } } : n)));
    setDirty(true);
  };

  /** Drop the branch and its edge, and shift the handles of the branches after it. */
  const removeBranch = (index: number) => {
    if (!selected) return;
    patchSelected({ branches: (selected.data.branches ?? []).filter((_, i) => i !== index) });
    setEdges((eds) =>
      eds
        .filter((e) => !(e.source === selected.id && e.sourceHandle === `b${index}`))
        .map((e) => {
          if (e.source !== selected.id || !e.sourceHandle?.startsWith("b")) return e;
          const i = Number(e.sourceHandle.slice(1));
          return i > index ? { ...e, sourceHandle: `b${i - 1}` } : e;
        }),
    );
  };

  const removeStep = (id: string) => {
    remember();
    setNodes((nds) => nds.filter((n) => n.id !== id));
    setEdges((eds) => eds.filter((e) => e.source !== id && e.target !== id));
    setDirty(true);
  };

  const removeLine = (id: string) => {
    remember();
    setEdges((eds) => eds.filter((e) => e.id !== id));
    setDirty(true);
  };

  const duplicateStep = (id: string) => {
    const step = nodes.find((n) => n.id === id);
    if (!step) return;
    // Under the one it was made from, clear of it however tall that card is.
    const below = step.position.y + (step.measured?.height ?? ROW_GAP) + 32;
    insertNode({ ...structuredClone(step.data), id: uid("node"), x: step.position.x, y: below });
  };

  /** Opens a step's settings, with the cursor in the first of them. */
  const editStep = (id: string) => {
    setNodes((nds) => nds.map((n) => (n.selected === (n.id === id) ? n : { ...n, selected: n.id === id })));
    setPanelOpen(true);
    window.requestAnimationFrame(() => panel.current?.querySelector<HTMLElement>("textarea, input, select")?.focus());
  };

  /** Opens a menu on the canvas, where the person pointed. */
  const ask = (asked: Asked) => setMenu({ at: asked.at, ...menuOf(asked) });

  const cardActions: CardActions = {
    addAfter: (id, answer, at) => ask({ about: "add", at, after: { id, answer } }),
    edit: editStep,
    duplicate: duplicateStep,
    remove: removeStep,
  };

  /** The lines of a menu on the canvas. */
  function menuOf(asked: Asked): { label: string; heading?: string; items: MenuItem[] } {
    if (asked.about === "step") {
      const step = nodes.find((n) => n.id === asked.id);
      const name = step ? step.data.title || NODE_SPECS[step.data.kind].label : "";
      return {
        label: `“${name}”`,
        heading: name,
        items: [
          { label: "Edit", icon: <Pencil />, onSelect: () => editStep(asked.id) },
          ...(step?.data.kind === "handoff" || step?.data.kind === "condition"
            ? []
            : [
                {
                  label: "Add a step after",
                  icon: <Plus />,
                  onSelect: () => ask({ about: "add", at: asked.at, after: { id: asked.id } }),
                },
              ]),
          { label: "Duplicate", icon: <Copy />, onSelect: () => duplicateStep(asked.id) },
          { label: "Delete", icon: <Trash2 />, danger: true, separated: true, onSelect: () => removeStep(asked.id) },
        ],
      };
    }
    if (asked.about === "line") {
      return {
        label: "This line",
        items: [
          { label: "Add a step here", icon: <Plus />, onSelect: () => ask({ about: "add", at: asked.at, into: asked.id }) },
          { label: "Delete line", icon: <Trash2 />, danger: true, separated: true, onSelect: () => removeLine(asked.id) },
        ],
      };
    }
    const hasStart = nodes.some((n) => n.data.kind === "trigger");
    const anchor = nodes.find((n) => n.id === asked.after?.id);
    return {
      label: "Steps to add here",
      heading: anchor ? `After “${anchor.data.title || NODE_SPECS[anchor.data.kind].label}”` : "Add a step here",
      items: NODE_KINDS.filter((kind) => kind !== "trigger" || !hasStart).map((kind) => {
        const Icon = NODE_SPECS[kind].icon;
        return {
          label: NODE_SPECS[kind].label,
          hint: NODE_SPECS[kind].help,
          icon: <Icon />,
          onSelect: () => {
            if (asked.into) addInto(kind, asked.into);
            else if (anchor) addAfter(kind, anchor, true, asked.after?.answer);
            else if (asked.place) addAt(kind, asked.place);
          },
        };
      }),
    };
  }

  const deselectAll = () => setNodes((nds) => nds.map((n) => (n.selected ? { ...n, selected: false } : n)));

  const patchMeta = (patch: Partial<Meta>) => {
    remember(`agent:${Object.keys(patch).join()}`);
    setMeta((m) => ({ ...m, ...patch }));
    if (patch.name !== undefined) setError("");
    setDirty(true);
  };

  /** A step that names an app can use it only when the app is ticked for the agent. */
  const allowApp = (appId: string) => {
    if (!meta.tools.includes(appId)) patchMeta({ tools: [...meta.tools, appId] });
  };

  const closeHelp = () => {
    window.localStorage.setItem(HELP_KEY, "seen");
    setHelpOpen(false);
  };

  // Ctrl or Cmd with Z, and with Shift or Y to go forward. In a box that is typed in, the keys keep their own meaning there.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const key = e.key.toLowerCase();
      if (!(e.metaKey || e.ctrlKey) || e.altKey || (key !== "z" && key !== "y")) return;
      const where = e.target instanceof HTMLElement ? e.target : null;
      if (where?.closest("input, textarea, select, [contenteditable], [role=dialog]")) return;
      e.preventDefault();
      if (key === "y" || e.shiftKey) redo();
      else undo();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const canEdit = useCan("agents.edit");
  /** Saves the agent and says whether it was saved. */
  const save = async (): Promise<boolean> => {
    if (saving) return false;
    if (!meta.name.trim()) {
      setError("Give the agent a name, for example “Returns Agent”.");
      deselectAll();
      setPanelOpen(true);
      return false;
    }
    if (!departments.some((d) => d.id === meta.departmentId)) {
      // The server would only say that a field is missing.
      const what = departments.length
        ? "Choose a department for this agent under Agent settings, More options"
        : "Add a department under Settings, Departments first";
      setProblems({ general: [`${what}: an agent belongs to one.`], byNode: new Map() });
      deselectAll();
      setPanelOpen(true);
      return false;
    }
    const draft: AgentDraft = { ...meta, name: meta.name.trim(), description: meta.description.trim(), workflow: fromFlow(nodes, edges) };
    setSaving(true);
    setProblems(NO_PROBLEMS);
    const saved = await saveAgent(existing?.id ?? null, draft);
    setSaving(false);
    if (saved.ok) {
      setDirty(false);
      if (!existing) navigate(`/agents/${saved.value}`);
      return true;
    }
    // The draft stays as it is. What the server said goes next to what it is about.
    if (saved.error instanceof ApiError && saved.error.problem.field === "name") {
      setError(saved.message);
      deselectAll();
      setPanelOpen(true);
      return false;
    }
    setProblems(problemsOf(saved));
    return false;
  };

  /** The provider's own sign-in page. The person comes back to Settings, which says how it went. */
  const signIn = async (app: Integration) => {
    const address = await connectIntegration(app.id);
    if (address.ok) window.location.assign(address.value);
  };

  /** Connecting leaves this page, so an agent with changes is saved first, and the person is told so. */
  const connectApp = (app: Integration) => {
    if (dirty) setConnecting(app);
    else void signIn(app);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3 sm:px-4">
        <a
          href={href("/agents")}
          onClick={(e) => {
            if (!dirty) return;
            e.preventDefault();
            setLeaving("/agents");
          }}
          className="flex h-8 items-center gap-1.5 rounded-md px-2 text-label font-normal text-ink-2 hover:bg-paper hover:text-ink"
        >
          <ArrowLeft className="size-4" />
          <span className="max-sm:sr-only">Agents</span>
        </a>
        <span aria-hidden="true" className="text-line-2">
          /
        </span>
        <AgentMark agent={meta} size="sm" />
        <h1 className="min-w-0 truncate text-label">{meta.name || "New agent"}</h1>
        {dirty && <span className="shrink-0 rounded bg-warn-soft px-1.5 text-caption text-warn">Unsaved</span>}
        <div className="ms-auto flex items-center gap-2">
          <div className="flex items-center gap-0.5 border-e border-line pe-2">
            <IconButton label="Undo" size="sm" disabled={past.length === 0} onClick={undo}>
              <Undo2 className="size-4" />
            </IconButton>
            <IconButton label="Redo" size="sm" disabled={future.length === 0} onClick={redo}>
              <Redo2 className="size-4" />
            </IconButton>
          </div>
          <Button
            size="sm"
            variant="ghost"
            aria-expanded={helpOpen}
            icon={<CircleQuestionMark className="size-3.5" />}
            onClick={() => (helpOpen ? closeHelp() : setHelpOpen(true))}
          >
            <span className="max-sm:sr-only">How it works</span>
          </Button>
          <Button
            size="sm"
            variant="primary"
            onClick={() => void save()}
            disabled={!dirty || !canEdit || saving}
            title={canEdit ? undefined : "Only admins and owners can change agents"}
          >
            {saving ? "Saving…" : existing ? "Save" : "Create agent"}
          </Button>
        </div>
      </div>

      {problems.general.length > 0 && (
        <ul role="alert" className="shrink-0 space-y-0.5 border-b border-line bg-bad-soft px-4 py-2 text-caption text-bad">
          {problems.general.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}

      {/* On a wide screen the two panels stand beside the canvas, so no step lies under one. On a narrow one they lie over it. */}
      <div className="relative flex min-h-0 flex-1">
        {libraryOpen && (
          <div className="absolute inset-y-3 start-3 z-(--z-sticky) w-64 max-sm:inset-x-3 max-sm:w-auto lg:static lg:z-auto lg:shrink-0 lg:border-e lg:border-line">
            <StepLibrary
              after={selected ? selected.data.title || NODE_SPECS[selected.data.kind].label : undefined}
              hasStart={nodes.some((n) => n.data.kind === "trigger")}
              onAdd={(kind) => {
                addFromLibrary(kind);
                if (!window.matchMedia("(min-width: 640px)").matches) setLibraryOpen(false);
              }}
              onClose={() => setLibraryOpen(false)}
            />
          </div>
        )}

        <div ref={canvas} className="relative min-w-0 flex-1">
          <Canvas value={facts}>
            <Actions value={cardActions}>
              <ReactFlow<StepNode, Edge>
                id="workflow-canvas"
                nodes={nodes}
                edges={shownEdges}
                nodeTypes={NODE_TYPES}
                onNodesChange={onNodesChange}
                onEdgesChange={onEdgesChange}
                onConnect={onConnect}
                onDrop={onDrop}
                onDragOver={(e) => {
                  e.preventDefault();
                  e.dataTransfer.dropEffect = "move";
                }}
                // On a narrow screen the settings lie over the canvas: a click on the canvas puts them away.
                onPaneClick={() => {
                  if (!window.matchMedia("(min-width: 1024px)").matches) setPanelOpen(false);
                }}
                // A click on the step that is selected already brings its settings back, if they were hidden.
                onNodeClick={() => setPanelOpen(true)}
                // A right click, or a two-finger tap: what can be done with the thing under the pointer.
                onNodeContextMenu={(e, node) => {
                  e.preventDefault();
                  // The step is selected too, so that the card and the menu are about the same one.
                  setNodes((nds) => nds.map((n) => (n.selected === (n.id === node.id) ? n : { ...n, selected: n.id === node.id })));
                  ask({ about: "step", at: { x: e.clientX, y: e.clientY }, id: node.id });
                }}
                onEdgeContextMenu={(e, edge) => {
                  e.preventDefault();
                  ask({ about: "line", at: { x: e.clientX, y: e.clientY }, id: edge.id });
                }}
                onPaneContextMenu={(e) => {
                  e.preventDefault();
                  const at = { x: e.clientX, y: e.clientY };
                  ask({ about: "add", at, place: at });
                }}
                defaultEdgeOptions={{ type: "smoothstep" }}
                connectionRadius={36}
                // Scrolling moves the canvas, as it moves any page. Pinching, or Ctrl or Cmd with the wheel, makes it larger.
                panOnScroll
                edgesReconnectable
                onInit={frame}
                minZoom={0.3}
                maxZoom={1.75}
                proOptions={{ hideAttribution: true }}
                deleteKeyCode={["Backspace", "Delete"]}
              >
                <Background variant={BackgroundVariant.Dots} gap={20} size={2} color="#aeb5c1" />
                {/* Clear of the scroll bar along the bottom. */}
                <Controls position="bottom-center" orientation="horizontal" showInteractive={false} style={{ marginBottom: 24 }} />
              </ReactFlow>
            </Actions>
          </Canvas>

          {!libraryOpen && (
            <Button
              className="absolute start-3 top-3 z-(--z-dropdown) shadow-card"
              icon={<Plus className="size-4" />}
              onClick={() => setLibraryOpen(true)}
            >
              Add a step
            </Button>
          )}

          {/* The way to the agent's settings, whenever they are not on screen: hidden, or a step's are shown. */}
          {(!panelOpen || selected) && (
            <Button
              className="absolute end-3 top-3 z-(--z-dropdown) shadow-card"
              icon={<Settings2 className="size-4" />}
              onClick={() => {
                deselectAll();
                setPanelOpen(true);
              }}
            >
              Agent settings
            </Button>
          )}

          <CanvasScroll nodes={nodes} room={canvas} />

          {helpOpen && <HowItWorks onClose={closeHelp} />}
        </div>

        <aside
          ref={panel}
          aria-label={selected ? "Step settings" : "Agent settings"}
          // Hidden, it is not there: the step stays selected, and its Edit brings the settings back.
          hidden={!panelOpen}
          className={cn(
            "plain-scroll absolute inset-y-3 end-3 z-(--z-sticky) w-80 overflow-y-auto rounded-xl border border-line bg-surface shadow-card max-sm:inset-x-3 max-sm:w-auto",
            "lg:static lg:z-auto lg:shrink-0 lg:rounded-none lg:border-y-0 lg:border-e-0 lg:shadow-none xl:w-88",
          )}
        >
          {selected ? (
            <NodePanel
              key={selected.id}
              node={selected}
              allowed={meta.tools}
              onChange={patchSelected}
              onAllow={allowApp}
              onConnect={connectApp}
              onRemoveBranch={removeBranch}
              onDuplicate={() => duplicateStep(selected.id)}
              onDelete={() => removeStep(selected.id)}
              onClose={() => setPanelOpen(false)}
            />
          ) : (
            <AgentPanel meta={meta} error={error} onChange={patchMeta} onConnect={connectApp} onClose={() => setPanelOpen(false)} />
          )}
        </aside>
      </div>

      {menu && <MenuAt key={`${menu.label}:${menu.at.x}:${menu.at.y}`} {...menu} onClose={() => setMenu(null)} />}

      {leaving !== null && (
        <ConfirmDialog
          danger
          title="Leave without saving?"
          body="Your changes to this agent and its workflow will be lost."
          confirmLabel="Discard changes"
          onClose={() => setLeaving(null)}
          onConfirm={() => navigate(leaving)}
        />
      )}

      {connecting && (
        <ConfirmDialog
          title={`Save this agent and connect ${connecting.name}?`}
          body={`Connecting opens the sign-in page of ${connecting.name}, away from this screen. Your changes to this agent are saved first. Afterwards you are in Settings, which says how it went.`}
          confirmLabel="Save and connect"
          onClose={() => setConnecting(null)}
          onConfirm={() => void save().then((saved) => (saved ? signIn(connecting) : undefined))}
        />
      )}
    </div>
  );
}
