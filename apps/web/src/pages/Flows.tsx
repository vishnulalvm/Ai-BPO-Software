import { closestCenter, DndContext, KeyboardSensor, PointerSensor, useSensor, useSensors, type Modifier } from "@dnd-kit/core";
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { ArrowDown, ArrowLeft, ArrowUp, Ellipsis, Eye, GripVertical, Pencil, Plus, Trash2, Waypoints, Zap } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { ConfirmDialog, EmptyState } from "../components/Common";
import { FlowChain } from "../components/FlowChain";
import { NewTaskModal } from "../components/NewTaskModal";
import { Button, IconButton } from "../components/ui/Button";
import { Field, Select, Textarea, TextInput } from "../components/ui/Fields";
import { Menu } from "../components/ui/Menu";
import {
  AFTER_FIX,
  AFTER_STAGE,
  arrivesFor,
  backToOf,
  draftsOf,
  handoffWords,
  LEAVES_MAX,
  MAX_STAGES,
  MIN_STAGES,
  MOST_CORRECTIONS,
  moveStage,
  offWords,
  problemsOf,
  shownFlows,
  STAGE_NAME_MAX,
  startWords,
  stagesOf,
  type StageDraft,
} from "../lib/flows";
import { cn, pluralize } from "../lib/format";
import { navigate } from "../lib/route";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Agent, Approver, Flow } from "../types";
import { AgentsHeader } from "./AgentsHeader";

const LIST = "/agents?view=flows";
const PURPOSE_MAX = 300;

/** The company's flows, or the form for one of them. `flowId`: the flow to change, "new" for a new one. */
export function Flows({ flowId }: { flowId: string | null }) {
  const canEdit = useCan("agents.edit");
  const flow = useStore((s) => s.flows.find((one) => one.id === flowId));
  if (canEdit && flowId === "new") return <FlowForm />;
  // One that was removed while its form is open keeps the form: what was typed is still there to read.
  if (canEdit && flowId) return <FlowForm flow={flow} gone={!flow} />;
  return <FlowList />;
}

function FlowList() {
  const flows = useStore((s) => s.flows);
  const tasks = useStore((s) => s.tasks);
  const canEdit = useCan("agents.edit");
  const [giving, setGiving] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Flow | null>(null);
  const removeFlow = useStore((s) => s.removeFlow);
  const schedules = useStore((s) => s.schedules);
  const agents = useStore((s) => s.agents);
  const shown = shownFlows(flows, tasks);
  const repeating = schedules.filter((schedule) => schedule.flowId === removing?.id).length;
  const starter = removing?.takesArrivals && agents.find((agent) => agent.id === removing.stages[0]?.agentId);

  return (
    <div className="min-h-full bg-paper">
      <div className="mx-auto max-w-300 px-4 py-6 sm:px-6">
        <div className="mb-6">
          <AgentsHeader
            view="flows"
            summary="A flow takes one task through several agents, stage by stage. Give a flow a task as you would give it to an agent."
          >
            {canEdit && flows.length > 0 && (
              <Button
                variant="primary"
                className="rounded-xl"
                icon={<Plus className="size-4" />}
                onClick={() => navigate(`${LIST}&flow=new`)}
              >
                New flow
              </Button>
            )}
          </AgentsHeader>
        </div>

        {flows.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-line-2 bg-surface">
            <EmptyState
              icon={<Waypoints />}
              title="No flows yet"
              body="For example “Supplier bills”: one agent checks the bill, one writes to the supplier, one updates the books. You choose where a person looks first."
              action={
                canEdit ? (
                  <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => navigate(`${LIST}&flow=new`)}>
                    Make a flow
                  </Button>
                ) : (
                  <p className="text-caption text-ink-2">An admin or the owner can make one.</p>
                )
              }
            />
          </div>
        ) : (
          <ul className="grid gap-4 lg:grid-cols-2">
            {flows.map((flow) => (
              <FlowCard
                key={flow.id}
                flow={flow}
                open={shown.find((one) => one.id === flow.id)?.open ?? 0}
                needYou={shown.find((one) => one.id === flow.id)?.needYou ?? 0}
                onGive={() => setGiving(flow.id)}
                onRemove={() => setRemoving(flow)}
              />
            ))}
          </ul>
        )}
      </div>
      {giving && <NewTaskModal flowId={giving} onClose={() => setGiving(null)} />}
      {removing && (
        <ConfirmDialog
          title={`Remove the flow “${removing.name}”?`}
          body={[
            "No new task can be given to it. Tasks that are on their way go on to their end, and its agents stay.",
            ...(repeating > 0
              ? [`${repeating === 1 ? "The task that repeats" : `The ${repeating} tasks that repeat`} for it will stop.`]
              : []),
            ...(starter ? [`What arrives for ${starter.name} becomes a task of that agent alone again.`] : []),
          ].join(" ")}
          confirmLabel="Remove flow"
          danger
          onConfirm={() => void removeFlow(removing.id)}
          onClose={() => setRemoving(null)}
        />
      )}
    </div>
  );
}

