import { Plus, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { AgentRoster } from "../components/AgentRoster";
import { AuditPanel } from "../components/AuditPanel";
import { StatusBadge } from "../components/Badges";
import { ConfirmDialog, PageHeader } from "../components/Common";
import { IntegrationsPanel } from "../components/IntegrationsPanel";
import { DeleteCompany } from "../components/DeleteCompany";
import { ImprovementsPanel } from "../components/ImprovementsPanel";
import { KnowledgePanel } from "../components/KnowledgePanel";
import { NotificationSettings } from "../components/NotificationSettings";
import { OpenModels } from "../components/OpenModels";
import { RuleDialog } from "../components/RuleDialog";
import { TeamPanel } from "../components/TeamPanel";
import { UsagePanel } from "../components/UsagePanel";
import { Button, IconButton } from "../components/ui/Button";
import { Field, Select, Switch, TextInput, Tip } from "../components/ui/Fields";
import { cn, money, shortDate } from "../lib/format";
import { navigate } from "../lib/route";
import { ruleSummary } from "../lib/approvals";
import { POLICY_LABEL, PROVIDER_LABEL } from "../lib/selectors";
import { useCan, useSession } from "../store/useSession";
import { useStore, type Saved } from "../store/useStore";
import type { ModelProvider, ProviderStatus, Settings as SettingsData, TaskStatus } from "../types";

type SectionId =
  | "company"
  | "team"
  | "departments"
  | "agents"
  | "knowledge"
  | "improvements"
  | "statuses"
  | "rules"
  | "notifications"
  | "integrations"
  | "files"
  | "providers"
  | "billing"
  | "audit";

const SECTIONS: { id: SectionId; label: string }[] = [
  { id: "company", label: "Company profile" },
  { id: "team", label: "Team" },
  { id: "departments", label: "Departments" },
  { id: "agents", label: "Agents" },
  { id: "knowledge", label: "Knowledge" },
  { id: "improvements", label: "Improvements" },
  { id: "statuses", label: "Task statuses" },
  { id: "rules", label: "Approval rules" },
  { id: "notifications", label: "Notifications" },
  { id: "integrations", label: "Integrations" },
  { id: "files", label: "Files" },
  { id: "providers", label: "AI providers" },
  { id: "billing", label: "Usage and billing" },
  { id: "audit", label: "Audit log" },
];

function SectionShell({ title, summary, children, aside }: { title: string; summary: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="rounded-lg border border-line bg-surface">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-4">
        <div>
          <h2 className="text-heading">{title}</h2>
          <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">{summary}</p>
        </div>
        {aside}
      </header>
      <div className="p-5">{children}</div>
    </section>
  );
}

function ToggleRow({
  label,
  detail,
  checked,
  onChange,
  children,
}: {
  label: string;
  detail?: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  children?: ReactNode;
}) {
  return (
    <li className="flex items-start justify-between gap-4 py-3 first:pt-0 last:pb-0">
      <div className="min-w-0 flex-1">
        <p className="text-label">{label}</p>
        {detail && <p className="mt-0.5 max-w-[60ch] text-caption text-ink-2">{detail}</p>}
        {children}
      </div>
      <Switch checked={checked} onChange={onChange} label={label} />
    </li>
  );
}

interface CommitInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "className"> {
  /** The saved value. */
  value: string;
  /** Saves the new value. A refusal comes back with the reason, which is shown under the field. */
  onCommit: (value: string) => Promise<Saved>;
  /** What is wrong with a value, in words, or nothing. Checked before saving. */
  check?: (value: string) => string | undefined;
  /** For the box around the field and its message. */
  className?: string;
  inputClassName?: string;
}

/**
 * A text field that saves when the person leaves it or presses Enter, not on every key: half-typed text is never
 * sent. Escape puts the saved value back. When a save is refused, the text stays and the reason shows under it.
 */
function CommitInput({ value, onCommit, check, className, inputClassName, ...rest }: CommitInputProps) {
  const [draft, setDraft] = useState(value);
  const [shown, setShown] = useState(value);
  const [error, setError] = useState("");
  const errorId = useId();

  // The saved value changed under the field: this save went through, or the company's data loaded again.
  if (value !== shown) {
    setShown(value);
    setDraft(value);
    setError("");
  }

  const commit = async () => {
    const next = draft.trim();
    if (next === value) {
      setDraft(value);
      setError("");
      return;
    }
    const wrong = check?.(next);
    if (wrong) {
      setError(wrong);
      return;
    }
    const saved = await onCommit(next);
    if (!saved.ok) {
      setDraft(next);
      setError(saved.message);
    }
  };

  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <TextInput
        {...rest}
        className={inputClassName}
        value={draft}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? errorId : undefined}
        onChange={(e) => {
          setDraft(e.target.value);
          setError("");
        }}
        onBlur={() => void commit()}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          if (e.key === "Escape") {
            setDraft(value);
            setError("");
          }
        }}
      />
      {error && (
        <p id={errorId} role="alert" className="text-caption text-bad">
          {error}
        </p>
      )}
    </div>
  );
}

