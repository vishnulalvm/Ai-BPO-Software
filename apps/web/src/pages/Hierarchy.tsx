import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { ChevronDown, Ellipsis, MessageSquare, Network, Pencil, Plus, Power, Sparkles, UserMinus, UserPlus } from "lucide-react";
import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import { saveHierarchy } from "../api/writes";
import { AgentMark } from "../components/Badges";
import { EmptyState } from "../components/Common";
import { Button, IconButton } from "../components/ui/Button";
import { Field, SearchInput, Select, Textarea, TextInput } from "../components/ui/Fields";
import { Menu, MenuAt, type MenuItem } from "../components/ui/Menu";
import { Modal } from "../components/ui/Overlay";
import { client, errorMessage, unwrap } from "../lib/api";
import { cn, pluralize } from "../lib/format";
import {
  addNew,
  canMove,
  CARD,
  isLoose,
  layout,
  LEVEL_GROUP,
  LEVEL_LABEL,
  LEVELS,
  levelsFor,
  mostCovered,
  move,
  placesOf,
  reportsOf,
  sameChart,
  setLevel,
  takeOut,
  type NewAgent,
  type Place,
} from "../lib/hierarchy";
import { navigate } from "../lib/route";
import { agentStatus, AGENT_STATUS_LABEL } from "../lib/selectors";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Agent, AgentLevel } from "../types";
import { AgentsHeader } from "./AgentsHeader";

/** What a card needs besides its own place. */
interface Chart {
  places: Place[];
  agentOf: (key: string) => Agent | undefined;
  nameOf: (key: string) => string;
  departmentOf: (place: Place) => string;
  statusOf: (key: string) => string;
  canEdit: boolean;
  /** There are changes that are not saved: nothing leads away from the page meanwhile. */
  dirty: boolean;
  /** The card the one that is dragged would be put under. */
  target: string | null;
  found: string | null;
  onAdd: (key: string, at: { x: number; y: number }) => void;
  onPlace: (key: string) => void;
  onTakeOut: (key: string) => void;
}

const ChartContext = createContext<Chart | null>(null);

type CardNode = Node<{ place: Place }, "agent">;

/** A new agent has no colour yet: it gets one when it is created. */
const NEW_LOOK = { icon: "users", hue: "slate" } as const;

function AgentCard({ data: { place } }: NodeProps<CardNode>) {
  const chart = useContext(ChartContext);
  const openAgentChat = useStore((s) => s.openAgentChat);
  const canChat = useCan("chat.use");
  if (!chart) return null;
  const agent = chart.agentOf(place.key);
  const name = chart.nameOf(place.key);
  const loose = isLoose(chart.places, place);
  const reports = reportsOf(chart.places, place.key).length;
  const items: MenuItem[] = [
    ...(chart.canEdit
      ? [
          { label: "Change its place", icon: <Network />, hint: "Level, and whom it reports to", onSelect: () => chart.onPlace(place.key) },
          ...(place.newAgent
            ? [{ label: "Remove", icon: <UserMinus />, danger: true, onSelect: () => chart.onTakeOut(place.key) }]
            : loose
              ? []
              : [{ label: "Take out of the hierarchy", icon: <UserMinus />, onSelect: () => chart.onTakeOut(place.key) }]),
        ]
      : []),
  ];
  return (
    <div
      role="group"
      aria-label={`${name}, ${LEVEL_LABEL[place.level]}`}
      style={{ width: CARD.width, height: CARD.height }}
      className={cn(
        "relative flex flex-col rounded-2xl border bg-surface shadow-card transition-[border-color,box-shadow]",
        place.newAgent || loose ? "border-dashed border-line-2" : "border-line",
        chart.target === place.key && "border-accent ring-4 ring-accent/15",
        chart.found === place.key && "border-accent",
        agent && !agent.enabled && "opacity-60",
      )}
    >
      <Handle type="target" position={Position.Top} isConnectable={false} className="opacity-0" />
      <div className="flex min-w-0 flex-1 items-center gap-2.5 px-3">
        <AgentMark agent={agent ?? NEW_LOOK} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-label text-ink" title={name}>
            {name}
          </p>
          <p className="truncate text-caption text-ink-2">
            {loose ? "Works alone" : LEVEL_LABEL[place.level]} · {chart.departmentOf(place)}
          </p>
        </div>
      </div>
      <div className="flex h-9 items-center gap-0.5 border-t border-line px-2 text-caption text-ink-2">
        <span className="min-w-0 flex-1 truncate px-1">
          {place.newAgent ? "New, created when you save" : chart.statusOf(place.key)}
          {!place.newAgent && reports > 0 && ` · ${pluralize(reports, "report")}`}
        </span>
        {agent && !chart.dirty && (
          <>
            {canChat && agent.enabled && (
              <IconButton label={`Chat with ${name}`} size="sm" className="nodrag" onClick={() => openAgentChat(agent.id)}>
                <MessageSquare className="size-3.5" />
              </IconButton>
            )}
            <IconButton label={`Open ${name}`} size="sm" className="nodrag" onClick={() => navigate(`/agents/${agent.id}`)}>
              <Pencil className="size-3.5" />
            </IconButton>
          </>
        )}
        {items.length > 0 && <CardMenu name={name} items={items} />}
      </div>
      {chart.canEdit && !loose && place.level !== "agent" && (
        <button
          type="button"
          aria-label={`Add an agent under ${name}`}
          title={`Add an agent under ${name}`}
          onClick={(e) => {
            const box = e.currentTarget.getBoundingClientRect();
            chart.onAdd(place.key, { x: box.left, y: box.bottom + 4 });
          }}
          className="nodrag absolute -bottom-3 left-1/2 z-1 flex size-6 -translate-x-1/2 items-center justify-center rounded-md bg-ink text-white transition-colors hover:bg-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          <Plus className="size-3.5" strokeWidth={2.5} />
        </button>
      )}
      <Handle type="source" position={Position.Bottom} isConnectable={false} className="opacity-0" />
    </div>
  );
}