interface FlowCardProps {
  flow: Flow;
  open: number;
  needYou: number;
  onGive: () => void;
  onRemove: () => void;
}

function FlowCard({ flow, open, needYou, onGive, onRemove }: FlowCardProps) {
  const agents = useStore((s) => s.agents);
  const canEdit = useCan("agents.edit");
  const canCreate = useCan("tasks.create");
  const integrations = useStore((s) => s.integrations);
  const repeating = useStore((s) => s.schedules.filter((schedule) => schedule.flowId === flow.id && !schedule.paused).length);
  const off = offWords(flow.stages, agents);
  const starts = startWords(flow, agents, integrations);
  return (
    <li className="flex flex-col rounded-2xl border border-line bg-surface p-4 shadow-card">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-heading">{flow.name}</h2>
          {flow.purpose && <p className="mt-0.5 line-clamp-2 text-body text-ink-2">{flow.purpose}</p>}
        </div>
        {canEdit && (
          <Menu
            trigger={(props) => (
              <IconButton label={`${flow.name} actions`} size="sm" {...props}>
                <Ellipsis className="size-4" />
              </IconButton>
            )}
            items={[
              { label: "Edit flow", icon: <Pencil />, onSelect: () => navigate(`${LIST}&flow=${flow.id}`) },
              { label: "Remove flow", icon: <Trash2 />, danger: true, separated: true, onSelect: onRemove },
            ]}
          />
        )}
      </div>
      <FlowChain flow={flow} className="mt-3" />
      {((starts && !starts.trouble) || repeating > 0) && (
        <p className="mt-3 flex items-start gap-1.5 text-caption text-ink-2">
          <Zap className="mt-px size-3.5 shrink-0 text-accent" aria-hidden="true" />
          {[
            ...(starts && !starts.trouble ? [starts.words] : []),
            ...(repeating > 0 ? [`${pluralize(repeating, "task")} ${repeating === 1 ? "repeats" : "repeat"} for it`] : []),
          ].join(". ")}
        </p>
      )}
      {starts?.trouble && <p className="mt-3 rounded-md bg-warn-soft px-3 py-2 text-caption text-warn">{starts.words}</p>}
      {off && <p className="mt-3 rounded-md bg-warn-soft px-3 py-2 text-caption text-warn">{off}</p>}
      <div className="mt-auto flex flex-wrap items-center justify-between gap-x-4 gap-y-3 pt-4">
        <p className="text-caption text-ink-2">
          {pluralize(open, "open task")}
          {needYou > 0 && (
            <span className="font-medium text-warn">
              , {needYou} {needYou === 1 ? "needs" : "need"} you
            </span>
          )}
          {` · ${flow.finishedThisWeek} finished this week`}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button icon={<Eye className="size-4" />} onClick={() => navigate(`/board?flow=${flow.id}`)}>
            See its tasks
          </Button>
          {canCreate && (
            <Button variant="primary" icon={<Plus className="size-4" />} onClick={onGive}>
              Give it a task
            </Button>
          )}
        </div>
      </div>
    </li>
  );
}

/** What the form holds. `version`: the one the changes were made to. */
interface Draft {
  name: string;
  purpose: string;
  stages: StageDraft[];
  takesArrivals: boolean;
  version: number;
}

