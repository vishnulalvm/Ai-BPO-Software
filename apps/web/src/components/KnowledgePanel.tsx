import { BookOpen, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { toNote } from "../api/adapt";
import { createNote, decideNote, removeNote, updateNote } from "../api/writes";
import { client, errorMessage, unwrap } from "../lib/api";
import { count, pluralize, relative } from "../lib/format";
import { useCan } from "../store/useSession";
import { useStore, type Saved } from "../store/useStore";
import type { Agent, KnowledgeNote } from "../types";
import { EmptyState } from "./Common";
import { NoteDialog, type NoteDraft } from "./NoteDialog";
import { Button } from "./ui/Button";

type Loaded = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; notes: KnowledgeNote[]; limit: number };

async function fetchNotes(): Promise<Loaded> {
  try {
    const list = await unwrap(client.GET("/api/v1/knowledge"));
    return { state: "ready", notes: list.items.map(toNote), limit: list.limit };
  } catch (failure) {
    return { state: "failed", message: errorMessage(failure) };
  }
}

/** Which agents are given the note. */
const givenTo = (note: KnowledgeNote, agents: Agent[]) => {
  if (!note.agentId) return "Every agent";
  return `${agents.find((agent) => agent.id === note.agentId)?.name ?? "One agent"} only`;
};

const nameOf = (agentId: string | undefined, agents: Agent[]) => agents.find((agent) => agent.id === agentId)?.name ?? "An agent";

/** Where a note came from, and how much it has been used. */
function facts(note: KnowledgeNote, agents: Agent[]) {
  const from = note.createdBy ? `Written by ${note.createdBy}` : `Suggested by ${nameOf(note.suggestedById, agents)}`;
  const used =
    note.used > 0 && note.lastUsedAt
      ? `Given to agents ${pluralize(note.used, "time")}, last ${relative(note.lastUsedAt).toLowerCase()}`
      : "Not given to an agent yet";
  return `${givenTo(note, agents)}. ${from}. ${used}.`;
}

/** What an agent's suggestion came out of. */
function origin(note: KnowledgeNote, agents: Agent[]) {
  const work = note.taskRef ? ` while working on ${note.taskRef}` : " in a chat";
  return `${nameOf(note.suggestedById, agents)}${work}, ${relative(note.createdAt).toLowerCase()}. For ${givenTo(note, agents).toLowerCase()}.`;
}

/**
 * Settings, Knowledge: the notes agents are given, and the ones agents suggested that wait for a person.
 * Remount it when the company changes.
 */