const QUIET = { quiet: true };

function knownTimeZone(name: string) {
  try {
    new Intl.DateTimeFormat("en-IN", { timeZone: name });
    return true;
  } catch {
    return false;
  }
}

function CompanySection() {
  const company = useStore((s) => s.company);
  const update = useStore((s) => s.updateCompany);
  return (
    <SectionShell title="Company profile" summary="Shown in the company switcher and on reports. A change saves when you leave the field.">
      <div className="grid gap-5 sm:grid-cols-2">
        <Field label="Company name">
          {(id) => (
            <CommitInput
              id={id}
              value={company.name}
              maxLength={120}
              check={(name) => (name.length < 2 ? "Enter a name with at least 2 characters." : undefined)}
              onCommit={(name) => update({ name }, QUIET)}
            />
          )}
        </Field>
        <Field label="Location">
          {(id) => <CommitInput id={id} value={company.location} maxLength={120} onCommit={(location) => update({ location }, QUIET)} />}
        </Field>
        <Field label="Industry" className="sm:col-span-2">
          {(id) => <CommitInput id={id} value={company.industry} maxLength={120} onCommit={(industry) => update({ industry }, QUIET)} />}
        </Field>
        <Field label="Time zone" hint="Repeating tasks run at their clock time in this zone.">
          {(id) => (
            <CommitInput
              id={id}
              value={company.timezone}
              maxLength={64}
              check={(zone) => (knownTimeZone(zone) ? undefined : "Enter a time zone such as Asia/Kolkata.")}
              onCommit={(timezone) => update({ timezone }, QUIET)}
            />
          )}
        </Field>
        <Field label="Currency" hint="Fixed to Indian rupees for now.">
          {(id) => <TextInput id={id} value="INR, Indian rupee" disabled readOnly />}
        </Field>
      </div>
    </SectionShell>
  );
}

function DepartmentsSection() {
  const departments = useStore((s) => s.company.departments);
  const agents = useStore((s) => s.agents);
  const add = useStore((s) => s.addDepartment);
  const rename = useStore((s) => s.renameDepartment);
  const remove = useStore((s) => s.removeDepartment);
  const [name, setName] = useState("");
  const [adding, setAdding] = useState(false);
  const [refusal, setRefusal] = useState("");

  const taken = (wanted: string, exceptId?: string) =>
    departments.some((d) => d.id !== exceptId && d.name.toLowerCase() === wanted.toLowerCase())
      ? `There is already a department called ${wanted}.`
      : undefined;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const wanted = name.trim();
    if (!wanted || adding) return;
    const clash = taken(wanted);
    if (clash) {
      setRefusal(clash);
      return;
    }
    setAdding(true);
    const saved = await add(wanted);
    setAdding(false);
    if (saved.ok) setName("");
    else setRefusal(saved.message);
  };

  return (
    <SectionShell title="Departments" summary="Agents are grouped by department. Rename them to match how your business is organised.">
      <ul className="divide-y divide-line">
        {departments.map((dept) => {
          const used = agents.filter((a) => a.departmentId === dept.id).length;
          return (
            <li key={dept.id} className="flex items-center gap-3 py-2 first:pt-0">
              <CommitInput
                aria-label={`Name of the ${dept.name} department`}
                value={dept.name}
                maxLength={60}
                check={(wanted) => (wanted ? taken(wanted, dept.id) : "Enter a name for the department.")}
                onCommit={(wanted) => rename(dept.id, wanted)}
                className="w-full max-w-72"
              />
              <span className="flex-1 text-caption text-ink-2">{used ? `${used} ${used === 1 ? "agent" : "agents"}` : "No agents"}</span>
              <IconButton
                label={used ? `${dept.name} has agents and can't be removed` : `Remove ${dept.name}`}
                size="sm"
                disabled={used > 0}
                onClick={() => void remove(dept.id)}
              >
                <Trash2 className="size-4" />
              </IconButton>
            </li>
          );
        })}
      </ul>
      <form onSubmit={(e) => void submit(e)} className="mt-4 border-t border-line pt-4">
        <div className="flex items-end gap-2">
          <Field label="New department" className="w-full max-w-72">
            {(id) => (
              <TextInput
                id={id}
                value={name}
                maxLength={60}
                aria-invalid={Boolean(refusal)}
                onChange={(e) => {
                  setName(e.target.value);
                  setRefusal("");
                }}
                placeholder="Quality control"
              />
            )}
          </Field>
          <Button type="submit" icon={<Plus className="size-4" />} disabled={!name.trim() || adding}>
            {adding ? "Adding…" : "Add department"}
          </Button>
        </div>
        {refusal && (
          <p role="alert" className="mt-1.5 text-caption text-bad">
            {refusal}
          </p>
        )}
      </form>
    </SectionShell>
  );
}