let keys = 0;
/** A stage's own key, so that what is typed in it stays with it while it is moved. */
const newStage = (): StageDraft => ({ key: `new-${++keys}`, name: "", agentId: "", leaves: "" });

const draftOf = (flow: Flow): Draft => ({
  name: flow.name,
  purpose: flow.purpose,
  takesArrivals: flow.takesArrivals,
  version: flow.version,
  stages: draftsOf(flow.stages),
});

function FlowForm({ flow, gone = false }: { flow?: Flow; gone?: boolean }) {
  const saveFlow = useStore((s) => s.saveFlow);
  const formId = useId();
  const [empty] = useState<Draft>(() => ({
    name: "",
    purpose: "",
    takesArrivals: false,
    version: 0,
    stages: Array.from({ length: MIN_STAGES }, newStage),
  }));
  // Until something is changed the form shows the flow as it is saved, also when someone else saves it meanwhile.
  const [changed, setChanged] = useState<Draft | null>(null);
  const draft = changed ?? (flow ? draftOf(flow) : empty);
  const newer = Boolean(changed && flow && flow.version !== changed.version);
  /** What is wrong is said once saving was tried, and then for as long as it is wrong. */
  const [tried, setTried] = useState(false);
  const [refused, setRefused] = useState("");
  const [saving, setSaving] = useState(false);
  const [leaving, setLeaving] = useState(false);

  const change = (patch: Partial<Draft>) => {
    setChanged({ ...draft, ...patch });
    setRefused("");
  };
  const changeStage = (key: string, patch: Partial<StageDraft>) =>
    change({ stages: draft.stages.map((stage) => (stage.key === key ? { ...stage, ...patch } : stage)) });

  const problems = problemsOf(draft.name, draft.stages);
  const first = useStore((s) => s.agents.find((agent) => agent.id === draft.stages[0]?.agentId));
  const cannotStart = draft.takesArrivals && Boolean(first) && !arrivesFor(first);
  const wrong = Boolean(problems.name) || cannotStart || Object.keys(problems.stages).length > 0;

  const leave = () => (changed ? setLeaving(true) : navigate(LIST));
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (saving) return;
    setTried(true);
    if (wrong) {
      setRefused("Some fields are still empty or wrong. They are marked below.");
      return;
    }
    setSaving(true);
    setRefused("");
    const saved = await saveFlow(flow?.id ?? null, {
      name: draft.name.trim(),
      purpose: draft.purpose.trim(),
      takesArrivals: draft.takesArrivals,
      version: draft.version,
      stages: stagesOf(draft.stages),
    });
    setSaving(false);
    if (saved.ok) navigate(LIST);
    else setRefused(saved.message);
  };

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  return (
    <div className="min-h-full bg-paper">
      <form id={formId} onSubmit={(event) => void submit(event)} noValidate className="mx-auto max-w-200 px-4 pt-6 sm:px-6">
        <button
          type="button"
          onClick={leave}
          className="mb-3 flex items-center gap-1.5 rounded-md text-label font-normal text-ink-2 hover:text-ink"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          Flows
        </button>
        <h1 className="text-title">{flow ? `Edit ${flow.name}` : gone ? "Edit the flow" : "New flow"}</h1>
        <p className="mt-1 max-w-[65ch] text-body text-ink-2">
          A task goes through the stages in this order. Each agent is told what the stages before it left.
          {flow && " Tasks that are on their way keep the stages they started with."}
        </p>

        {gone && (
          <p role="alert" className="mt-4 rounded-md bg-warn-soft px-3 py-2 text-caption text-warn">
            This flow was removed. It cannot be saved any more.
          </p>
        )}
        {newer && (
          <div role="alert" className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-md bg-warn-soft px-3 py-2">
            <p className="text-caption text-warn">Someone else saved this flow while you were changing it.</p>
            <Button
              size="sm"
              onClick={() => {
                setChanged(null);
                setRefused("");
              }}
            >
              Drop my changes and show theirs
            </Button>
          </div>
        )}

        <div className="mt-6 grid gap-5 rounded-2xl border border-line bg-surface p-4 shadow-card sm:p-5">
          <Field label="Name">
            {(id) => (
              <>
                <TextInput
                  id={id}
                  value={draft.name}
                  maxLength={STAGE_NAME_MAX}
                  aria-invalid={tried && Boolean(problems.name)}
                  placeholder="Supplier bills"
                  onChange={(e) => change({ name: e.target.value })}
                />
                {tried && problems.name && (
                  <p role="alert" className="text-caption text-bad">
                    {problems.name}
                  </p>
                )}
              </>
            )}
          </Field>
          <Field label="What it is for" optional>
            {(id) => (
              <TextInput
                id={id}
                value={draft.purpose}
                maxLength={PURPOSE_MAX}
                placeholder="Checks a supplier's bill, writes to the supplier and puts it in the books"
                onChange={(e) => change({ purpose: e.target.value })}
              />
            )}
          </Field>
          <StartField first={first} takesArrivals={draft.takesArrivals} onChange={(takesArrivals) => change({ takesArrivals })} />
        </div>

        <h2 className="mt-8 mb-3 text-heading">Stages</h2>
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          modifiers={[upAndDown]}
          onDragEnd={({ active, over }) => {
            if (over && over.id !== active.id) change({ stages: moveStage(draft.stages, String(active.id), String(over.id)) });
          }}
        >
          <SortableContext items={draft.stages.map((stage) => stage.key)} strategy={verticalListSortingStrategy}>
            <ol className="grid gap-3">
              {draft.stages.map((stage, i) => (
                <StageCard
                  key={stage.key}
                  stages={draft.stages}
                  at={i}
                  problem={tried ? problems.stages[stage.key] : undefined}
                  onChange={(patch) => changeStage(stage.key, patch)}
                  onMove={(by) => {
                    const to = draft.stages[i + by];
                    if (to) change({ stages: moveStage(draft.stages, stage.key, to.key) });
                  }}
                  onRemove={() => change({ stages: draft.stages.filter((one) => one.key !== stage.key) })}
                />
              ))}
            </ol>
          </SortableContext>
        </DndContext>
        <Button
          className="mt-3 w-full border-dashed"
          icon={<Plus className="size-4" />}
          disabled={draft.stages.length >= MAX_STAGES}
          onClick={() => change({ stages: [...draft.stages, newStage()] })}
        >
          Add a stage
        </Button>
        {draft.stages.length >= MAX_STAGES && <p className="mt-1.5 text-caption text-ink-2">A flow has at most {MAX_STAGES} stages.</p>}

        <div className="sticky bottom-0 -mx-4 mt-8 flex flex-wrap items-center justify-end gap-2 border-t border-line bg-paper px-4 py-3 sm:-mx-6 sm:px-6">
          {refused && (
            <p role="alert" className="me-auto text-caption text-bad">
              {refused}
            </p>
          )}
          <Button onClick={leave}>Cancel</Button>
          <Button variant="primary" type="submit" disabled={saving || gone || newer}>
            {saving ? "Saving…" : flow || gone ? "Save flow" : "Create flow"}
          </Button>
        </div>
      </form>
      {leaving && (
        <ConfirmDialog
          title="Leave without saving?"
          body={flow ? `Your changes to ${flow.name} are lost.` : "What you wrote is lost."}
          confirmLabel="Leave"
          danger
          onConfirm={() => navigate(LIST)}
          onClose={() => setLeaving(false)}
        />
      )}
    </div>
  );
}

