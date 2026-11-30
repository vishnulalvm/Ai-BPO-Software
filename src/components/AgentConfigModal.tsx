import { useState, type FormEvent } from "react";
import { cn } from "../lib/format";
import { HUES, POLICY_HELP, POLICY_LABEL, PROVIDER_LABEL } from "../lib/selectors";
import { useStore, type AgentDraft } from "../store/useStore";
import type { AgentHue, AgentIconKey, ApprovalPolicy, ModelProvider } from "../types";
import { AGENT_ICONS, AGENT_ICON_LABEL, AgentMark } from "./Badges";
import { Button } from "./ui/Button";
import { Field, Select, Switch, Textarea, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

interface AgentConfigModalProps {
  /** Omit to add a new agent. */
  agentId?: string;
  onClose: () => void;
}

/** Add or edit an agent. Everything here is mock configuration held in local state. */
export function AgentConfigModal({ agentId, onClose }: AgentConfigModalProps) {
  const existing = useStore((s) => s.agents.find((a) => a.id === agentId));
  const departments = useStore((s) => s.company.departments);
  const integrations = useStore((s) => s.integrations);
  const settings = useStore((s) => s.settings);
  const addAgent = useStore((s) => s.addAgent);
  const updateAgent = useStore((s) => s.updateAgent);
  const toast = useStore((s) => s.toast);

  const [draft, setDraft] = useState<AgentDraft>(() => ({
    name: existing?.name ?? "",
    description: existing?.description ?? "",
    departmentId: existing?.departmentId ?? departments[0]?.id ?? "",
    enabled: existing?.enabled ?? true,
    provider: existing?.provider ?? settings.defaultProvider,
    approvalPolicy: existing?.approvalPolicy ?? "selected",
    tools: existing?.tools ?? [],
    icon: existing?.icon ?? "file",
    hue: existing?.hue ?? "slate",
  }));
  const [error, setError] = useState("");
  const patch = (p: Partial<AgentDraft>) => setDraft((d) => ({ ...d, ...p }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!draft.name.trim()) {
      setError("Give the agent a name, for example “Returns Agent”.");
      return;
    }
    const clean = { ...draft, name: draft.name.trim(), description: draft.description.trim() };
    if (existing) {
      updateAgent(existing.id, clean);
      toast(`${clean.name} updated`);
    } else {
      addAgent(clean);
    }
    onClose();
  };

  const formId = "agent-config-form";

  return (
    <Modal
      title={existing ? `Edit ${existing.name}` : "Add an agent"}
      description="Demo configuration. Changes are saved in this browser only and no API keys are needed."
      onClose={onClose}
      width="lg"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form={formId}>
            {existing ? "Save changes" : "Add agent"}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} className="grid gap-5 sm:grid-cols-2">
        <Field label="Agent name" className="sm:col-span-2">
          {(id) => (
            <>
              <TextInput
                id={id}
                data-autofocus
                value={draft.name}
                onChange={(e) => {
                  patch({ name: e.target.value });
                  setError("");
                }}
                aria-invalid={Boolean(error)}
                placeholder="Returns Agent"
              />
              {error && <p className="text-caption text-bad">{error}</p>}
            </>
          )}
        </Field>

        <Field label="Description" className="sm:col-span-2" hint="One or two sentences about what this agent does.">
          {(id) => <Textarea id={id} value={draft.description} onChange={(e) => patch({ description: e.target.value })} />}
        </Field>

        <Field label="Department">
          {(id) => (
            <Select id={id} value={draft.departmentId} onChange={(e) => patch({ departmentId: e.target.value })}>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          )}
        </Field>

        <Field label="Model provider" tip="Which AI provider this agent would use in production. The prototype makes no AI calls.">
          {(id) => (
            <Select id={id} value={draft.provider} onChange={(e) => patch({ provider: e.target.value as ModelProvider })}>
              {(Object.keys(PROVIDER_LABEL) as ModelProvider[]).map((p) => (
                <option key={p} value={p} disabled={!settings.enabledProviders[p] && p !== draft.provider}>
                  {PROVIDER_LABEL[p]}
                  {!settings.enabledProviders[p] ? " (off in Settings)" : ""}
                </option>
              ))}
            </Select>
          )}
        </Field>

        <fieldset className="sm:col-span-2">
          <legend className="mb-1.5 text-label">Approval policy</legend>
          <div className="grid gap-2">
            {(Object.keys(POLICY_LABEL) as ApprovalPolicy[]).map((policy) => {
              const checked = draft.approvalPolicy === policy;
              return (
                <label
                  key={policy}
                  className={cn(
                    "flex cursor-pointer items-start gap-3 rounded-md border px-3 py-2.5 transition-colors",
                    checked ? "border-accent bg-accent-soft/50" : "border-line-2 hover:bg-paper",
                  )}
                >
                  <input
                    type="radio"
                    name="approval-policy"
                    className="mt-0.5 size-4 accent-(--color-accent)"
                    checked={checked}
                    onChange={() => patch({ approvalPolicy: policy })}
                  />
                  <span>
                    <span className="block text-label">{POLICY_LABEL[policy]}</span>
                    <span className="block text-caption text-ink-2">{POLICY_HELP[policy]}</span>
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>

        <fieldset className="sm:col-span-2">
          <legend className="mb-1.5 text-label">Connected tools</legend>
          <div className="grid gap-x-4 sm:grid-cols-2">
            {integrations.map((tool) => {
              const checked = draft.tools.includes(tool.id);
              return (
                <label key={tool.id} className="flex cursor-pointer items-center gap-2.5 border-b border-line py-2">
                  <input
                    type="checkbox"
                    className="size-4 accent-(--color-accent)"
                    checked={checked}
                    onChange={() => patch({ tools: checked ? draft.tools.filter((t) => t !== tool.id) : [...draft.tools, tool.id] })}
                  />
                  <span className="flex-1 text-label font-normal">{tool.name}</span>
                  {tool.status !== "connected" && (
                    <span className="text-caption text-ink-2">{tool.status === "attention" ? "Needs attention" : "Not connected"}</span>
                  )}
                </label>
              );
            })}
          </div>
        </fieldset>

        <fieldset className="sm:col-span-2">
          <legend className="mb-1.5 text-label">Icon and colour</legend>
          <div className="flex flex-wrap items-center gap-4">
            <AgentMark agent={draft} size="lg" />
            <div className="flex flex-col gap-2">
              <div className="flex flex-wrap gap-1" role="radiogroup" aria-label="Icon">
                {(Object.keys(AGENT_ICONS) as AgentIconKey[]).map((key) => {
                  const Icon = AGENT_ICONS[key];
                  return (
                    <button
                      key={key}
                      type="button"
                      role="radio"
                      aria-checked={draft.icon === key}
                      aria-label={AGENT_ICON_LABEL[key]}
                      title={AGENT_ICON_LABEL[key]}
                      onClick={() => patch({ icon: key })}
                      className={cn(
                        "flex size-8 items-center justify-center rounded-md border transition-colors",
                        draft.icon === key ? "border-accent bg-accent-soft text-accent" : "border-transparent text-ink-2 hover:bg-paper-2",
                      )}
                    >
                      <Icon className="size-4" />
                    </button>
                  );
                })}
              </div>
              <div className="flex flex-wrap gap-2 ps-1.5" role="radiogroup" aria-label="Colour">
                {(Object.keys(HUES) as AgentHue[]).map((hue) => (
                  <button
                    key={hue}
                    type="button"
                    role="radio"
                    aria-checked={draft.hue === hue}
                    aria-label={HUES[hue].label}
                    title={HUES[hue].label}
                    onClick={() => patch({ hue })}
                    className={cn("size-5 rounded-full outline-offset-2", draft.hue === hue && "outline-2 outline-ink")}
                    style={{ background: HUES[hue].fg }}
                  />
                ))}
              </div>
            </div>
          </div>
        </fieldset>

        <div className="flex items-center justify-between gap-4 rounded-md border border-line px-3 py-2.5 sm:col-span-2">
          <div>
            <p className="text-label">Enabled</p>
            <p className="text-caption text-ink-2">A disabled agent is hidden from the workspace and takes no new tasks.</p>
          </div>
          <Switch checked={draft.enabled} onChange={(enabled) => patch({ enabled })} label="Agent enabled" />
        </div>
      </form>
    </Modal>
  );
}
