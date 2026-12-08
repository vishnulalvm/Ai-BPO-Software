import { Plus, RotateCcw, Trash2 } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { AgentRoster } from "../components/AgentRoster";
import { StatusBadge } from "../components/Badges";
import { PageHeader } from "../components/Common";
import { TeamPanel } from "../components/TeamPanel";
import { Button, IconButton } from "../components/ui/Button";
import { Field, Progress, Select, Switch, TextInput, Tip } from "../components/ui/Fields";
import { cn, count, money } from "../lib/format";
import { navigate } from "../lib/route";
import { PROVIDER_LABEL } from "../lib/selectors";
import { useCan, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { ModelProvider, Settings as SettingsData, TaskStatus } from "../types";

type SectionId = "company" | "team" | "departments" | "agents" | "statuses" | "rules" | "notifications" | "providers" | "billing" | "demo";

const SECTIONS: { id: SectionId; label: string }[] = [
  { id: "company", label: "Company profile" },
  { id: "team", label: "Team" },
  { id: "departments", label: "Departments" },
  { id: "agents", label: "Agents" },
  { id: "statuses", label: "Task statuses" },
  { id: "rules", label: "Approval rules" },
  { id: "notifications", label: "Notifications" },
  { id: "providers", label: "AI providers" },
  { id: "billing", label: "Usage and billing" },
  { id: "demo", label: "Demo data" },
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
      <div className="min-w-0">
        <p className="text-label">{label}</p>
        {detail && <p className="mt-0.5 max-w-[60ch] text-caption text-ink-2">{detail}</p>}
        {children}
      </div>
      <Switch checked={checked} onChange={onChange} label={label} />
    </li>
  );
}