interface StartFieldProps {
  /** The agent of the first stage, once one is chosen. */
  first?: Agent;
  takesArrivals: boolean;
  onChange: (takesArrivals: boolean) => void;
}

/** Whether what arrives for the first agent starts the flow. What that is, is set in the agent's own workflow. */
function StartField({ first, takesArrivals, onChange }: StartFieldProps) {
  const agents = useStore((s) => s.agents);
  const integrations = useStore((s) => s.integrations);
  const when = arrivesFor(first);
  const starts = first && when ? startWords({ stages: [{ agentId: first.id }], takesArrivals }, agents, integrations) : null;
  const wrong = takesArrivals && Boolean(first) && !when;
  let hint = "You can also let a task repeat for it: choose Repeat when you give the flow a task.";
  if (!first) hint = "Choose the agent of the first stage to see whether something that arrives can start the flow as well.";
  else if (wrong)
    hint = `${first.name} does not start when something arrives. Choose “When it is given a task”, or change what starts the agent.`;
  else if (!when) hint = `To start it by itself, open ${first.name} under Agents and let it start with an email, a new row or a new file.`;
  else if (starts?.trouble) hint = starts.words;
  else if (takesArrivals) hint = `What arrives then becomes a task of this flow, and not of ${first.name} alone.`;
  const attention = wrong || starts?.trouble;
  return (
    <Field label="When it starts">
      {(id) => (
        <>
          <Select
            id={id}
            value={takesArrivals ? "arrivals" : ""}
            aria-describedby={`${id}-hint`}
            onChange={(e) => onChange(e.target.value === "arrivals")}
          >
            <option value="">When it is given a task</option>
            <option value="arrivals" disabled={!when}>
              {when ? `Also when ${when} for ${first?.name}` : "Also when something arrives for its first agent"}
            </option>
          </Select>
          <p id={`${id}-hint`} className={cn("text-caption", wrong ? "text-bad" : attention ? "text-warn" : "text-ink-2")}>
            {hint}
          </p>
        </>
      )}
    </Field>
  );
}

