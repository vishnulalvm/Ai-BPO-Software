import { NotebookPen, Paperclip, Plus } from "lucide-react";
import { useRef, useState } from "react";
import { toNote } from "../api/adapt";
import { createNote, removeNote, updateNote } from "../api/writes";
import { client, errorMessage, unwrap } from "../lib/api";
import { ACCEPT, ACCEPTED } from "../lib/files";
import { cn, count, pluralize } from "../lib/format";
import { useFileDrop } from "../lib/useFileDrop";
import { useListing } from "../lib/useListing";
import type { Uploads } from "../lib/useUploads";
import { useCan } from "../store/useSession";
import { useStore, type Saved } from "../store/useStore";
import type { Attachment, KnowledgeNote } from "../types";
import { ListingState } from "./Common";
import { FileCard, UploadTray } from "./Files";
import { NoteDialog, type NoteDraft } from "./NoteDialog";
import { Button } from "./ui/Button";

/** How many files stay with one agent (`modules/agents/schemas.py`). */
export const AGENT_FILES_MAX = 20;

interface AgentFilesProps {
  /** The files the agent has. */
  files: Attachment[];
  onChange: (files: Attachment[]) => void;
  /** New ones, on their way or ready. They are the agent's once it is saved. */
  uploads: Uploads;
}

/** Files the agent can open in every task and every chat: a price list, a policy, a sample. */
export function AgentFiles({ files, onChange, uploads }: AgentFilesProps) {
  const picker = useRef<HTMLInputElement>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const add = (picked: FileList | File[] | null) => setRefused(uploads.add(picked));
  const drop = useFileDrop(add);
  const total = files.length + uploads.uploads.filter((upload) => upload.state !== "failed").length;
  const full = total >= AGENT_FILES_MAX;

  return (
    <div
      {...drop.handlers}
      className={cn("space-y-3 rounded-lg border border-dashed px-4 py-4", drop.over ? "border-accent bg-accent-soft" : "border-line-2")}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Button size="sm" icon={<Paperclip className="size-3.5" />} disabled={full} onClick={() => picker.current?.click()}>
          Add files
        </Button>
        <p className="text-caption text-ink-2">
          {total === 0 ? `Or drop them here. ${ACCEPTED}.` : `${count(total)} of ${count(AGENT_FILES_MAX)}. You can drop files here too.`}
        </p>
      </div>
      <input
        ref={picker}
        type="file"
        multiple
        hidden
        aria-label="Files for this agent"
        accept={ACCEPT}
        onChange={(e) => {
          add(e.target.files);
          e.target.value = "";
        }}
      />
      {refused && (
        <p role="alert" className="text-caption text-bad">
          {refused}
        </p>
      )}
      {files.length > 0 && (
        <ul aria-label="Files this agent has" className="flex flex-wrap gap-1.5">
          {files.map((file) => (
            <li key={file.id} className="max-w-full min-w-0">
              <FileCard file={file} onRemove={() => onChange(files.filter((one) => one.id !== file.id))} />
            </li>
          ))}
        </ul>
      )}
      <UploadTray uploads={uploads.uploads} onRemove={uploads.remove} />
    </div>
  );
}

const readNotes = async () => {
  const list = await unwrap(client.GET("/api/v1/knowledge"));
  return { notes: list.items.map(toNote).filter((note) => note.status === "approved"), limit: list.limit };
};

/** The notes this agent is given with every task: the ones for it alone, and how many are for everybody. */
export function AgentNotes({ agentId }: { agentId?: string }) {
  const canEdit = useCan("agents.edit");
  const agents = useStore((s) => s.agents);
  const toast = useStore((s) => s.toast);
  const changes = useStore((s) => s.knowledgeChanges);
  const { listing, reload } = useListing(readNotes, changes);
  const [editing, setEditing] = useState<KnowledgeNote | "new" | null>(null);

  if (listing.state !== "ready")
    return <ListingState what="the notes" message={listing.state === "failed" ? listing.message : undefined} onRetry={reload} />;
  const { notes, limit } = listing.value;
  const mine = notes.filter((note) => agentId !== undefined && note.agentId === agentId);
  const shared = notes.filter((note) => !note.agentId).length;
  const full = notes.length >= limit;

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

  return (
    <div className="space-y-3">
      {mine.length > 0 && (
        <ul aria-label="Notes for this agent" className="divide-y divide-line rounded-lg border border-line">
          {mine.map((note) => (
            <li key={note.id} className="flex items-start gap-3 px-3 py-2.5">
              <div className="min-w-0 flex-1">
                <p className="text-label break-words">{note.title}</p>
                <p className="mt-0.5 line-clamp-3 text-caption break-words whitespace-pre-line text-ink-2">{note.text}</p>
              </div>
              {canEdit && (
                <Button size="sm" variant="ghost" aria-label={`Edit “${note.title}”`} onClick={() => setEditing(note)}>
                  Edit
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {canEdit && agentId !== undefined && (
          <Button size="sm" icon={<Plus className="size-3.5" />} disabled={full} onClick={() => setEditing("new")}>
            Add a note
          </Button>
        )}
        <p className="flex items-center gap-1.5 text-caption text-ink-2">
          {mine.length === 0 && <NotebookPen className="size-3.5 shrink-0" aria-hidden="true" />}
          {agentId === undefined
            ? "Create the agent first. Then you can write notes for it here."
            : mine.length === 0
              ? "No notes for this agent alone yet."
              : `${pluralize(mine.length, "note")} for this agent alone.`}
          {shared > 0 && ` It is also given the ${pluralize(shared, "note")} every agent has, under Settings, Knowledge.`}
        </p>
      </div>
      {editing && (
        <NoteDialog
          note={editing === "new" ? undefined : editing}
          forAgent={agentId}
          agents={agents}
          onSave={save}
          onRemove={editing === "new" ? undefined : () => saving(() => removeNote(editing.id), "Note removed")}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}
