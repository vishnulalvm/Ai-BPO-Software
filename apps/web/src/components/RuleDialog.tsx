import { Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { APPROVER_LABEL, APPROVERS, KIND_LABEL, KINDS, PARTIES, PARTY_LABEL } from "../lib/approvals";
import type { Saved } from "../store/useStore";
import type { ActionKind, ApprovalRule, Approver, PartyMatch } from "../types";
import { ConfirmDialog } from "./Common";
import { Button } from "./ui/Button";
import { Field, Select, Textarea, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

type Draft = Omit<ApprovalRule, "id">;

const EMPTY: Draft = {
  label: "",
  detail: "",
  enabled: true,
  actions: [],
  parties: "any",
  partyNames: [],
  approver: "manager",
  approvalsNeeded: 1,
};

interface RuleDialogProps {
  /** The rule to change. Left out: a new rule. */
  rule?: ApprovalRule;
  onSave: (rule: Draft) => Promise<Saved<unknown>>;
  onRemove?: () => Promise<Saved>;
  onClose: () => void;
}

/** One approval rule: what it is about, and who decides a request it makes. */
export function RuleDialog({ rule, onSave, onRemove, onClose }: RuleDialogProps) {
  const [draft, setDraft] = useState<Draft>(rule ?? EMPTY);
  const [amount, setAmount] = useState(rule?.threshold === undefined ? "" : String(rule.threshold));
  const [names, setNames] = useState((rule?.partyNames ?? []).join("\n"));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState(false);
  const formId = useId();
  const set = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }));
    setError("");
  };
  const listed = draft.parties === "listed" || draft.parties === "unlisted";

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const label = draft.label.trim();
    const partyNames = listed
      ? names
          .split("\n")
          .map((name) => name.trim())
          .filter(Boolean)
      : [];
    const threshold = amount.trim() === "" ? undefined : Number(amount);
    if (label.length < 2) return setError("Give the rule a name of at least 2 characters.");
    if (threshold !== undefined && !(Number.isFinite(threshold) && threshold >= 0))
      return setError("Enter an amount of 0 or more, or leave it empty.");
    if (listed && partyNames.length === 0) return setError("Add at least one name to the list.");
    setSaving(true);
    const saved = await onSave({ ...draft, label, detail: draft.detail.trim(), threshold, partyNames });
    setSaving(false);
    if (saved.ok) onClose();
    else setError(saved.message);
  };

  if (removing && rule && onRemove) {
    return (
      <ConfirmDialog
        title={`Remove the rule “${rule.label}”?`}
        body="Agents stop asking because of this rule. Requests it has already made stay as they are."
        confirmLabel="Remove rule"
        danger
        onConfirm={() => void onRemove().then((saved) => saved.ok && onClose())}
        onClose={() => setRemoving(false)}
      />
    );
  }

  return (
    <Modal
      title={rule ? "Edit approval rule" : "Add an approval rule"}
      description="An action that matches every part of the rule waits for a person. A part you leave open is not asked."
      onClose={onClose}
      footer={
        <>
          {rule && onRemove && (
            <Button variant="danger" className="me-auto" icon={<Trash2 className="size-4" />} onClick={() => setRemoving(true)}>
              Remove rule
            </Button>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form={formId} disabled={saving}>
            {rule ? "Save rule" : "Add rule"}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={(event) => void submit(event)} className="space-y-5" noValidate>
        <Field label="Name">
          {(id) => <TextInput id={id} value={draft.label} maxLength={80} onChange={(e) => set({ label: e.target.value })} />}
        </Field>
        <Field label="Description" optional>
          {(id) => <TextInput id={id} value={draft.detail} maxLength={200} onChange={(e) => set({ detail: e.target.value })} />}
        </Field>

        <fieldset>
          <legend className="text-label text-ink">Kinds of action</legend>
          <p className="mt-0.5 text-caption text-ink-2">Leave all clear for every change an agent makes outside Opsdesk.</p>
          <div className="mt-2 grid gap-x-6 gap-y-2 sm:grid-cols-2">
            {KINDS.map((kind) => (
              <label key={kind} className="flex items-center gap-2 text-body text-ink">
                <input
                  type="checkbox"
                  className="size-4 accent-accent"
                  checked={draft.actions.includes(kind)}
                  onChange={(e) => set({ actions: toggled(draft.actions, kind, e.target.checked) })}
                />
                {KIND_LABEL[kind]}
              </label>
            ))}
          </div>
        </fieldset>

        <Field
          label="Only above this amount, in rupees"
          optional
          hint="Leave empty to apply at any amount. Emails and spreadsheet changes have no amount."
        >
          {(id) => (
            <TextInput
              id={id}
              type="number"
              min={0}
              step={5000}
              className="num sm:w-48"
              value={amount}
              onChange={(e) => {
                setAmount(e.target.value);
                setError("");
              }}
            />
          )}
        </Field>

        <Field label="Who is on the other side">
          {(id) => (
            <Select id={id} value={draft.parties} onChange={(e) => set({ parties: e.target.value as PartyMatch })}>
              {PARTIES.map((match) => (
                <option key={match} value={match}>
                  {PARTY_LABEL[match]}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {listed && (
          <Field
            label="Names on the list"
            hint="One per line: a vendor or customer as the books name it, an email address, or a domain such as example.com."
          >
            {(id) => (
              <Textarea
                id={id}
                className="min-h-24"
                value={names}
                onChange={(e) => {
                  setNames(e.target.value);
                  setError("");
                }}
              />
            )}
          </Field>
        )}

        <Field label="Who decides">
          {(id) => (
            <Select id={id} value={draft.approver} onChange={(e) => set({ approver: e.target.value as Approver })}>
              {APPROVERS.map((approver) => (
                <option key={approver} value={approver}>
                  {APPROVER_LABEL[approver]}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <label className="flex items-start gap-2 text-body text-ink">
          <input
            type="checkbox"
            className="mt-0.5 size-4 accent-accent"
            checked={draft.approvalsNeeded === 2}
            onChange={(e) => set({ approvalsNeeded: e.target.checked ? 2 : 1 })}
          />
          <span>
            Two people must approve
            <span className="block text-caption text-ink-2">One rejection is enough to reject.</span>
          </span>
        </label>

        {error && (
          <p role="alert" className="text-caption text-bad">
            {error}
          </p>
        )}
      </form>
    </Modal>
  );
}

function toggled(actions: ActionKind[], kind: ActionKind, on: boolean): ActionKind[] {
  return KINDS.filter((one) => (one === kind ? on : actions.includes(one)));
}
