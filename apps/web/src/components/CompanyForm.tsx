import { useState, type FormEvent, type ReactNode } from "react";
import { errorMessage } from "../lib/api";
import { useSession } from "../store/useSession";
import { Button } from "./ui/Button";
import { Field, TextInput } from "./ui/Fields";

/** The name form, shared by the first-run screen and the "new company" dialog. */
export function CompanyForm({ submitLabel, onCreated, footer }: { submitLabel: string; onCreated?: () => void; footer?: ReactNode }) {
  const createCompany = useSession((s) => s.createCompany);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed.length < 2) {
      setError("Enter the company's name, at least 2 characters.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await createCompany(trimmed);
      onCreated?.();
    } catch (failure) {
      setError(errorMessage(failure));
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-5">
      <Field label="Company name" hint="The name your team knows it by. You can change it later in Settings.">
        {(id) => (
          <TextInput
            id={id}
            data-autofocus
            value={name}
            maxLength={120}
            autoComplete="organization"
            aria-invalid={error ? true : undefined}
            onChange={(e) => setName(e.target.value)}
          />
        )}
      </Field>
      {error && (
        <p role="alert" className="-mt-2 text-caption text-bad">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        {footer ?? <span />}
        <Button type="submit" variant="primary" disabled={saving}>
          {saving ? "Creating…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}