function AgentsSection() {
  return (
    <SectionShell
      title="Agents"
      summary="The board builds its columns from this list. Reorder, disable or open an agent's workflow here."
      aside={
        <Button icon={<Plus className="size-4" />} onClick={() => navigate("/agents/new")}>
          New agent
        </Button>
      }
    >
      <AgentRoster />
    </SectionShell>
  );
}

function StatusesSection({ settings, update }: SectionProps) {
  return (
    <SectionShell title="Task statuses" summary="Use your own words for each stage. The new labels appear on every board, table and badge.">
      <ul className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
        {(Object.keys(settings.statusLabels) as TaskStatus[]).map((status) => (
          <li key={status} className="flex items-center gap-3">
            <CommitInput
              aria-label={`Label for the ${status.replace("_", " ")} status`}
              value={settings.statusLabels[status]}
              maxLength={28}
              check={(label) => (label ? undefined : "Enter a label, for example “Queued”.")}
              onCommit={(label) => update({ statusLabels: { ...settings.statusLabels, [status]: label } }, QUIET)}
              className="flex-1"
            />
            <span className="w-44 shrink-0 max-sm:hidden">
              <StatusBadge status={status} />
            </span>
          </li>
        ))}
      </ul>
    </SectionShell>
  );
}

interface SectionProps {
  settings: SettingsData;
  /** Saves the change. A switch lets the store report a failure; a text field passes `quiet` and shows it itself. */
  update: (patch: Partial<Omit<SettingsData, "version">>, options?: { quiet?: boolean }) => Promise<Saved>;
}