function CompanySection() {
  const company = useStore((s) => s.company);
  const update = useStore((s) => s.updateCompany);
  return (
    <SectionShell title="Company profile" summary="Shown in the company switcher and on reports. Changes save as you type.">
      <div className="grid gap-5 sm:grid-cols-2">
        <Field label="Company name">
          {(id) => <TextInput id={id} value={company.name} onChange={(e) => update({ name: e.target.value })} />}
        </Field>
        <Field label="Location">
          {(id) => <TextInput id={id} value={company.location} onChange={(e) => update({ location: e.target.value })} />}
        </Field>
        <Field label="Industry" className="sm:col-span-2">
          {(id) => <TextInput id={id} value={company.industry} onChange={(e) => update({ industry: e.target.value })} />}
        </Field>
        <Field label="Time zone">
          {(id) => <TextInput id={id} value={company.timezone} onChange={(e) => update({ timezone: e.target.value })} />}
        </Field>
        <Field label="Currency" hint="Fixed to Indian rupees in this prototype.">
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
  const toast = useStore((s) => s.toast);
  const [name, setName] = useState("");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    add(name.trim());
    toast(`${name.trim()} department added`);
    setName("");
  };

  return (
    <SectionShell title="Departments" summary="Agents are grouped by department. Rename them to match how your business is organised.">
      <ul className="divide-y divide-line">
        {departments.map((dept) => {
          const used = agents.filter((a) => a.departmentId === dept.id).length;
          return (
            <li key={dept.id} className="flex items-center gap-3 py-2 first:pt-0">
              <TextInput
                aria-label={`Name of the ${dept.name} department`}
                value={dept.name}
                onChange={(e) => rename(dept.id, e.target.value)}
                className="max-w-72"
              />
              <span className="flex-1 text-caption text-ink-2">{used ? `${used} ${used === 1 ? "agent" : "agents"}` : "No agents"}</span>
              <IconButton
                label={used ? `${dept.name} has agents and can't be removed` : `Remove ${dept.name}`}
                size="sm"
                disabled={used > 0}
                onClick={() => {
                  remove(dept.id);
                  toast(`${dept.name} department removed`, "info");
                }}
              >
                <Trash2 className="size-4" />
              </IconButton>
            </li>
          );
        })}
      </ul>
      <form onSubmit={submit} className="mt-4 flex items-end gap-2 border-t border-line pt-4">
        <Field label="New department" className="w-full max-w-72">
          {(id) => <TextInput id={id} value={name} onChange={(e) => setName(e.target.value)} placeholder="Quality control" />}
        </Field>
        <Button type="submit" icon={<Plus className="size-4" />} disabled={!name.trim()}>
          Add department
        </Button>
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
            <TextInput
              aria-label={`Label for the ${status.replace("_", " ")} status`}
              value={settings.statusLabels[status]}
              maxLength={28}
              onChange={(e) => update({ statusLabels: { ...settings.statusLabels, [status]: e.target.value } })}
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
  update: (patch: Partial<SettingsData>) => void;
}

function RulesSection({ settings, update }: SectionProps) {
  const setRule = (id: string, patch: Partial<SettingsData["approvalRules"][number]>) =>
    update({ approvalRules: settings.approvalRules.map((r) => (r.id === id ? { ...r, ...patch } : r)) });

  return (
    <SectionShell title="Approval rules" summary="When a rule matches, the agent stops and sends the task to the Approvals inbox.">
      <ul className="divide-y divide-line">
        {settings.approvalRules.map((rule) => (
          <ToggleRow
            key={rule.id}
            label={rule.label}
            detail={rule.detail}
            checked={rule.enabled}
            onChange={(enabled) => setRule(rule.id, { enabled })}
          >
            {rule.threshold !== undefined && (
              <label className="mt-2 flex items-center gap-2 text-caption text-ink-2">
                Amount in rupees
                <TextInput
                  type="number"
                  min={0}
                  step={5000}
                  disabled={!rule.enabled}
                  value={rule.threshold}
                  onChange={(e) => setRule(rule.id, { threshold: Math.max(0, Number(e.target.value) || 0) })}
                  className="num h-8 w-32"
                />
                <span className="num text-ink">{money(rule.threshold)}</span>
              </label>
            )}
          </ToggleRow>
        ))}
      </ul>
    </SectionShell>
  );
}

function NotificationsSection({ settings, update }: SectionProps) {
  const n = settings.notifications;
  const set = (patch: Partial<typeof n>) => update({ notifications: { ...n, ...patch } });
  return (
    <SectionShell title="Notifications" summary="Choose what reaches your inbox. No email is sent from the prototype.">
      <ul className="divide-y divide-line">
        <ToggleRow
          label="Approval requests"
          detail="As soon as an agent stops and needs a decision."
          checked={n.approvals}
          onChange={(approvals) => set({ approvals })}
        />
        <ToggleRow
          label="Failed tasks"
          detail="When a task stops after its retries run out."
          checked={n.failures}
          onChange={(failures) => set({ failures })}
        />
        <ToggleRow
          label="Daily digest"
          detail="A summary of the day's work at 6:00 PM."
          checked={n.dailyDigest}
          onChange={(dailyDigest) => set({ dailyDigest })}
        />
        <ToggleRow
          label="Integration alerts"
          detail="When a connection expires or stops syncing."
          checked={n.integrationAlerts}
          onChange={(integrationAlerts) => set({ integrationAlerts })}
        />
      </ul>
    </SectionShell>
  );
}

function ProvidersSection({ settings, update }: SectionProps) {
  const providers = Object.keys(PROVIDER_LABEL) as ModelProvider[];
  return (
    <SectionShell
      title="AI providers"
      summary="Which providers agents may use, and the default for new agents. The prototype never asks for API keys and makes no AI calls."
    >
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
        {providers.map((p) => (
          <ToggleRow
            key={p}
            label={PROVIDER_LABEL[p]}
            detail={
              p === settings.defaultProvider
                ? "Default provider. Pick another default before switching this off."
                : "Available when configuring an agent."
            }
            checked={settings.enabledProviders[p]}
            onChange={(on) => {
              if (!on && p === settings.defaultProvider) return;
              update({ enabledProviders: { ...settings.enabledProviders, [p]: on } });
            }}
          />
        ))}
      </ul>
    </SectionShell>
  );
}

function BillingSection({ settings, update }: SectionProps) {
  const usage = useStore((s) => s.usage);
  const pct = Math.round((usage.actionsUsed / usage.actionsLimit) * 100);
  const modes = [
    {
      id: "managed" as const,
      label: "Platform-managed",
      detail: "AI usage is included in your plan and billed per action. Nothing to set up.",
    },
    {
      id: "byok" as const,
      label: "Bring your own key",
      detail: "You connect your own provider accounts and pay them directly. Keys would be added in production, never in this prototype.",
    },
  ];
  return (
    <SectionShell title="Usage and billing" summary={`Mock usage for ${usage.periodLabel}.`}>
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <p className="tnum text-label font-normal">
          <span className="font-semibold">{count(usage.actionsUsed)}</span> of {count(usage.actionsLimit)} actions used
        </p>
        <p className="text-label font-normal text-ink-2">
          Estimated cost <span className="num font-semibold text-ink">{money(usage.cost)}</span>
        </p>
      </div>
      <div className="mt-2">
        <Progress value={pct} label="Actions used this period" />
      </div>

      <fieldset className="mt-6">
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
                  "flex cursor-pointer items-start gap-3 rounded-md border px-3 py-2.5 transition-colors",
                  checked ? "border-accent bg-accent-soft/50" : "border-line-2 hover:bg-paper",
                )}
              >
                <input
                  type="radio"
                  name="billing-mode"
                  className="mt-0.5 size-4 accent-(--color-accent)"
                  checked={checked}
                  onChange={() => update({ billingMode: mode.id })}
                />
                <span>
                  <span className="block text-label">{mode.label}</span>
                  <span className="block text-caption text-ink-2">{mode.detail}</span>
                </span>
              </label>
            );
          })}
        </div>
      </fieldset>
    </SectionShell>
  );
}