/** The card's own menu, drawn at the end of the page: the canvas would clip one that opens inside it. */
function CardMenu({ name, items }: { name: string; items: MenuItem[] }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  return (
    <>
      <IconButton
        label={`${name}: place in the hierarchy`}
        size="sm"
        className="nodrag"
        aria-haspopup="menu"
        aria-expanded={at !== null}
        onClick={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          setAt({ x: box.left, y: box.bottom + 4 });
        }}
      >
        <Ellipsis className="size-3.5" />
      </IconButton>
      {at && <MenuAt at={at} items={items} label={`Place of ${name}`} onClose={() => setAt(null)} />}
    </>
  );
}

const NODE_TYPES = { agent: AgentCard };

/** The whole chart, with room around it. */
const WHOLE = { padding: "48px", maxZoom: 1 } as const;

/** The list beside the chart: everyone by level, to find an agent in a large chart. */
function People({ chart, onFind }: { chart: Chart; onFind: (key: string) => void }) {
  const [words, setWords] = useState("");
  const [closed, setClosed] = useState<string[]>([]);
  const { places } = chart;
  const fits = (place: Place) => chart.nameOf(place.key).toLowerCase().includes(words.trim().toLowerCase());
  const groups = [
    ...LEVELS.map((level) => ({
      id: level as string,
      title: LEVEL_GROUP[level],
      members: places.filter((place) => place.level === level && !isLoose(places, place)),
    })),
    { id: "loose", title: "Works alone", members: places.filter((place) => isLoose(places, place)) },
  ].map((group) => ({ ...group, members: group.members.filter(fits) }));
  const some = groups.some((group) => group.members.length > 0);

  return (
    <aside aria-label="Agents by level" className="hidden w-64 shrink-0 flex-col border-e border-line bg-surface lg:flex">
      <div className="p-3">
        <SearchInput value={words} onChange={setWords} placeholder="Search agents" label="Search agents" />
      </div>
      <div className="quiet-scroll min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {!some && <p className="px-2 text-caption text-ink-2">No agent has this name.</p>}
        {groups
          .filter((group) => group.members.length > 0)
          .map((group) => {
            const open = !closed.includes(group.id);
            return (
              <section key={group.id} className="mb-3">
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => setClosed(open ? [...closed, group.id] : closed.filter((id) => id !== group.id))}
                  className="flex h-8 w-full items-center gap-1.5 rounded-md px-2 text-caption font-medium text-ink-2 hover:bg-paper-2"
                >
                  <ChevronDown className={cn("size-3.5 transition-transform", !open && "-rotate-90")} aria-hidden="true" />
                  <span className="flex-1 text-start">{group.title}</span>
                  <span className="tnum">{group.members.length}</span>
                </button>
                {open && (
                  <ul>
                    {group.members.map((place) => (
                      <li key={place.key}>
                        <button
                          type="button"
                          onClick={() => onFind(place.key)}
                          className={cn(
                            "flex h-9 w-full items-center gap-2 rounded-md ps-4 pe-2 text-start text-label hover:bg-paper-2",
                            chart.found === place.key && "bg-accent-soft",
                          )}
                        >
                          <AgentMark agent={chart.agentOf(place.key) ?? NEW_LOOK} size="sm" />
                          <span className="truncate">{chart.nameOf(place.key)}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            );
          })}
      </div>
    </aside>
  );
}

const MEANS: Record<AgentLevel, string> = {
  manager: "Splits tasks among leads and agents, and checks their reports. Reports to nobody.",
  lead: "Splits tasks among its agents, and checks their reports.",
  agent: "Does the work, and reports to its lead or manager.",
};

/** Where an agent stands, by choosing instead of dragging. */
function PlaceDialog({
  chart,
  placeKey,
  onSave,
  onClose,
}: {
  chart: Chart;
  placeKey: string;
  onSave: (places: Place[]) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState(chart.places);
  const place = draft.find((p) => p.key === placeKey);
  if (!place) return null;
  const alone = draft.map((p) => (p.key === placeKey ? { ...p, bossKey: null } : p));
  return (
    <Modal
      title={`Place of ${chart.nameOf(placeKey)}`}
      onClose={onClose}
      width="sm"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            onClick={() => {
              onSave(draft);
              onClose();
            }}
          >
            Done
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Reports to">
          {(id) => (
            <Select id={id} value={place.bossKey ?? ""} onChange={(e) => setDraft(move(alone, placeKey, e.target.value || null))}>
              <option value="">Nobody</option>
              {draft
                .filter((other) => canMove(alone, placeKey, other.key))
                .map((other) => (
                  <option key={other.key} value={other.key}>
                    {chart.nameOf(other.key)}
                  </option>
                ))}
            </Select>
          )}
        </Field>
        <Field label="Level" hint={MEANS[place.level]}>
          {(id) => (
            <Select id={id} value={place.level} onChange={(e) => setDraft(setLevel(draft, placeKey, e.target.value as AgentLevel))}>
              {levelsFor(draft, placeKey).map((level) => (
                <option key={level} value={level}>
                  {LEVEL_LABEL[level]}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </div>
    </Modal>
  );
}

function NewAgentDialog({
  boss,
  taken,
  onAdd,
  onClose,
}: {
  /** The name of the agent it will report to. */
  boss: string;
  taken: string[];
  onAdd: (agent: NewAgent) => void;
  onClose: () => void;
}) {
  const departments = useStore((s) => s.company.departments);
  const [name, setName] = useState("");
  const [departmentId, setDepartment] = useState(departments[0]?.id ?? "");
  const [description, setDescription] = useState("");
  const [error, setError] = useState("");
  const add = () => {
    if (name.trim().length < 2) return setError("Give the agent a name of at least 2 characters.");
    if (taken.includes(name.trim().toLowerCase())) return setError(`Another agent is already called ${name.trim()}.`);
    onAdd({ name: name.trim(), departmentId, description: description.trim() });
    onClose();
  };
  return (
    <Modal
      title="New agent"
      description={`It reports to ${boss}. It is created when you save the hierarchy.`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={add}>
            Add to the chart
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Name">
          {(id) => <TextInput id={id} data-autofocus value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label="Department">
          {(id) => (
            <Select id={id} value={departmentId} onChange={(e) => setDepartment(e.target.value)}>
              {departments.map((department) => (
                <option key={department.id} value={department.id}>
                  {department.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="What it does" hint="Its lead reads this to decide which work to give it.">
          {(id) => <Textarea id={id} rows={4} value={description} maxLength={1000} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        {error && (
          <p role="alert" className="text-caption text-bad">
            {error}
          </p>
        )}
      </div>
    </Modal>
  );
}

function Canvas({
  chart,
  onMove,
  onTarget,
}: {
  chart: Chart;
  onMove: (key: string, boss: string) => void;
  onTarget: (key: string | null) => void;
}) {
  const { getIntersectingNodes, setCenter, fitView } = useReactFlow<CardNode>();
  const [dragged, setDragged] = useState<{ key: string; x: number; y: number } | null>(null);
  const { places, found } = chart;
  const { spots, looseY } = useMemo(() => layout(places), [places]);

  const nodes = spots.map(({ key, x, y }): CardNode => {
    const size = { width: CARD.width, height: CARD.height };
    return {
      id: key,
      type: "agent",
      position: dragged?.key === key ? { x: dragged.x, y: dragged.y } : { x, y },
      zIndex: dragged?.key === key ? 10 : 0,
      data: { place: places.find((place) => place.key === key)! },
      ...size,
      // The cards have one size, so the lines are drawn without measuring them first.
      measured: size,
      handles: [
        { type: "target", position: Position.Top, x: CARD.width / 2, y: 0, width: 1, height: 1 },
        { type: "source", position: Position.Bottom, x: CARD.width / 2, y: CARD.height, width: 1, height: 1 },
      ],
    };
  });
  const edges = places
    .filter((place) => place.bossKey !== null)
    .map(
      (place): Edge =>
        ({
          id: `${place.bossKey}-${place.key}`,
          source: place.bossKey!,
          target: place.key,
          type: "smoothstep",
          pathOptions: { borderRadius: 14 },
          style: { stroke: "var(--color-line-2)", strokeWidth: 1.5 },
        }) as Edge,
    );

  /** The card under the one that is dragged, when it can go there. */
  const under = (node: CardNode) => {
    const boss = mostCovered(
      node.position,
      getIntersectingNodes(node).map((other) => ({ key: other.id, ...other.position })),
    );
    return boss && canMove(places, node.id, boss) ? boss : null;
  };

  // An agent that was looked for in the list is brought to the middle.
  useEffect(() => {
    const spot = found ? spots.find((s) => s.key === found) : undefined;
    if (spot) void setCenter(spot.x + CARD.width / 2, spot.y + CARD.height / 2, { zoom: 1, duration: 300 });
    // Only when someone is looked for, not when the chart changes under them.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [found]);

  // The whole chart again when agents were added or removed. The canvas shows all of it by itself at first.
  const shown = useRef(places.length);
  useEffect(() => {
    if (shown.current === places.length) return;
    shown.current = places.length;
    void fitView({ ...WHOLE, duration: 200 });
  }, [places.length, fitView]);

  return (
    <ReactFlow<CardNode, Edge>
      id="hierarchy-canvas"
      nodes={nodes}
      edges={edges}
      nodeTypes={NODE_TYPES}
      nodesDraggable={chart.canEdit}
      nodesConnectable={false}
      nodesFocusable={false}
      edgesFocusable={false}
      elementsSelectable={false}
      nodeDragThreshold={6}
      onNodeDrag={(_, node) => {
        setDragged({ key: node.id, ...node.position });
        onTarget(under(node));
      }}
      onNodeDragStop={(_, node) => {
        const boss = under(node);
        setDragged(null);
        onTarget(null);
        if (boss) onMove(node.id, boss);
      }}
      panOnScroll
      fitView
      fitViewOptions={WHOLE}
      minZoom={0.3}
      maxZoom={1.5}
      deleteKeyCode={null}
      proOptions={{ hideAttribution: true }}
      aria-label={looseY === null ? "Agent hierarchy" : "Agent hierarchy, with the agents that work alone below it"}
    >
      <Background variant={BackgroundVariant.Dots} gap={20} size={1.5} color="#d6dae1" />
      <Controls position="bottom-left" orientation="horizontal" showInteractive={false} />
    </ReactFlow>
  );
}

/** The chart Opsdesk suggests. Nothing is saved by asking for it. */
async function readSuggestion(): Promise<Place[]> {
  const { places } = await unwrap(client.GET("/api/v1/hierarchy/suggestion"));
  const versions = new Map(useStore.getState().agents.map((agent) => [agent.id, agent.version]));
  return places.map((place) => ({
    key: place.key,
    level: place.level,
    bossKey: place.managerKey,
    version: versions.get(place.key),
    newAgent: place.newAgent ?? undefined,
  }));
}

/** What a chart that is not saved yet was made from. */
interface Draft {
  /** The chart as it was when the person began: a save is refused when an agent changed since. */
  places: Place[];
  suggested: boolean;
}

/**
 * Who reports to whom: the chart as it is saved, or as a person is arranging it. While the hierarchy is off
 * the page begins with what was saved before, or with what Opsdesk suggests. Nothing exists until it is saved.
 */
export function Hierarchy() {
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const departments = useStore((s) => s.company.departments);
  const on = useStore((s) => s.settings.hierarchy);
  const toast = useStore((s) => s.toast);
  const reloadCompany = useStore((s) => s.reload);
  const askInChat = useStore((s) => s.openAssistantChat);
  const canEdit = useCan("agents.edit");
  const canChat = useCan("chat.use");
  const saved = useMemo(() => placesOf(agents), [agents]);
  const arranged = saved.some((place) => place.bossKey !== null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState<string | null>(null);
  const [found, setFound] = useState<string | null>(null);
  const [adding, setAdding] = useState<{ key: string; at: { x: number; y: number } } | null>(null);
  const [creating, setCreating] = useState<string | null>(null);
  const [placing, setPlacing] = useState<string | null>(null);

  const take = (places: Place[]) => {
    setError("");
    setDraft({ suggested: true, places });
  };
  const suggest = () =>
    readSuggestion().then(take, (failure: unknown) => {
      setError(errorMessage(failure));
    });

  // Set up for the first time: there is no chart to begin with, so Opsdesk suggests one.
  const first = canEdit && !on && !arranged && agents.length > 0;
  useEffect(() => {
    if (!first) return;
    let gone = false;
    readSuggestion().then(
      (places) => {
        if (!gone) setDraft({ suggested: true, places });
      },
      (failure: unknown) => {
        if (!gone) setError(errorMessage(failure));
      },
    );
    return () => {
      gone = true;
    };
  }, [first]);

  if (!on && !canEdit) {
    return (
      <div className="px-4 py-6">
        <EmptyState title="The agent hierarchy is switched off" body="An admin or owner can set it up here." />
      </div>
    );
  }

  const places = draft?.places ?? saved;
  const dirty = draft !== null && !sameChart(draft.places, saved);
  const news = places.filter((place) => place.newAgent).length;
  const nobody = !places.some((place) => place.bossKey !== null);
  const byId = new Map(agents.map((agent) => [agent.id, agent]));
  const change = (next: Place[]) => {
    setError("");
    setDraft({ places: next, suggested: draft?.suggested ?? false });
  };
  const nameOf = (key: string) => byId.get(key)?.name ?? places.find((place) => place.key === key)?.newAgent?.name ?? "Agent";

  const chart: Chart = {
    places,
    agentOf: (key) => byId.get(key),
    nameOf,
    departmentOf: (place) => {
      const id = place.newAgent?.departmentId ?? byId.get(place.key)?.departmentId;
      return departments.find((department) => department.id === id)?.name ?? "No department";
    },
    statusOf: (key) => {
      const agent = byId.get(key);
      return agent ? AGENT_STATUS_LABEL[agentStatus(agent, tasks)] : "";
    },
    canEdit,
    dirty: dirty || !on,
    target,
    found,
    onAdd: (key, at) => setAdding({ key, at }),
    onPlace: setPlacing,
    onTakeOut: (key) => change(takeOut(places, key)),
  };

  const send = async (turnOn: boolean) => {
    setBusy(true);
    setError("");
    try {
      await saveHierarchy({
        on: turnOn,
        places: turnOn
          ? places.map(({ key, level, bossKey, version, newAgent }) => ({
              key,
              level,
              managerKey: bossKey,
              version: version ?? null,
              newAgent: newAgent ?? null,
            }))
          : null,
      });
      toast(turnOn ? (on ? "Hierarchy saved" : "Hierarchy switched on") : "Hierarchy switched off");
      setDraft(null);
      if (!turnOn) navigate("/agents");
      reloadCompany();
    } catch (failure) {
      setError(errorMessage(failure));
    }
    setBusy(false);
  };

  const cancel = () => {
    setDraft(null);
    setError("");
    if (!on) navigate("/agents");
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="border-b border-line bg-surface px-4 py-4 sm:px-6">
        <AgentsHeader
          view="hierarchy"
          summary={
            on
              ? "Leads and managers split a task among the agents below them, check the reports and give you one result."
              : "Give your agents leads and a manager. They split a task among the agents below them, check the reports and give you one result."
          }
        >
          {canEdit && canChat && (
            <Button className="rounded-xl" icon={<MessageSquare className="size-4" />} onClick={askInChat}>
              Describe it in chat
            </Button>
          )}
          {canEdit && (on || arranged) && (
            <Menu
              width="w-64"
              trigger={(props) => (
                <IconButton label="Hierarchy options" {...props}>
                  <Ellipsis className="size-4" />
                </IconButton>
              )}
              items={[
                {
                  label: "Suggest a new chart",
                  icon: <Sparkles />,
                  hint: "Nothing changes until you save",
                  onSelect: () => void suggest(),
                },
                ...(on
                  ? [
                      {
                        label: "Switch off the hierarchy",
                        icon: <Power />,
                        hint: "Every agent works alone again. The chart is kept.",
                        separated: true,
                        onSelect: () => void send(false),
                      },
                    ]
                  : []),
              ]}
            />
          )}
        </AgentsHeader>
      </div>

      <div className="flex min-h-0 flex-1">
        <People chart={chart} onFind={setFound} />
        <div className="relative min-w-0 flex-1">
          {agents.length === 0 ? (
            <div className="p-6">
              <EmptyState title="There are no agents yet" body="Create a few agents first, then arrange who reports to whom." />
            </div>
          ) : first && !draft ? (
            <p role="status" className="p-6 text-body text-ink-2">
              {error ? "" : "Working out a chart from your agents and departments…"}
            </p>
          ) : (
            <ReactFlowProvider>
              <ChartContext value={chart}>
                <Canvas chart={chart} onMove={(key, boss) => change(move(places, key, boss))} onTarget={setTarget} />
              </ChartContext>
            </ReactFlowProvider>
          )}
        </div>
      </div>

      {(dirty || !on || error) && canEdit && (
        <div className="flex flex-wrap items-center gap-2 border-t border-line bg-surface px-4 py-3 sm:px-6">
          <div className="me-auto min-w-0 max-w-[75ch]">
            {error ? (
              <p role="alert" className="text-caption text-bad">
                {error}
              </p>
            ) : (
              <p className="text-caption text-ink-2">
                {draft?.suggested ? "This is a suggestion. " : ""}
                Drag a card onto another one to change whom it reports to.{" "}
                {news > 0 ? `Saving creates ${pluralize(news, "new agent")}.` : "Nothing changes until you save."}
              </p>
            )}
          </div>
          {error && (
            <Button
              onClick={() => {
                setDraft(null);
                setError("");
                reloadCompany();
                if (first) void suggest();
              }}
            >
              Start again
            </Button>
          )}
          <Button disabled={busy} onClick={cancel}>
            Cancel
          </Button>
          <Button variant="primary" disabled={busy || nobody || (on && !dirty)} onClick={() => void send(true)}>
            {busy ? "Saving…" : on ? "Save changes" : "Save and switch on"}
          </Button>
        </div>
      )}

      {adding && (
        <MenuAt
          at={adding.at}
          label={`Add an agent under ${nameOf(adding.key)}`}
          heading={`Reports to ${nameOf(adding.key)}`}
          onClose={() => setAdding(null)}
          items={[
            { label: "New agent…", icon: <UserPlus />, onSelect: () => setCreating(adding.key) },
            ...places
              .filter((place) => canMove(places, place.key, adding.key))
              // The ones without a place first: they are the likely ones.
              .sort((a, b) => Number(isLoose(places, b)) - Number(isLoose(places, a)))
              .map((place, i) => ({
                label: nameOf(place.key),
                hint: place.bossKey ? `Now reports to ${nameOf(place.bossKey)}` : undefined,
                separated: i === 0,
                onSelect: () => change(move(places, place.key, adding.key)),
              })),
          ]}
        />
      )}
      {creating && (
        <NewAgentDialog
          boss={nameOf(creating)}
          taken={places.map((place) => nameOf(place.key).toLowerCase())}
          onAdd={(agent) => change(addNew(places, agent, creating))}
          onClose={() => setCreating(null)}
        />
      )}
      {placing && <PlaceDialog key={placing} chart={chart} placeKey={placing} onSave={change} onClose={() => setPlacing(null)} />}
    </div>
  );
}
