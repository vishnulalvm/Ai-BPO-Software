import { useId, useState } from "react";
import { deleteCompany } from "../api/writes";
import { errorMessage } from "../lib/api";
import { useCan, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { Button } from "./ui/Button";
import { TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

/** The same rule as the server's (`same_name`): the name as it is written, give or take capitals and spaces. */
const same = (typed: string, name: string) =>
  typed.trim().replace(/\s+/g, " ").toLowerCase() === name.trim().replace(/\s+/g, " ").toLowerCase();

function DeleteDialog({ name, onClose }: { name: string; onClose: () => void }) {
  const toast = useStore((s) => s.toast);
  const reloadSession = useSession((s) => s.load);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const inputId = useId();
  const problemId = useId();

  const remove = async () => {
    setBusy(true);
    setProblem("");
    try {
      await deleteCompany(typed);
    } catch (failure) {
      setProblem(errorMessage(failure));
      setBusy(false);
      return;
    }
    toast(`${name} was deleted`, "info");
    // The account knows what is left: another company, or none yet.
    await reloadSession();
  };

  return (
    <Modal
      title={`Delete ${name}?`}
      onClose={busy ? () => undefined : onClose}
      width="sm"
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="danger" disabled={busy || !same(typed, name)} onClick={() => void remove()}>
            {busy ? "Deleting…" : "Delete company"}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="text-body text-ink-2">
          This deletes the company for everyone in it: its agents, tasks, chats, files, notes, connections and audit log. Nothing is kept,
          and you can't undo this.
        </p>
        <p className="text-body text-ink-2">People keep their sign-in and any other company they are in.</p>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={inputId} className="text-label text-ink">
            Type the company's name to confirm
          </label>
          <TextInput
            id={inputId}
            data-autofocus
            value={typed}
            placeholder={name}
            autoComplete="off"
            aria-describedby={problem ? problemId : undefined}
            onChange={(e) => setTyped(e.target.value)}
          />
          {problem && (
            <p id={problemId} role="alert" className="text-caption text-bad">
              {problem}
            </p>
          )}
        </div>
      </div>
    </Modal>
  );
}

/** Settings, Company profile: where an owner deletes the company. Nothing for anyone else. */
export function DeleteCompany() {
  const mayDelete = useCan("company.delete");
  const name = useStore((s) => s.company.name);
  const [asking, setAsking] = useState(false);
  if (!mayDelete) return null;
  return (
    <section aria-labelledby="delete-company" className="mt-6 rounded-lg border border-line bg-surface">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 px-5 py-4">
        <div className="min-w-0 flex-1 basis-72">
          <h2 id="delete-company" className="text-heading">
            Delete this company
          </h2>
          <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">
            Removes {name} and everything in it, for everyone. Use it when the company no longer needs Opsdesk. It can't be undone.
          </p>
        </div>
        <Button variant="danger" onClick={() => setAsking(true)}>
          Delete company
        </Button>
      </div>
      {asking && <DeleteDialog name={name} onClose={() => setAsking(false)} />}
    </section>
  );
}
