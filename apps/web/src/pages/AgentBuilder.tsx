import {
  addEdge,
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { ArrowLeft, ChevronUp, Copy, Ellipsis, PanelLeft, Plus, Settings2, Trash2, X } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useState, type DragEvent, type ReactNode } from "react";
import { AGENT_ICONS, AGENT_ICON_LABEL, AgentMark } from "../components/Badges";
import { ConfirmDialog, EmptyState } from "../components/Common";
import { Button, IconButton } from "../components/ui/Button";
import { Field, Select, Switch, Textarea, TextInput } from "../components/ui/Fields";
import { Menu } from "../components/ui/Menu";
import { ApiError } from "../lib/api";
import { cn, uid } from "../lib/format";
import { href, navigate } from "../lib/route";
import { HUES, POLICY_HELP, POLICY_LABEL, PROVIDER_LABEL } from "../lib/selectors";
import { defaultWorkflow, fieldNote, makeNode, NODE_KINDS, NODE_SPECS, starterWorkflow, type NodeField } from "../lib/workflow";
import { useCan } from "../store/useSession";
import { useStore, type AgentDraft, type Saved } from "../store/useStore";
import type { AgentHue, AgentIconKey, ApprovalPolicy, ModelProvider, Workflow, WorkflowNode } from "../types";

type StepData = Omit<WorkflowNode, "id" | "x" | "y">;
type StepNode = Node<StepData, "step">;
type Meta = Omit<AgentDraft, "workflow">;

const DRAG_TYPE = "application/opsdesk-node";
const NODE_WIDTH = 256;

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

const NodeProblems = createContext<SaveProblems["byNode"]>(NO_PROBLEMS.byNode);

/* ---------- Canvas node ---------- */

