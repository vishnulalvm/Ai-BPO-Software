import { Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import type { Saved } from "../store/useStore";
import type { Agent, KnowledgeNote } from "../types";
import { ConfirmDialog } from "./Common";
import { Button } from "./ui/Button";
import { Field, Select, Textarea, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

/** The server's limits (`modules/knowledge/schemas.py`). */
export const NOTE_TITLE_MAX = 120;
export const NOTE_TEXT_MAX = 1500;

export interface NoteDraft {
  title: string;
  text: string;
  /** The one agent the note is for. Null: every agent. */
  agentId: string | null;
}

interface NoteDialogProps {
  /** The note to change. Left out: a new note. */
  note?: KnowledgeNote;
  /** Who a new note is for at first: an agent's id. Left out: every agent. */
  forAgent?: string;
  agents: Agent[];
  onSave: (draft: NoteDraft) => Promise<Saved<unknown>>;
  onRemove?: () => Promise<Saved<unknown>>;
  onClose: () => void;
}

/** One note of the company's knowledge: what it says and which agents are given it. */
export function NoteDialog({ note, forAgent, agents, onSave, onRemove, onClose }: NoteDialogProps) {
  const [title, setTitle] = useState(note?.title ?? "");
  const [text, setText] = useState(note?.text ?? "");
  const [agentId, setAgentId] = useState((note ? note.agentId : forAgent) ?? "");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState(false);
  const formId = useId();
  const suggested = note?.status === "suggested";

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return setError("Give the note a title.");
    if (!text.trim()) return setError("Write the note.");
    setSaving(true);
    const saved = await onSave({ title: title.trim(), text: text.trim(), agentId: agentId || null });
    setSaving(false);
    if (saved.ok) onClose();
    else setError(saved.message);
  };

  if (removing && note && onRemove) {
    return (
      <ConfirmDialog
        title={`Remove the note “${note.title}”?`}
        body="Agents are no longer given it, from their next step on. You can't undo this."
        confirmLabel="Remove note"
        danger
        onConfirm={() => void onRemove().then((saved) => saved.ok && onClose())}
        onClose={() => setRemoving(false)}
      />
    );
  }

  return (
    <Modal
      title={note ? "Edit note" : "Add a note"}
      description={
        suggested
          ? "An agent suggested this note. Changing it does not approve it."
          : "Agents are given this with every task and every chat. Write it so that it makes sense on its own."
      }
      onClose={onClose}
      footer={
        <>
          {note && onRemove && !suggested && (
            <Button variant="danger" className="me-auto" icon={<Trash2 className="size-4" />} onClick={() => setRemoving(true)}>
              Remove note
            </Button>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form={formId} disabled={saving}>
            {note ? "Save note" : "Add note"}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={(event) => void submit(event)} className="space-y-5" noValidate>
        <Field label="Title">
          {(id) => (
            <TextInput
              id={id}
              value={title}
              maxLength={NOTE_TITLE_MAX}
              onChange={(e) => {
                setTitle(e.target.value);
                setError("");
              }}
            />
          )}
        </Field>
        <Field label="Note" hint={`One fact or rule works best. ${text.length} of ${NOTE_TEXT_MAX} characters.`}>
          {(id) => (
            <Textarea
              id={id}
              rows={6}
              value={text}
              maxLength={NOTE_TEXT_MAX}
              onChange={(e) => {
                setText(e.target.value);
                setError("");
              }}
            />
          )}
        </Field>
        <Field label="Given to">
          {(id) => (
            <Select id={id} value={agentId} onChange={(e) => setAgentId(e.target.value)}>
              <option value="">Every agent</option>
              {agents.map((agent) => (
                <option key={agent.id} value={agent.id}>
                  {agent.name} only
                </option>
              ))}
            </Select>
          )}
        </Field>
        {error && (
          <p role="alert" className="text-caption text-bad">
            {error}
          </p>
        )}
      </form>
    </Modal>
  );
}