export function KnowledgePanel() {
  const canEdit = useCan("agents.edit");
  const agents = useStore((s) => s.agents);
  const toast = useStore((s) => s.toast);
  const [data, setData] = useState<Loaded>({ state: "loading" });
  /** The note in the dialog. "new": a note that does not exist yet. */
  const [editing, setEditing] = useState<KnowledgeNote | "new" | null>(null);
  const [deciding, setDeciding] = useState<string | null>(null);

  // Bumped after every change, so the list always shows what the server holds.
  const [version, setVersion] = useState(0);
  const reload = () => setVersion((v) => v + 1);
  // An agent suggested a note, or someone else changed one: read the list again.
  const changedElsewhere = useStore((s) => s.knowledgeChanges);

  useEffect(() => {
    let stale = false;
    void fetchNotes().then((result) => {
      if (!stale) setData(result);
    });
    return () => {
      stale = true;
    };
  }, [version, changedElsewhere]);

  /** Runs a change and says how it went. The dialog keeps its input when it failed. */
  const saving = async (change: () => Promise<unknown>, done: string): Promise<Saved<unknown>> => {
    try {
      const value = await change();
      toast(done);
      reload();
      return { ok: true, value };
    } catch (failure) {
      return { ok: false, message: errorMessage(failure), error: failure };
    }
  };

  const save = (draft: NoteDraft) =>
    editing && editing !== "new"
      ? saving(() => updateNote(editing.id, draft), "Note saved")
      : saving(() => createNote(draft), "Note added. Agents are given it from their next step on.");

  const decide = async (note: KnowledgeNote, approve: boolean) => {
    setDeciding(note.id);
    const saved = await saving(
      () => decideNote(note.id, approve),
      approve ? "Note approved. Agents are given it from their next step on." : "Suggestion rejected",
    );
    setDeciding(null);
    if (!saved.ok) {
      toast(saved.message, "failure");
      reload();
    }
  };

  if (data.state === "loading") {
    return (
      <p role="status" className="text-body text-ink-2">
        Loading the notes…
      </p>
    );
  }
  if (data.state === "failed") {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p role="alert" className="text-body text-ink-2">
          We couldn't load the notes. {data.message}
        </p>
        <Button onClick={reload}>Try again</Button>
      </div>
    );
  }

  const suggested = data.notes.filter((note) => note.status === "suggested");
  const approved = data.notes.filter((note) => note.status === "approved");
  const full = approved.length >= data.limit;
  const addButton = canEdit && (
    <Button variant="primary" icon={<Plus className="size-4" />} disabled={full} onClick={() => setEditing("new")}>
      Add note
    </Button>
  );

  return (
    <div className="flex flex-col gap-8">
      {suggested.length > 0 && (
        <section aria-labelledby="suggested-notes">
          <h3 id="suggested-notes" className="text-label">
            Suggested by agents
          </h3>
          <p className="mt-0.5 max-w-[65ch] text-caption text-ink-2">
            An agent wrote these down while it worked. No agent is given one until {canEdit ? "you approve" : "an admin approves"} it.
          </p>
          <ul aria-label="Suggested notes" className="mt-3 divide-y divide-line rounded-lg border border-line">
            {suggested.map((note) => (
              <li key={note.id} className="flex flex-wrap items-start gap-x-6 gap-y-3 p-4">
                <div className="min-w-0 flex-1 basis-72">
                  <p className="text-label break-words">{note.title}</p>
                  <p className="mt-1 max-w-[65ch] text-body break-words whitespace-pre-line text-ink">{note.text}</p>
                  <p className="mt-2 text-caption text-ink-2">{origin(note, agents)}</p>
                </div>
                {canEdit && (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={deciding === note.id || full}
                      aria-label={`Approve “${note.title}”`}
                      onClick={() => void decide(note, true)}
                    >
                      Approve
                    </Button>
                    <Button
                      size="sm"
                      disabled={deciding === note.id}
                      aria-label={`Reject “${note.title}”`}
                      onClick={() => void decide(note, false)}
                    >
                      Reject
                    </Button>
                    <Button size="sm" aria-label={`Edit “${note.title}”`} onClick={() => setEditing(note)}>
                      Edit
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby="approved-notes">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 id="approved-notes" className="text-label">
              Notes agents are given
            </h3>
            <p className="num mt-0.5 text-caption text-ink-2">
              {count(approved.length)} of {count(data.limit)}
              {full && ". Remove one before you add another."}
            </p>
          </div>
          {approved.length > 0 && addButton}
        </div>
        {approved.length === 0 ? (
          <EmptyState
            icon={<BookOpen />}
            title="No notes yet"
            body={
              canEdit
                ? "Write down what agents should know for every task: how you pay vendors, who decides what, how you name things."
                : "Notes an admin or owner writes for the agents will show up here."
            }
            action={addButton || undefined}
          />
        ) : (
          <ul aria-label="Notes" className="mt-3 divide-y divide-line">
            {approved.map((note) => (
              <li key={note.id} className="flex flex-wrap items-start gap-x-6 gap-y-2 py-4 last:pb-0">
                <div className="min-w-0 flex-1 basis-72">
                  <p className="text-label break-words">{note.title}</p>
                  <p className="mt-1 max-w-[65ch] text-body break-words whitespace-pre-line text-ink">{note.text}</p>
                  <p className="mt-2 text-caption text-ink-2">{facts(note, agents)}</p>
                </div>
                {canEdit && (
                  <Button size="sm" aria-label={`Edit “${note.title}”`} onClick={() => setEditing(note)}>
                    Edit
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {editing && (
        <NoteDialog
          note={editing === "new" ? undefined : editing}
          agents={agents}
          onSave={save}
          onRemove={editing === "new" ? undefined : () => saving(() => removeNote(editing.id), "Note removed")}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}