function RulesSection({ settings, update }: SectionProps) {
  const addRule = useStore((s) => s.addApprovalRule);
  const removeRule = useStore((s) => s.removeApprovalRule);
  // People who may only look get no way into the dialog. The switches are off for them like every other control here.
  const canEdit = useCan("settings.edit");
  // The id of the rule being edited, "new" for one being added, or nothing.
  const [open, setOpen] = useState<string | null>(null);
  const editing = settings.approvalRules.find((rule) => rule.id === open);
  const setRule = (id: string, patch: Partial<SettingsData["approvalRules"][number]>, options?: { quiet?: boolean }) =>
    update({ approvalRules: settings.approvalRules.map((r) => (r.id === id ? { ...r, ...patch } : r)) }, options);

  return (
    <SectionShell
      title="Approval rules"
      summary="Before an agent posts, pays, sends or writes outside Opsdesk, these rules are checked. When one matches, the agent stops and a person decides."
      aside={
        canEdit && (
          <Button icon={<Plus className="size-4" />} onClick={() => setOpen("new")}>
            Add rule
          </Button>
        )
      }
    >
      <p className="mb-4 max-w-[70ch] rounded-md bg-paper px-3 py-2.5 text-caption text-ink-2">
        The rules apply to agents set to “{POLICY_LABEL.selected}”. An agent set to “{POLICY_LABEL.always}” stops for every change, and one
        set to “{POLICY_LABEL.autonomous}” is not stopped by these rules. Each agent’s setting is in its builder.
      </p>
      {settings.approvalRules.length === 0 && (
        <p className="text-body text-ink-2">No rules yet. Add one to have agents ask before they act.</p>
      )}
      <ul className="divide-y divide-line">
        {settings.approvalRules.map((rule) => (
          <ToggleRow
            key={rule.id}
            label={rule.label}
            detail={rule.detail}
            checked={rule.enabled}
            onChange={(enabled) => setRule(rule.id, { enabled })}
          >
            <p className="mt-1 text-caption text-ink-2">{ruleSummary(rule)}</p>
            {canEdit && (
              <button
                type="button"
                className="mt-1.5 rounded-sm text-caption font-medium text-accent hover:underline focus-visible:outline-2 focus-visible:outline-accent"
                aria-label={`Edit the rule “${rule.label}”`}
                onClick={() => setOpen(rule.id)}
              >
                Edit rule
              </button>
            )}
            {rule.threshold !== undefined && (
              <label className="mt-2 flex items-start gap-2 text-caption text-ink-2">
                <span className="flex h-8 items-center">Amount in rupees</span>
                <CommitInput
                  type="number"
                  min={0}
                  step={5000}
                  disabled={!rule.enabled}
                  value={String(rule.threshold)}
                  check={(amount) =>
                    amount !== "" && Number.isFinite(Number(amount)) && Number(amount) >= 0 ? undefined : "Enter an amount of 0 or more."
                  }
                  onCommit={(amount) => setRule(rule.id, { threshold: Number(amount) }, QUIET)}
                  inputClassName="num h-8 w-32"
                />
                <span className="num flex h-8 items-center text-ink">{money(rule.threshold)}</span>
              </label>
            )}
          </ToggleRow>
        ))}
      </ul>
      {open === "new" && <RuleDialog onSave={addRule} onClose={() => setOpen(null)} />}
      {editing && (
        <RuleDialog
          rule={editing}
          onSave={(rule) => setRule(editing.id, rule, QUIET)}
          onRemove={() => removeRule(editing.id)}
          onClose={() => setOpen(null)}
        />
      )}
    </SectionShell>
  );
}

/**
 * The company's own API key for one provider. A saved key is never shown: the server keeps it encrypted and
 * sends back only its last characters. `inUse`: the company pays its providers itself, so this key is what
 * its agents call the provider with.
 */
function ProviderKey({ status, inUse }: { status: ProviderStatus; inUse: boolean }) {
  const name = PROVIDER_LABEL[status.provider];
  const save = useStore((s) => s.saveProviderKey);
  const remove = useStore((s) => s.removeProviderKey);
  const [replacing, setReplacing] = useState(false);
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const errorId = useId();
  const hintId = useId();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const typed = key.trim();
    if (saving) return;
    if (typed.length < 8 || /\s/.test(typed)) {
      setError(`Paste the key as ${name} shows it: one run of characters, without spaces.`);
      return;
    }
    setSaving(true);
    const saved = await save(status.provider, typed);
    setSaving(false);
    if (saved.ok) {
      setKey("");
      setReplacing(false);
    } else setError(saved.message);
  };

  const cancel = () => {
    setReplacing(false);
    setKey("");
    setError("");
  };

  if (status.hasKey && !replacing) {
    return (
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2">
        <p className="text-caption text-ink-2">
          Your key ends in <span className="num text-ink">{status.keyHint}</span>
          {status.keySavedAt && `, saved ${shortDate(status.keySavedAt)}`}.{!inUse && " It is not used while Opsdesk pays the providers."}
        </p>
        <div className="flex gap-2">
          <Button size="sm" onClick={() => setReplacing(true)} aria-label={`Replace the ${name} API key`}>
            Replace key
          </Button>
          <Button size="sm" variant="danger" onClick={() => setConfirming(true)} aria-label={`Remove the ${name} API key`}>
            Remove key
          </Button>
        </div>
        {confirming && (
          <ConfirmDialog
            danger
            title={`Remove the ${name} API key?`}
            body={
              inUse
                ? `Agents that use ${name} will leave their steps undone until you save a key again. Opsdesk cannot show a saved key, so keep a copy if you need it.`
                : "It is not in use while Opsdesk pays the providers. Opsdesk cannot show a saved key, so keep a copy if you need it."
            }
            confirmLabel="Remove key"
            onConfirm={() => void remove(status.provider)}
            onClose={() => setConfirming(false)}
          />
        )}
      </div>
    );
  }

  return (
    <form onSubmit={(e) => void submit(e)} className="mt-2 max-w-md">
      <Field label={`${name} API key`}>
        {(id) => (
          <div className="flex flex-wrap gap-2">
            <TextInput
              id={id}
              className="min-w-40 flex-1"
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={key}
              maxLength={400}
              aria-invalid={Boolean(error)}
              aria-describedby={error ? errorId : hintId}
              onChange={(e) => {
                setKey(e.target.value);
                setError("");
              }}
            />
            <Button type="submit" variant="primary" disabled={!key.trim() || saving}>
              {saving ? "Saving…" : "Save key"}
            </Button>
            {replacing && <Button onClick={cancel}>Cancel</Button>}
          </div>
        )}
      </Field>
      {error ? (
        <p id={errorId} role="alert" className="mt-1.5 text-caption text-bad">
          {error}
        </p>
      ) : (
        <p id={hintId} className="mt-1.5 text-caption text-ink-2">
          Kept encrypted. Opsdesk never shows a saved key again.
        </p>
      )}
    </form>
  );
}

