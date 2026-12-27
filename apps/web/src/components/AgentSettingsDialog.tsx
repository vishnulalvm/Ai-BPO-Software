import { FileText, FileUp, Pencil } from "lucide-react";
import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cn, count } from "../lib/format";
import { fileName, JOB_MAX, readTextFile, TEXT_ENDINGS } from "../lib/markdown";
import { HUES, POLICY_HELP, POLICY_LABEL, PROVIDER_LABEL } from "../lib/selectors";
import { useFileDrop } from "../lib/useFileDrop";
import type { Uploads } from "../lib/useUploads";
import { useStore, type AgentDraft } from "../store/useStore";
import type { AgentHue, AgentIconKey, ApprovalPolicy, Integration, ModelProvider } from "../types";
import { AgentFiles, AgentNotes } from "./AgentContext";
import { AgentAppList } from "./AgentTools";
import { AGENT_ICONS, AGENT_ICON_LABEL } from "./Badges";
import { Markdown } from "./Markdown";
import { MarkdownEditor } from "./MarkdownEditor";
import { McpServers } from "./McpServers";
import { Skills } from "./Skills";
import { Button } from "./ui/Button";
import { Field, Select, Switch, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

/** Everything about the agent but its steps, as it is being changed. */
export type AgentMeta = Omit<AgentDraft, "workflow">;

export type SettingsTab = "job" | "tools" | "skills" | "context" | "approvals" | "more";

const JOB_OUTLINE = `# Job
What this agent does, and for whom.

## Every task
1. What it looks at first.
2. What it checks, and against what.
3. What it hands back when it is done.

## Rules
- What it must never do.
- When it must ask a person first.

## How it writes
- Short and polite.
`;

interface SectionProps {
  title: string;
  about?: ReactNode;
  children: ReactNode;
}

function Section({ title, about, children }: SectionProps) {
  return (
    <section>
      <h3 className="text-heading">{title}</h3>
      {about && <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">{about}</p>}
      <div className="mt-3">{children}</div>
    </section>
  );
}

interface PartProps {
  meta: AgentMeta;
  onChange: (patch: Partial<AgentMeta>) => void;
}

/** The name, and the job description as the document it is: read here, written in a window of its own. */
function JobPart({ meta, onChange, error }: PartProps & { error: string }) {
  /** The editor, with the text of a file that was opened on the way there. */
  const [editing, setEditing] = useState<{ start?: string } | null>(null);
  const [problem, setProblem] = useState("");
  const picker = useRef<HTMLInputElement>(null);
  const written = meta.description.trim();
  const file = fileName(meta.name, "job-description");

  const open = async (files: File[]) => {
    const picked = files[0];
    if (!picked) return;
    const read = await readTextFile(picked);
    if ("problem" in read) return setProblem(read.problem);
    setProblem("");
    setEditing({ start: read.text });
  };
  const drop = useFileDrop((files) => void open(files));
  const buttons = (
    <>
      <Button size="sm" variant="primary" icon={<Pencil className="size-3.5" />} onClick={() => setEditing({})}>
        {written ? "Edit" : "Write it"}
      </Button>
      <Button size="sm" icon={<FileUp className="size-3.5" />} onClick={() => picker.current?.click()}>
        Open a .md file
      </Button>
    </>
  );

  return (
    <div className="space-y-6">
      <Field label="Name">
        {(id) => (
          <>
            <TextInput
              id={id}
              value={meta.name}
              data-autofocus={meta.name ? undefined : true}
              aria-invalid={Boolean(error)}
              placeholder="Returns Agent"
              onChange={(e) => onChange({ name: e.target.value })}
            />
            {error && <p className="text-caption text-bad">{error}</p>}
          </>
        )}
      </Field>

      <Section
        title="Job description and rules"
        about="The agent reads this before every task and every chat. Write its job, the rules it must keep and how it should write, the way you would brief a new employee."
      >
        <div
          {...drop.handlers}
          className={cn(
            "overflow-hidden rounded-lg border",
            drop.over ? "border-accent" : written ? "border-line" : "border-dashed border-line-2",
          )}
        >
          <div className={cn("flex flex-wrap items-center gap-2 px-3 py-2.5", written && "border-b border-line bg-paper")}>
            <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent">
              <FileText className="size-4" aria-hidden="true" />
            </span>
            <div className="min-w-0 flex-1 basis-40">
              <p className="truncate text-label">{file}</p>
              <p className="text-caption text-ink-2">
                {written ? `${count(meta.description.length)} characters` : "Nothing written yet. You can also drop a .md file here."}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">{buttons}</div>
          </div>
          {written && (
            <div role="region" aria-label="Job description" className="plain-scroll max-h-80 overflow-y-auto px-4 py-3" tabIndex={0}>
              <Markdown document text={meta.description} />
            </div>
          )}
        </div>
        {problem && (
          <p role="alert" className="mt-2 text-caption text-bad">
            {problem}
          </p>
        )}
        <input
          ref={picker}
          type="file"
          hidden
          aria-label="A job description as a .md file"
          accept={TEXT_ENDINGS.join(",")}
          onChange={(e) => {
            void open([...(e.target.files ?? [])]);
            e.target.value = "";
          }}
        />
      </Section>

      {editing && (
        <MarkdownEditor
          title="Job description and rules"
          description={`What ${meta.name.trim() || "this agent"} reads before every task and every chat.`}
          label="Job description and rules"
          value={meta.description}
          start={editing.start}
          max={JOB_MAX}
          placeholder={
            "# Job\nYou handle customer returns.\n\n## Rules\n- Check each return against the order and the 15-day limit.\n- Never promise a refund above ₹5,000: ask a person first.\n\n## How you write\nShort and polite."
          }
          outline={JOB_OUTLINE}
          file={file}
          note="The agent works by the new words once you save it."
          onDone={(text) => {
            onChange({ description: text });
            return undefined;
          }}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}

function ApprovalsPart({ meta, onChange }: PartProps) {
  const name = useId();
  return (
    <Section title="When it asks a person" about="Before the agent changes something outside Opsdesk: posts, pays, sends or writes.">
      <fieldset className="space-y-2">
        <legend className="sr-only">When it asks a person</legend>
        {(Object.keys(POLICY_LABEL) as ApprovalPolicy[]).map((policy) => {
          const chosen = meta.approvalPolicy === policy;
          return (
            <label
              key={policy}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-lg border px-4 py-3 transition-colors",
                chosen ? "border-accent bg-accent-soft/50" : "border-line hover:border-line-2",
              )}
            >
              <input
                type="radio"
                name={name}
                className="mt-0.5 size-4 shrink-0 accent-(--color-accent)"
                checked={chosen}
                aria-describedby={`${name}-${policy}`}
                aria-label={POLICY_LABEL[policy]}
                onChange={() => onChange({ approvalPolicy: policy })}
              />
              <span>
                <span className="block text-label">{POLICY_LABEL[policy]}</span>
                <span id={`${name}-${policy}`} className="mt-0.5 block max-w-[65ch] text-caption text-ink-2">
                  {POLICY_HELP[policy]}
                </span>
              </span>
            </label>
          );
        })}
      </fieldset>
    </Section>
  );
}

function MorePart({ meta, onChange }: PartProps) {
  const departments = useStore((s) => s.company.departments);
  const enabledProviders = useStore((s) => s.settings.enabledProviders);
  const placed = departments.some((d) => d.id === meta.departmentId);
  return (
    <div className="space-y-6">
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
      <div className="flex items-center justify-between gap-3 rounded-lg border border-line px-4 py-3">
        <div>
          <p className="text-label">Show on the board</p>
          <p className="text-caption text-ink-2">Switched off, the agent has no column there and gets no work.</p>
        </div>
        <Switch checked={meta.enabled} onChange={(enabled) => onChange({ enabled })} label="Agent enabled" />
      </div>
    </div>
  );
}

interface AgentSettingsDialogProps extends PartProps {
  /** Left out: the agent has not been created yet. */
  agentId?: string;
  tab: SettingsTab;
  onTab: (tab: SettingsTab) => void;
  /** What is wrong with the name. */
  error: string;
  /** What the server, or the check before it, found wrong with the last save. */
  problems: string[];
  uploads: Uploads;
  /** Whether there is something to save, and whether the person may. */
  dirty: boolean;
  canSave: boolean;
  saving: boolean;
  onSave: () => void;
  onConnect: (app: Integration) => void;
  onLeave: (address: string) => void;
  onClose: () => void;
}

/**
 * The agent itself, in a window of its own: its job, the tools and skills it has, what it knows, when it asks
 * a person. What is changed here is part of the draft, like the steps: it counts once the agent is saved.
 */
export function AgentSettingsDialog(props: AgentSettingsDialogProps) {
  const { agentId, meta, onChange, tab, onTab, error, problems, uploads, dirty, canSave, saving, onSave, onConnect, onLeave, onClose } =
    props;
  const integrations = useStore((s) => s.integrations);
  const placed = useStore((s) => s.company.departments.some((d) => d.id === meta.departmentId));
  const tabsId = useId();
  const unreachable = integrations.some((app) => meta.tools.includes(app.id) && app.status !== "connected");
  const files = meta.files.length + uploads.uploads.filter((upload) => upload.state !== "failed").length;

  /** `mark`: something in the tab needs the person, in words. */
  const tabs: { id: SettingsTab; label: string; count?: number; mark?: string; bad?: boolean }[] = [
    { id: "job", label: "Job description", mark: error ? "needs a name" : undefined, bad: true },
    {
      id: "tools",
      label: "Tools and MCP",
      count: meta.tools.length + meta.servers.length,
      mark: unreachable ? "an app is not connected" : undefined,
    },
    { id: "skills", label: "Skills", count: meta.skills.length },
    { id: "context", label: "Context", count: files, mark: uploads.failed ? "a file was not added" : undefined, bad: true },
    { id: "approvals", label: "Approvals" },
    { id: "more", label: "More", mark: placed ? undefined : "needs a department", bad: true },
  ];

  const onTabKey = (e: KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = tabs[(tabs.findIndex((one) => one.id === tab) + step + tabs.length) % tabs.length]!;
    onTab(next.id);
    document.getElementById(`${tabsId}-${next.id}`)?.focus();
  };

  return (
    <Modal
      title="Agent settings"
      description={meta.name.trim() || "New agent"}
      width="xl"
      fill
      onClose={onClose}
      footer={
        <>
          <p className="me-auto min-w-0 text-caption text-ink-2">
            {!canSave
              ? "Only admins and owners can change agents."
              : dirty
                ? "Your changes count once you save the agent."
                : "Everything is saved."}
          </p>
          <Button onClick={onClose}>Close</Button>
          <Button variant="primary" disabled={!dirty || !canSave || saving} onClick={onSave}>
            {saving ? "Saving…" : agentId ? "Save agent" : "Create agent"}
          </Button>
        </>
      }
    >
      {problems.length > 0 && (
        <ul role="alert" className="shrink-0 space-y-0.5 border-b border-line bg-bad-soft px-5 py-2 text-caption text-bad">
          {problems.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}
      <div className="flex min-h-0 flex-1 flex-col sm:flex-row">
        <div
          role="tablist"
          aria-label="Parts of the settings"
          aria-orientation="vertical"
          onKeyDown={onTabKey}
          className="quiet-scroll flex shrink-0 gap-0.5 overflow-x-auto border-b border-line p-2 sm:w-48 sm:flex-col sm:overflow-x-visible sm:border-e sm:border-b-0 sm:p-3"
        >
          {tabs.map((one) => {
            const active = one.id === tab;
            return (
              <button
                key={one.id}
                type="button"
                role="tab"
                id={`${tabsId}-${one.id}`}
                aria-selected={active}
                aria-controls={`${tabsId}-panel`}
                aria-label={[`${one.label}${one.count ? ` ${one.count}` : ""}`, ...(one.mark ? [one.mark] : [])].join(", ")}
                tabIndex={active ? 0 : -1}
                onClick={() => onTab(one.id)}
                className={cn(
                  "flex h-9 shrink-0 items-center gap-2 rounded-md px-2.5 text-start text-label whitespace-nowrap transition-colors",
                  active ? "bg-paper-2 text-ink" : "font-normal text-ink-2 hover:bg-paper-2/60 hover:text-ink",
                )}
              >
                {one.label}
                <span className="ms-auto flex items-center gap-1.5">
                  {one.mark && <span aria-hidden="true" className={cn("size-1.5 rounded-full", one.bad ? "bg-bad" : "bg-warn")} />}
                  {Boolean(one.count) && <span className="tnum text-caption font-normal text-ink-2">{one.count}</span>}
                </span>
              </button>
            );
          })}
        </div>

        <div
          role="tabpanel"
          id={`${tabsId}-panel`}
          aria-labelledby={`${tabsId}-${tab}`}
          key={tab}
          className="plain-scroll min-h-0 min-w-0 flex-1 overflow-y-auto px-5 py-5"
        >
          {tab === "job" && <JobPart meta={meta} onChange={onChange} error={error} />}
          {tab === "tools" && (
            <div className="space-y-8">
              <Section title="Apps" about="Tick the apps this agent may read and write in.">
                <AgentAppList chosen={meta.tools} onChoose={(tools) => onChange({ tools })} onConnect={onConnect} />
              </Section>
              <Section
                title="MCP servers"
                about="Tools of other services, over MCP. Tick the ones this agent may use, or add one by its address. Outside Opsdesk the agent reaches only what is ticked here."
              >
                <McpServers
                  chosen={meta.servers}
                  onChoose={(servers) => onChange({ servers })}
                  onLeave={onLeave}
                  leaving={dirty ? "Your changes to this agent are saved first." : undefined}
                />
              </Section>
            </div>
          )}
          {tab === "skills" && (
            <Section
              title="Skills"
              about="Guides for one kind of work each. The agent sees which ones it has and opens one when the work calls for it, so a long guide does not have to stand in its job description."
            >
              <Skills chosen={meta.skills} onChoose={(skills) => onChange({ skills })} />
            </Section>
          )}
          {tab === "context" && (
            <div className="space-y-8">
              <Section
                title="Files"
                about="The agent can open these in every task and every chat: a price list, a policy, a sample to follow."
              >
                <AgentFiles files={meta.files} onChange={(kept) => onChange({ files: kept })} uploads={uploads} />
              </Section>
              <Section title="Notes" about="Short facts and rules the agent is given with every task. A note is saved at once.">
                <AgentNotes agentId={agentId} />
              </Section>
            </div>
          )}
          {tab === "approvals" && <ApprovalsPart meta={meta} onChange={onChange} />}
          {tab === "more" && <MorePart meta={meta} onChange={onChange} />}
        </div>
      </div>
    </Modal>
  );
}