function DemoSection({ onReset }: { onReset: () => void }) {
  return (
    <SectionShell title="Demo data" summary="Your changes are saved in this browser's local storage. Nothing is stored on a server.">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <p className="max-w-[60ch] text-label font-normal text-ink-2">
          Resetting restores the original agents, tasks, approvals, integrations and settings for Northstar Distribution.
        </p>
        <Button variant="danger" icon={<RotateCcw className="size-4" />} onClick={onReset}>
          Reset demo data
        </Button>
      </div>
    </SectionShell>
  );
}

export function Settings({ section, onReset }: { section?: string | null; onReset: () => void }) {
  const settings = useStore((s) => s.settings);
  const update = useStore((s) => s.updateSettings);
  // The team lives on the server, so the section needs sign-in. The demo has no team to manage.
  const signedIn = useSession((s) => s.status === "ready");
  const companyId = useSession((s) => s.companyId);
  const canEdit = useCan("settings.edit");
  const sections = SECTIONS.filter((s) => s.id !== "team" || signedIn);
  const active: SectionId = sections.some((s) => s.id === section) ? (section as SectionId) : "company";
  const props = { settings, update };

  return (
    <div className="mx-auto max-w-300 space-y-6 px-4 py-6 sm:px-6">
      <PageHeader
        title="Settings"
        summary="Shape the workspace around your business: departments, agents, wording, rules and providers. Everything here is local demo state."
      />

      <div className="grid gap-6 lg:grid-cols-[13rem_minmax(0,1fr)]">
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
          ) : (
            <>
              {!canEdit && (
                <p className="mb-4 rounded-lg border border-line bg-paper px-4 py-3 text-caption text-ink-2">
                  You can look at these settings. Only admins and owners can change them.
                </p>
              )}
              {/* A disabled fieldset switches off every control inside it. The API refuses the change as well. */}
              <fieldset disabled={!canEdit} className="min-w-0">
                {active === "company" && <CompanySection />}
                {active === "departments" && <DepartmentsSection />}
                {active === "agents" && <AgentsSection />}
                {active === "statuses" && <StatusesSection {...props} />}
                {active === "rules" && <RulesSection {...props} />}
                {active === "notifications" && <NotificationsSection {...props} />}
                {active === "providers" && <ProvidersSection {...props} />}
                {active === "billing" && <BillingSection {...props} />}
                {active === "demo" && <DemoSection onReset={onReset} />}
              </fieldset>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