function ProvidersSection({ settings, update }: SectionProps) {
  const providers = Object.keys(PROVIDER_LABEL) as ModelProvider[];
  const statuses = useStore((s) => s.providers);
  const flows = useStore((s) => s.flows.length > 0);
  const own = settings.billingMode === "byok";
  return (
    <SectionShell
      title="AI providers"
      summary="Which providers agents may use, and the default for new agents. An agent whose provider is switched off or not ready leaves its steps undone and says why."
    >
      <p className="mb-5 max-w-[65ch] rounded-md bg-paper px-3 py-2.5 text-caption text-ink-2">
        {own ? (
          "You pay the providers directly. Each provider your agents use needs an API key from your account with it."
        ) : (
          <>
            Opsdesk pays the providers and bills you per action, so no keys are needed. To pay the providers yourself, choose “Bring your
            own key” under{" "}
            <button
              type="button"
              className="text-accent underline underline-offset-2"
              onClick={() => navigate("/settings?section=billing")}
            >
              Usage and billing
            </button>
            .
          </>
        )}
      </p>
      <Field label="Default provider for new agents" className="max-w-72">
        {(id) => (
          <Select id={id} value={settings.defaultProvider} onChange={(e) => update({ defaultProvider: e.target.value as ModelProvider })}>
            {providers
              .filter((p) => settings.enabledProviders[p])
              .map((p) => (
                <option key={p} value={p}>
                  {PROVIDER_LABEL[p]}
                </option>
              ))}
          </Select>
        )}
      </Field>
      <ul className="mt-5 divide-y divide-line border-t border-line pt-3">
        {providers.map((p) => {
          const status = statuses.find((s) => s.provider === p);
          const on = settings.enabledProviders[p];
          return (
            <ToggleRow
              key={p}
              label={PROVIDER_LABEL[p]}
              detail={
                p === settings.defaultProvider
                  ? "Default provider. Pick another default before switching this off."
                  : "Available when configuring an agent."
              }
              checked={on}
              onChange={(next) => {
                if (!next && p === settings.defaultProvider) return;
                void update({ enabledProviders: { ...settings.enabledProviders, [p]: next } });
              }}
            >
              {/* The words carry the state: the colour only repeats it. */}
              {status && on && !status.problem && <p className="mt-1 text-caption text-ok">Ready for agents.</p>}
              {status && on && status.problem && (
                <p className="mt-1 max-w-[60ch] text-caption text-warn">
                  Not ready. {status.problem}
                  {!own && " To use your own account instead, choose “Bring your own key” under Usage and billing."}
                </p>
              )}
              {status && (own || status.hasKey) && <ProviderKey status={status} inUse={own} />}
            </ToggleRow>
          );
        })}
      </ul>
      {/* Keep these words true to what the server does: apps/api, runtime/economy.py. */}
      <div className="mt-6 border-t border-line pt-4">
        <h3 className="text-label">Which model does the work</h3>
        <p className="mt-1 max-w-[65ch] text-caption text-ink-2">
          Each provider has a smaller model that costs much less and a larger one. Opsdesk chooses for each piece of work. The smaller model
          answers questions in a chat, takes the yes-or-no decisions of a workflow, and does the steps of an agent that has no apps on a
          task with no files. The larger model does everything else: work you ask for in a chat, changes, files, and every step that can
          reach one of your apps. In a hierarchy, a lead or manager plans and checks with the larger model, and says for each part it gives
          away whether it is simple (smaller model) or difficult (larger model). A part that is sent back goes to the larger model.
          {flows && " In a flow, the larger model checks the work of the other stages."}
        </p>
      </div>
      <OpenModels />
    </SectionShell>
  );
}