/** Stages only slide up and down while they are dragged. */
const upAndDown: Modifier = ({ transform }) => ({ ...transform, x: 0 });

const titleOf = (stage: StageDraft, at: number) => stage.name.trim() || `Stage ${at + 1}`;

interface StageCardProps {
  stages: StageDraft[];
  /** Which of them this is. */
  at: number;
  problem?: string;
  onChange: (patch: Partial<StageDraft>) => void;
  onMove: (by: -1 | 1) => void;
  onRemove: () => void;
}

function StageCard({ stages, at, problem, onChange, onMove, onRemove }: StageCardProps) {
  const stage = stages[at]!;
  const count = stages.length;
  const agents = useStore((s) => s.agents);
  const agent = agents.find((one) => one.id === stage.agentId);
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: stage.key });
  const last = at === count - 1;
  const title = titleOf(stage, at);
  const notes = [
    ...(agent && !agent.enabled
      ? [
          at === 0
            ? `${agent.name} is switched off. The flow takes no tasks until it is switched on.`
            : `${agent.name} is switched off. Tasks wait here until it is switched on.`,
        ]
      : []),
    handoffWords(agent),
  ].filter(Boolean);

  return (
    <li
      ref={setNodeRef}
      aria-label={title}
      style={{ transform: CSS.Translate.toString(transform), transition }}
      className={cn(
        "relative flex gap-2 rounded-2xl border border-line bg-surface p-3 shadow-card sm:gap-3 sm:p-4",
        problem && "border-bad/50",
        isDragging && "z-(--z-overlay) shadow-pop",
      )}
    >
      <button
        ref={setActivatorNodeRef}
        type="button"
        {...attributes}
        {...listeners}
        aria-label={`Move ${title}. Press space, then the arrow keys.`}
        className={cn(
          "flex h-9 shrink-0 touch-none items-center gap-1 rounded-md ps-0.5 pe-1.5 text-ink-2 hover:bg-paper-2 hover:text-ink",
          isDragging ? "cursor-grabbing" : "cursor-grab",
        )}
      >
        <GripVertical className="size-4" aria-hidden="true" />
        <span className="tnum text-heading text-ink">{at + 1}</span>
      </button>
      <div className="grid min-w-0 flex-1 gap-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Stage">
            {(id) => (
              <TextInput
                id={id}
                value={stage.name}
                maxLength={STAGE_NAME_MAX}
                placeholder={at === 0 ? "Check the bill" : "Write to the supplier"}
                onChange={(e) => onChange({ name: e.target.value })}
              />
            )}
          </Field>
          <Field label="Who does it">
            {(id) => (
              <Select id={id} value={stage.agentId} onChange={(e) => onChange({ agentId: e.target.value })}>
                <option value="">Choose an agent</option>
                {agents.map((one) => (
                  <option key={one.id} value={one.id}>
                    {one.enabled ? one.name : `${one.name} (switched off)`}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <Field label="What must be there when it is done">
          {(id) => (
            <Textarea
              id={id}
              value={stage.leaves}
              maxLength={LEAVES_MAX}
              placeholder={
                at === 0
                  ? "What is wrong with the bill, or that it is right, with the amounts"
                  : "The email to the supplier, saved as a draft"
              }
              className="min-h-15! [field-sizing:content]"
              onChange={(e) => onChange({ leaves: e.target.value })}
            />
          )}
        </Field>
        {at > 0 && <CheckFields stages={stages} at={at} onChange={(checks) => onChange({ checks })} />}
        <Field label="Then">
          {(id) => (
            <Select
              id={id}
              value={stage.looks ?? ""}
              onChange={(e) => onChange({ looks: (e.target.value || undefined) as Approver | undefined })}
            >
              {AFTER_STAGE.map((choice) => (
                <option key={choice.value} value={choice.value}>
                  {choice.value === "" ? (last ? "The task is finished" : "The next stage begins by itself") : choice.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {notes.map((note) => (
          <p key={note} className="rounded-md bg-paper-2 px-3 py-2 text-caption text-ink-2">
            {note}
          </p>
        ))}
        {problem && (
          <p role="alert" className="text-caption text-bad">
            {problem}
          </p>
        )}
      </div>
      <Menu
        trigger={(props) => (
          <IconButton label={`${title} options`} size="sm" {...props}>
            <Ellipsis className="size-4" />
          </IconButton>
        )}
        items={[
          { label: "Move up", icon: <ArrowUp />, disabled: at === 0, onSelect: () => onMove(-1) },
          { label: "Move down", icon: <ArrowDown />, disabled: last, onSelect: () => onMove(1) },
          {
            label: "Remove stage",
            icon: <Trash2 />,
            danger: true,
            separated: true,
            disabled: count <= MIN_STAGES,
            hint: count <= MIN_STAGES ? `A flow has at least ${MIN_STAGES} stages` : undefined,
            onSelect: onRemove,
          },
        ]}
      />
    </li>
  );
}

/** Whether the stage checks the work before it, where wrong work goes back to, and what is done after the fix. */
function CheckFields({ stages, at, onChange }: { stages: StageDraft[]; at: number; onChange: (checks: StageDraft["checks"]) => void }) {
  const { checks } = stages[at]!;
  const backTo = backToOf(stages, at);
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Field label="Checks the work before it" className={checks && backTo >= 0 && backTo < at - 1 ? undefined : "sm:col-span-2"}>
        {(id) => (
          <Select
            id={id}
            value={checks?.backTo ?? ""}
            onChange={(e) => onChange(e.target.value ? { backTo: e.target.value, after: checks?.after ?? "again" } : undefined)}
          >
            <option value="">No</option>
            {/* The stage it named was removed, or now comes after it. */}
            {checks && backTo < 0 && (
              <option value={checks.backTo} disabled>
                Choose the stage that wrong work goes back to
              </option>
            )}
            {stages.slice(0, at).map((one, i) => (
              <option key={one.key} value={one.key}>
                Yes, back to {i + 1}. {titleOf(one, i)}
              </option>
            ))}
          </Select>
        )}
      </Field>
      {checks && backTo >= 0 && backTo < at - 1 && (
        <Field label="After the fix">
          {(id) => (
            <Select
              id={id}
              value={checks.after}
              onChange={(e) => onChange({ ...checks, after: e.target.value as NonNullable<StageDraft["checks"]>["after"] })}
            >
              {AFTER_FIX.map((choice) => (
                <option key={choice.value} value={choice.value}>
                  {choice.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
      )}
      {checks && (
        <p className="-mt-2 text-caption text-ink-2 sm:col-span-2">
          When its own work is done, the agent compares everything with what each stage must leave. What is wrong goes back to the stage you
          choose here. After {MOST_CORRECTIONS} corrections a person decides.
        </p>
      )}
    </div>
  );
}