function StepCard({ id, data, selected }: NodeProps<StepNode>) {
  const spec = NODE_SPECS[data.kind];
  const Icon = spec.icon;
  const problems = useContext(NodeProblems).get(id);
  return (
    <div
      className={cn(
        "rounded-xl border bg-surface shadow-card transition-[border-color,box-shadow]",
        selected ? "border-accent/70 shadow-[0_0_0_4px_rgb(47_107_237/0.15)]" : problems ? "border-bad" : "border-line hover:border-line-2",
      )}
      style={{ width: NODE_WIDTH }}
    >
      {data.kind !== "trigger" && <Handle type="target" position={Position.Left} />}
      <div className="flex items-center gap-3 p-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-line text-accent">
          <Icon className="size-5" strokeWidth={1.75} />
        </span>
        <span className="min-w-0">
          <span className="block truncate text-[0.9375rem] leading-tight font-semibold text-ink">{data.title || spec.label}</span>
          <span className="block truncate text-caption text-ink-2">
            {spec.label}
            {data.kind === "handoff" && <HandoffTarget agentId={data.config.agent} />}
          </span>
        </span>
      </div>

      {data.kind === "condition" ? (
        <div className="space-y-1.5 px-2.5 pb-2.5">
          {(data.branches ?? []).map((branch, i) => (
            <div key={i} className="relative flex h-8 items-center rounded-md border border-line px-2.5 text-caption text-ink">
              <span className="truncate pe-3">{branch || `Branch ${i + 1}`}</span>
              <Handle type="source" position={Position.Right} id={`b${i}`} />
            </div>
          ))}
        </div>
      ) : (
        <Handle type="source" position={Position.Right} />
      )}

      {data.showOnNode && data.description && (
        <p className="mx-2.5 mb-2.5 line-clamp-4 rounded-lg border border-line px-3 py-2 text-caption text-ink-2">{data.description}</p>
      )}

      {problems && (
        <ul role="alert" className="mx-2.5 mb-2.5 space-y-1 rounded-lg bg-bad-soft px-3 py-2 text-caption text-bad">
          {problems.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function HandoffTarget({ agentId }: { agentId?: string }) {
  const name = useStore((s) => s.agents.find((a) => a.id === agentId)?.name);
  return <> to {name ?? "…"}</>;
}

const NODE_TYPES = { step: StepCard };

/* ---------- Panels ---------- */

function PanelSection({ title, children }: { title: string; children: ReactNode }) {
  const [open, setOpen] = useState(true);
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
      {open && <div className="mt-4 space-y-4">{children}</div>}
    </section>
  );
}

function NodeLibrary({ onAdd, onClose }: { onAdd: (kind: StepData["kind"]) => void; onClose: () => void }) {
  return (
    <aside aria-label="Nodes library" className="flex h-full flex-col rounded-xl border border-line bg-surface shadow-card">
      <div className="flex h-14 shrink-0 items-center justify-between px-4">
        <h2 className="text-heading">Nodes library</h2>
        <IconButton label="Hide nodes library" size="sm" onClick={onClose}>
          <PanelLeft className="size-4" />
        </IconButton>
      </div>
      <p className="px-4 pb-3 text-caption text-ink-2">Drag a node onto the canvas, or click to add it after the selected node.</p>
      <ul className="quiet-scroll min-h-0 flex-1 space-y-2 overflow-y-auto px-3 pb-3">
        {NODE_KINDS.map((kind) => {
          const spec = NODE_SPECS[kind];
          const Icon = spec.icon;
          return (
            <li key={kind}>
              <button
                type="button"
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData(DRAG_TYPE, kind);
                  e.dataTransfer.effectAllowed = "move";
                }}
                onClick={() => onAdd(kind)}
                className="flex w-full cursor-grab items-center gap-3 rounded-xl border border-line bg-surface p-2.5 text-start transition-colors hover:border-line-2 hover:bg-paper active:cursor-grabbing"
              >
                <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-line text-accent">
                  <Icon className="size-5" strokeWidth={1.75} />
                </span>
                <span className="min-w-0">
                  <span className="block text-[0.9375rem] leading-tight font-semibold">{spec.label}</span>
                  <span className="block truncate text-caption text-ink-2">{spec.help}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </aside>
  );
}

interface ConfigFieldProps {
  field: NodeField;
  value: string;
  hint?: string;
  onChange: (v: string) => void;
}

function ConfigField({ field, value, hint, onChange }: ConfigFieldProps) {
  const integrations = useStore((s) => s.integrations);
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
        ) : field.type === "tool" ? (
          <Select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
            <option value="">No tool</option>
            {integrations.map((tool) => (
              <option key={tool.id} value={tool.id}>
                {tool.name}
                {tool.status === "connected" ? "" : tool.status === "attention" ? " (needs attention)" : " (not connected)"}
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

interface NodePanelProps {
  node: StepNode;
  onChange: (patch: Partial<StepData>) => void;
  onRemoveBranch: (index: number) => void;
  onDuplicate: () => void;
  onDelete: () => void;
  onClose: () => void;
}

function NodePanel({ node, onChange, onRemoveBranch, onDuplicate, onDelete, onClose }: NodePanelProps) {
  const { data } = node;
  const spec = NODE_SPECS[data.kind];
  const Icon = spec.icon;
  const branches = data.branches ?? [];

  return (
    <>
      <div className="flex items-center gap-3 px-4 py-3.5">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-line text-accent">
          <Icon className="size-5" strokeWidth={1.75} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-heading">{data.title || spec.label}</p>
          <p className="text-caption text-ink-2">{spec.label}</p>
        </div>
        <Menu
          trigger={(props) => (
            <IconButton label="Node options" size="sm" {...props}>
              <Ellipsis className="size-4" />
            </IconButton>
          )}
          items={[
            { label: "Duplicate", icon: <Copy />, onSelect: onDuplicate },
            { label: "Delete node", icon: <Trash2 />, onSelect: onDelete },
          ]}
        />
        <IconButton label="Close panel" size="sm" className="lg:hidden" onClick={onClose}>
          <X className="size-4" />
        </IconButton>
      </div>

      <PanelSection title="General information">
        <Field label="Title">
          {(id) => <TextInput id={id} value={data.title} onChange={(e) => onChange({ title: e.target.value })} />}
        </Field>
        <Field label="Description">
          {(id) => (
            <Textarea
              id={id}
              value={data.description}
              placeholder="Type your description here…"
              onChange={(e) => onChange({ description: e.target.value })}
            />
          )}
        </Field>
      </PanelSection>

      <PanelSection title={`${spec.label} settings`}>
        {spec.fields.map((field) => {
          const { hint, ...named } = fieldNote(data.kind, field.key, data.config);
          return (
            <ConfigField
              key={field.key}
              field={{ ...field, ...named }}
              value={data.config[field.key] ?? ""}
              hint={hint}
              onChange={(v) => onChange({ config: { ...data.config, [field.key]: v } })}
            />
          );
        })}

        {data.kind === "condition" && (
          <div>
            <p className="mb-1.5 text-label">Branches</p>
            <ul className="space-y-2">
              {branches.map((branch, i) => (
                <li key={i} className="flex items-center gap-1.5">
                  <TextInput
                    aria-label={`Branch ${i + 1}`}
                    value={branch}
                    onChange={(e) => onChange({ branches: branches.map((b, j) => (j === i ? e.target.value : b)) })}
                  />
                  <IconButton
                    label={`Remove branch ${branch || i + 1}`}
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
              Add branch
            </Button>
          </div>
        )}
      </PanelSection>

      <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-4">
        <span className="text-label font-normal text-ink-2">Show description on node</span>
        <Switch checked={Boolean(data.showOnNode)} onChange={(showOnNode) => onChange({ showOnNode })} label="Show description on node" />
      </div>
    </>
  );
}

function AgentPanel({
  meta,
  onChange,
  error,
  onClose,
}: {
  meta: Meta;
  onChange: (patch: Partial<Meta>) => void;
  error: string;
  onClose: () => void;
}) {
  const departments = useStore((s) => s.company.departments);
  const integrations = useStore((s) => s.integrations);
  const enabledProviders = useStore((s) => s.settings.enabledProviders);

  return (
    <>
      <div className="flex items-center gap-3 px-4 py-3.5">
        <AgentMark agent={meta} size="lg" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-heading">{meta.name || "New agent"}</p>
          <p className="text-caption text-ink-2">Agent settings</p>
        </div>
        <IconButton label="Close panel" size="sm" className="lg:hidden" onClick={onClose}>
          <X className="size-4" />
        </IconButton>
      </div>

      <PanelSection title="General information">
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
        <Field label="Description">
          {(id) => (
            <Textarea
              id={id}
              value={meta.description}
              placeholder="What does this agent do?"
              onChange={(e) => onChange({ description: e.target.value })}
            />
          )}
        </Field>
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
                {!departments.some((d) => d.id === meta.departmentId) && <option value="">Choose a department</option>}
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </Select>
            )
          }
        </Field>
      </PanelSection>

      <PanelSection title="Behaviour">
        <Field label="AI provider">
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
        <fieldset>
          <legend className="mb-1 text-label">Tools it can use</legend>
          {integrations.map((tool) => {
            const checked = meta.tools.includes(tool.id);
            return (
              <label key={tool.id} className="flex cursor-pointer items-center gap-2.5 py-1.5">
                <input
                  type="checkbox"
                  className="size-4 accent-(--color-accent)"
                  checked={checked}
                  onChange={() => onChange({ tools: checked ? meta.tools.filter((t) => t !== tool.id) : [...meta.tools, tool.id] })}
                />
                <span className="flex-1 text-label font-normal">{tool.name}</span>
                {tool.status !== "connected" && (
                  <span className="text-caption text-ink-3">{tool.status === "attention" ? "Needs attention" : "Not connected"}</span>
                )}
              </label>
            );
          })}
        </fieldset>
      </PanelSection>

      <PanelSection title="Appearance">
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
        <div className="flex flex-wrap gap-2.5 ps-1.5" role="radiogroup" aria-label="Colour">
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
      </PanelSection>

      <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-4">
        <span className="text-label font-normal text-ink-2">Show on the board</span>
        <Switch checked={meta.enabled} onChange={(enabled) => onChange({ enabled })} label="Agent enabled" />
      </div>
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
  const integrations = useStore((s) => s.integrations);
  const { screenToFlowPosition, setCenter, getZoom } = useReactFlow();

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
  const [panelOpen, setPanelOpen] = useState(false);
  const [leaving, setLeaving] = useState(false);

  const selectedNodes = nodes.filter((n) => n.selected);
  const selected = selectedNodes.length === 1 ? selectedNodes[0] : undefined;

  const onNodesChange = useCallback(
    (changeset: Parameters<typeof onNodesChangeBase>[0]) => {
      const changes = changeset.toArray();
      onNodesChangeBase(changeset);
      if (changes.some((c) => c.type === "position" || c.type === "remove" || c.type === "add")) setDirty(true);
      if (changes.some((c) => c.type === "select" && c.selected)) setPanelOpen(true);
    },
    [onNodesChangeBase],
  );

  const onEdgesChange = useCallback(
    (changeset: Parameters<typeof onEdgesChangeBase>[0]) => {
      const changes = changeset.toArray();
      onEdgesChangeBase(changeset);
      if (changes.some((c) => c.type === "remove" || c.type === "add")) setDirty(true);
    },
    [onEdgesChangeBase],
  );

  const onConnect = useCallback(
    (connection: Connection) => {
      setEdges((eds) => addEdge({ ...connection, id: uid("edge") }, eds));
      setDirty(true);
    },
    [setEdges],
  );

  /** Edges leaving a condition carry the branch name as a label. */
  const shownEdges = useMemo(
    () =>
      edges.map((e) => {
        const source = nodes.find((n) => n.id === e.source);
        const index = e.sourceHandle?.startsWith("b") ? Number(e.sourceHandle.slice(1)) : -1;
        const label = source?.data.kind === "condition" && index >= 0 ? source.data.branches?.[index] : undefined;
        return label ? { ...e, label } : e;
      }),
    [edges, nodes],
  );

  const insertNode = (node: WorkflowNode, connectFrom?: StepNode) => {
    const { id, x, y, ...data } = node;
    setNodes((nds) => [
      ...nds.map((n) => ({ ...n, selected: false })),
      { id, type: "step" as const, position: { x, y }, data, selected: true },
    ]);
    if (connectFrom && connectFrom.data.kind !== "condition") {
      setEdges((eds) => [...eds, { id: uid("edge"), source: connectFrom.id, target: id, sourceHandle: null }]);
    }
    setDirty(true);
    setPanelOpen(true);
  };

  /** Click in the library: place the node after the selected one (and wire it), or after the right-most node. */
  const addFromLibrary = (kind: StepData["kind"]) => {
    const anchor =
      selected ?? nodes.reduce<StepNode | undefined>((best, n) => (!best || n.position.x > best.position.x ? n : best), undefined);
    const x = anchor ? anchor.position.x + NODE_WIDTH + 64 : 0;
    const y = anchor ? anchor.position.y : 120;
    insertNode(makeNode(kind, x, y), selected);
    setCenter(x + NODE_WIDTH / 2, y + 40, { zoom: getZoom(), duration: 300 });
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    const kind = e.dataTransfer.getData(DRAG_TYPE) as StepData["kind"];
    if (!kind || !(kind in NODE_SPECS)) return;
    const pos = screenToFlowPosition({ x: e.clientX, y: e.clientY });
    insertNode(makeNode(kind, pos.x - NODE_WIDTH / 2, pos.y - 30));
  };

  const patchSelected = (patch: Partial<StepData>) => {
    if (!selected) return;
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

  const deleteSelected = () => {
    if (!selected) return;
    setNodes((nds) => nds.filter((n) => n.id !== selected.id));
    setEdges((eds) => eds.filter((e) => e.source !== selected.id && e.target !== selected.id));
    setDirty(true);
  };

  const duplicateSelected = () => {
    if (!selected) return;
    insertNode({ ...structuredClone(selected.data), id: uid("node"), x: selected.position.x + 40, y: selected.position.y + 120 });
  };

  const deselectAll = () => setNodes((nds) => nds.map((n) => (n.selected ? { ...n, selected: false } : n)));

  const canEdit = useCan("agents.edit");
  const save = async () => {
    if (saving) return;
    if (!meta.name.trim()) {
      setError("Give the agent a name, for example “Returns Agent”.");
      deselectAll();
      setPanelOpen(true);
      return;
    }
    if (!departments.some((d) => d.id === meta.departmentId)) {
      // The server would only say that a field is missing.
      const what = departments.length ? "Choose a department for this agent" : "Add a department under Settings, Departments first";
      setProblems({ general: [`${what}: an agent belongs to one.`], byNode: new Map() });
      deselectAll();
      setPanelOpen(true);
      return;
    }
    const draft: AgentDraft = { ...meta, name: meta.name.trim(), description: meta.description.trim(), workflow: fromFlow(nodes, edges) };
    setSaving(true);
    setProblems(NO_PROBLEMS);
    const saved = await saveAgent(existing?.id ?? null, draft);
    setSaving(false);
    if (saved.ok) {
      setDirty(false);
      if (!existing) navigate(`/agents/${saved.value}`);
      return;
    }
    // The draft stays as it is. What the server said goes next to what it is about.
    if (saved.error instanceof ApiError && saved.error.problem.field === "name") {
      setError(saved.message);
      deselectAll();
      setPanelOpen(true);
      return;
    }
    setProblems(problemsOf(saved));
  };

  const showPanel = panelOpen || Boolean(selected);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3 sm:px-4">
        <a
          href={href("/agents")}
          onClick={(e) => {
            if (!dirty) return;
            e.preventDefault();
            setLeaving(true);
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
          <Button
            size="sm"
            variant="ghost"
            icon={<Settings2 className="size-3.5" />}
            onClick={() => {
              deselectAll();
              setPanelOpen(true);
            }}
          >
            <span className="max-sm:sr-only">Agent settings</span>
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

      <div className="relative min-h-0 flex-1">
        <NodeProblems value={problems.byNode}>
          <ReactFlow<StepNode, Edge>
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
            onPaneClick={() => setPanelOpen(false)}
            defaultEdgeOptions={{ type: "smoothstep" }}
            edgesReconnectable
            fitView
            fitViewOptions={{ padding: 0.3, maxZoom: 1 }}
            minZoom={0.3}
            maxZoom={1.75}
            proOptions={{ hideAttribution: true }}
            deleteKeyCode={["Backspace", "Delete"]}
          >
            <Background variant={BackgroundVariant.Dots} gap={20} size={1.25} color="#cdd2da" />
            <Controls position="bottom-center" orientation="horizontal" showInteractive={false} />
          </ReactFlow>
        </NodeProblems>

        {libraryOpen ? (
          <div className="absolute inset-y-3 start-3 z-(--z-sticky) w-64 max-sm:inset-x-3 max-sm:w-auto">
            <NodeLibrary
              onAdd={(kind) => {
                addFromLibrary(kind);
                if (!window.matchMedia("(min-width: 640px)").matches) setLibraryOpen(false);
              }}
              onClose={() => setLibraryOpen(false)}
            />
          </div>
        ) : (
          <Button
            className="absolute start-3 top-3 z-(--z-sticky) shadow-card"
            icon={<Plus className="size-4" />}
            onClick={() => setLibraryOpen(true)}
          >
            Add node
          </Button>
        )}

        <aside
          aria-label={selected ? "Node settings" : "Agent settings"}
          className={cn(
            "quiet-scroll absolute inset-y-3 end-3 z-(--z-sticky) w-80 overflow-y-auto rounded-xl border border-line bg-surface shadow-card max-sm:inset-x-3 max-sm:w-auto",
            !showPanel && "max-lg:hidden",
          )}
        >
          {selected ? (
            <NodePanel
              key={selected.id}
              node={selected}
              onChange={patchSelected}
              onRemoveBranch={removeBranch}
              onDuplicate={duplicateSelected}
              onDelete={deleteSelected}
              onClose={() => {
                deselectAll();
                setPanelOpen(false);
              }}
            />
          ) : (
            <AgentPanel
              meta={meta}
              error={error}
              onClose={() => setPanelOpen(false)}
              onChange={(patch) => {
                setMeta((m) => ({ ...m, ...patch }));
                if (patch.name !== undefined) setError("");
                setDirty(true);
              }}
            />
          )}
        </aside>
      </div>

      {leaving && (
        <ConfirmDialog
          danger
          title="Leave without saving?"
          body="Your changes to this agent and its workflow will be lost."
          confirmLabel="Discard changes"
          onClose={() => setLeaving(false)}
          onConfirm={() => navigate("/agents")}
        />
      )}
    </div>
  );
}