function BillingSection({ settings, update }: SectionProps) {
  const canBill = useCan("billing.manage");
  const modes = [
    {
      id: "managed" as const,
      label: "Platform-managed",
      detail: "Your agents use Opsdesk's accounts with the AI providers. Nothing to set up.",
    },
    {
      id: "byok" as const,
      label: "Bring your own key",
      detail: "Your agents use your own accounts with the AI providers, and you pay them directly. Add your keys under AI providers.",
    },
  ];
  return (
    <SectionShell title="Usage and billing" summary="What your agents did in a month, against your plan, and what the AI models cost.">
      <UsagePanel />

      <fieldset className="mt-8 border-t border-line pt-5">
        <legend className="mb-2 flex items-center gap-1.5 text-label">
          Billing mode
          <Tip text="BYOK means “bring your own key”: you use your own account with the AI provider instead of the platform's." />
        </legend>
        <div className="grid gap-2 sm:grid-cols-2">
          {modes.map((mode) => {
            const checked = settings.billingMode === mode.id;
            return (
              <label
                key={mode.id}
                className={cn(
                  "flex items-start gap-3 rounded-md border px-3 py-2.5 transition-colors",
                  checked ? "border-accent bg-accent-soft/50" : "border-line-2",
                  canBill ? "cursor-pointer" : "opacity-70",
                  canBill && !checked && "hover:bg-paper",
                )}
              >
                <input
                  type="radio"
                  name="billing-mode"
                  className="mt-0.5 size-4 accent-(--color-accent)"
                  checked={checked}
                  disabled={!canBill}
                  onChange={() => void update({ billingMode: mode.id })}
                />
                <span>
                  <span className="block text-label">{mode.label}</span>
                  <span className="block text-caption text-ink-2">{mode.detail}</span>
                </span>
              </label>
            );
          })}
        </div>
        {!canBill && <p className="mt-2 text-caption text-ink-2">Only an owner can change the billing mode.</p>}
      </fieldset>
    </SectionShell>
  );
}

const KEEP_FOREVER = "none";
const KEEP_FOR: { days: number; label: string }[] = [
  { days: 90, label: "90 days" },
  { days: 365, label: "1 year" },
  { days: 1095, label: "3 years" },
  { days: 2920, label: "8 years" },
];

function FilesSection({ settings, update }: SectionProps) {
  const days = settings.fileRetentionDays;
  // A period that was set elsewhere and is not in the list is still shown as what it is.
  const options =
    days === null || KEEP_FOR.some((option) => option.days === days) ? KEEP_FOR : [...KEEP_FOR, { days, label: `${days} days` }];
  return (
    <SectionShell
      title="Files"
      summary="The files attached to tasks and sent in chats: invoices, statements, sheets. Agents read them, and people can open them."
    >
      <Field
        label="Keep files for"
        hint={
          days === null
            ? "Files stay until someone removes them from their task."
            : "After this time a file is deleted. Its name stays on the task, and what the agent read from it stays in the task's results."
        }
        className="max-w-xs"
      >
        {(id) => (
          <Select
            id={id}
            value={days === null ? KEEP_FOREVER : String(days)}
            onChange={(e) => void update({ fileRetentionDays: e.target.value === KEEP_FOREVER ? null : Number(e.target.value) })}
          >
            <option value={KEEP_FOREVER}>Until someone removes them</option>
            {options.map((option) => (
              <option key={option.days} value={option.days}>
                {option.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </SectionShell>
  );
}

export function Settings({ section }: { section?: string | null }) {
  const settings = useStore((s) => s.settings);
  const update = useStore((s) => s.updateSettings);
  const companyId = useSession((s) => s.companyId);
  const canEdit = useCan("settings.edit");
  const canAudit = useCan("audit.read");
  // The audit log is listed only for people who may read it. The API refuses the others as well.
  const sections = SECTIONS.filter((s) => s.id !== "audit" || canAudit);
  const active: SectionId = sections.some((s) => s.id === section) ? (section as SectionId) : "company";
  const props = { settings, update };

  return (
    <div className="mx-auto max-w-300 space-y-6 px-4 py-6 sm:px-6">
      <PageHeader title="Settings" summary="Shape the workspace around your business: departments, agents, wording, rules and providers." />

      {/* One column that may shrink: the row of sections scrolls inside it and does not widen the page. */}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[13rem_minmax(0,1fr)]">
        <nav aria-label="Settings sections" className="lg:sticky lg:top-6 lg:self-start">
          <ul className="quiet-scroll flex gap-0.5 overflow-x-auto max-lg:pb-1 lg:flex-col">
            {sections.map((s) => (
              <li key={s.id} className="shrink-0">
                <button
                  type="button"
                  aria-current={active === s.id ? "page" : undefined}
                  onClick={() => navigate(`/settings?section=${s.id}`)}
                  className={cn(
                    "flex h-9 w-full items-center rounded-md px-2.5 text-start text-label whitespace-nowrap transition-colors",
                    active === s.id ? "bg-paper-2 text-ink" : "font-normal text-ink-2 hover:bg-paper-2/60 hover:text-ink",
                  )}
                >
                  {s.label}
                </button>
              </li>
            ))}
          </ul>
        </nav>

        <div className="min-w-0">
          {active === "team" ? (
            <SectionShell title="Team" summary="The people who can sign in to this company, and what each of them may do.">
              <TeamPanel key={companyId} />
            </SectionShell>
          ) : active === "audit" ? (
            <SectionShell
              title="Audit log"
              summary="Every saved action in this company: who did it, when, from where, and what they were shown or changed."
            >
              <AuditPanel key={companyId} />
            </SectionShell>
          ) : active === "knowledge" ? (
            <SectionShell
              title="Knowledge"
              summary="What your agents know about this company beyond the task in front of them. They are given these notes with every task and every chat."
            >
              <KnowledgePanel key={companyId} />
            </SectionShell>
          ) : active === "improvements" ? (
            <SectionShell
              title="Improvements"
              summary="What your agents say should change so that the same obstacle does not come back. Nothing changes until an admin or owner accepts it."
            >
              <ImprovementsPanel key={companyId} />
            </SectionShell>
          ) : active === "notifications" ? (
            <SectionShell
              title="Notifications"
              summary="What Opsdesk tells you about this company, and whether it also emails you. Everything you are told stays under the bell."
            >
              <NotificationSettings key={companyId} {...props} />
            </SectionShell>
          ) : active === "integrations" ? (
            <SectionShell
              title="Integrations"
              summary="The accounts and systems your agents work in. An agent can use one only while it is connected here."
            >
              <IntegrationsPanel />
            </SectionShell>
          ) : (
            <>
              {!canEdit && (
                <p className="mb-4 rounded-lg border border-line bg-paper px-4 py-3 text-caption text-ink-2">
                  You can look at these settings. Only admins and owners can change them.
                </p>
              )}
              {/* A disabled fieldset switches off every control inside it. The API refuses the change as well. */}
              <fieldset disabled={!canEdit} className="min-w-0">
                {active === "company" && (
                  <>
                    <CompanySection />
                    <DeleteCompany />
                  </>
                )}
                {active === "departments" && <DepartmentsSection />}
                {active === "agents" && <AgentsSection />}
                {active === "statuses" && <StatusesSection {...props} />}
                {active === "rules" && <RulesSection {...props} />}
                {active === "files" && <FilesSection {...props} />}
                {active === "providers" && <ProvidersSection {...props} />}
                {active === "billing" && <BillingSection {...props} />}
              </fieldset>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
