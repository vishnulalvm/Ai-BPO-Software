import { BookMarked, FileUp, Plus, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import { toSkill } from "../api/adapt";
import { createSkill, removeSkill, updateSkill } from "../api/writes";
import { client, errorMessage, unwrap } from "../lib/api";
import { count, pluralize } from "../lib/format";
import {
  fileName,
  readSkillFile,
  readTextFile,
  SKILL_BODY_MAX,
  SKILL_NAME_MAX,
  SKILL_WHEN_MAX,
  skillFile,
  TEXT_ENDINGS,
  type SkillFile,
} from "../lib/markdown";
import { useListing } from "../lib/useListing";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Skill } from "../types";
import { ConfirmDialog, EmptyState, GoneChoices, ListingState } from "./Common";
import { MarkdownEditor } from "./MarkdownEditor";
import { Button, IconButton } from "./ui/Button";
import { Field, TextInput } from "./ui/Fields";

const readSkills = async () => {
  const list = await unwrap(client.GET("/api/v1/skills"));
  return { skills: list.items.map(toSkill), limit: list.limit };
};

const byName = (a: Skill, b: Skill) => a.name.localeCompare(b.name);

const OUTLINE = `# What this is for
When this kind of work comes up, and what should come out of it.

## Steps
1. What to look at first.
2. What to check, and against what.
3. What to write, and where it goes.

## Watch out for
- What often goes wrong.
- When to stop and ask a person.
`;

interface SkillEditorProps {
  /** The skill to change, with its guide. Left out: a new one. */
  skill?: Skill & { body: string };
  /** What a new one begins with: a file that was opened. */
  start?: SkillFile;
  onSaved: (skill: Skill) => void;
  onClose: () => void;
}

/** One skill: its name, when agents should use it, and the guide they read then. */
function SkillEditor({ skill, start, onSaved, onClose }: SkillEditorProps) {
  const [name, setName] = useState(skill?.name ?? start?.name ?? "");
  const [when, setWhen] = useState(skill?.description ?? start?.description ?? "");
  const toast = useStore((s) => s.toast);

  const save = async (body: string): Promise<string | undefined> => {
    if (name.trim().length < 2) return "Give the skill a name, for example “Check a GST invoice”.";
    if (!when.trim()) return "Say when agents should use this skill: it is how an agent knows to open it.";
    if (!body.trim()) return "Write the guide: what the agent should do, step by step.";
    const fields = { name: name.trim(), description: when.trim(), body: body.trim() };
    try {
      const saved = skill ? await updateSkill(skill.id, { ...fields, version: skill.version }) : await createSkill(fields);
      toast(skill ? "Skill saved. Agents read the new words from their next step on." : "Skill added");
      onSaved(toSkill(saved));
      return undefined;
    } catch (failure) {
      return errorMessage(failure);
    }
  };

  return (
    <MarkdownEditor
      title={skill ? `Edit the skill “${skill.name}”` : "New skill"}
      description="A guide for one kind of work. An agent sees its name and when to use it, and opens the guide when the work calls for it."
      label="Guide"
      value={skill?.body ?? ""}
      start={start?.body}
      max={SKILL_BODY_MAX}
      placeholder={
        "Write the steps the way you would explain them to a new colleague.\n\n1. Open the bill and read the GST number.\n2. Compare it with…"
      }
      outline={OUTLINE}
      file={fileName(name, "skill")}
      changed={name !== (skill?.name ?? "") || when !== (skill?.description ?? "")}
      doneLabel={skill ? "Save skill" : "Add skill"}
      note={
        skill && skill.agentIds.length > 0
          ? `${pluralize(skill.agentIds.length, "agent")} ${skill.agentIds.length === 1 ? "has" : "have"} this skill.`
          : undefined
      }
      onOpen={(text) => {
        const file = readSkillFile(text);
        if (file.name) setName(file.name.slice(0, SKILL_NAME_MAX));
        if (file.description) setWhen(file.description.slice(0, SKILL_WHEN_MAX));
        return file.body;
      }}
      toFile={(body) => skillFile({ name: name.trim(), description: when, body: body.trim() })}
      onDone={save}
      onClose={onClose}
      above={
        <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
          <Field label="Name">
            {(id) => (
              <TextInput
                id={id}
                value={name}
                maxLength={SKILL_NAME_MAX}
                placeholder="Check a GST invoice"
                onChange={(e) => setName(e.target.value)}
              />
            )}
          </Field>
          <Field label="When to use it">
            {(id) => (
              <TextInput
                id={id}
                value={when}
                maxLength={SKILL_WHEN_MAX}
                placeholder="When a vendor's bill has GST on it"
                onChange={(e) => setWhen(e.target.value)}
              />
            )}
          </Field>
        </div>
      }
    />
  );
}

interface SkillsProps {
  /** The ids of the skills the agent has. */
  chosen: string[];
  onChoose: (ids: string[]) => void;
}

/** The company's skills, with a tick for each one the agent has. Writing and removing them happens at once. */
export function Skills({ chosen, onChoose }: SkillsProps) {
  const canEdit = useCan("agents.edit");
  const toast = useStore((s) => s.toast);
  const changes = useStore((s) => s.skillChanges);
  const { listing, reload, patch } = useListing(readSkills, changes);
  const [editing, setEditing] = useState<{ skill?: Skill & { body: string }; start?: SkillFile } | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Skill | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  if (listing.state !== "ready")
    return <ListingState what="the skills" message={listing.state === "failed" ? listing.message : undefined} onRetry={reload} />;
  const { skills, limit } = listing.value;
  const known = chosen.filter((id) => skills.some((skill) => skill.id === id));
  const untick = (id: string) => onChoose(chosen.filter((one) => one !== id));
  const full = skills.length >= limit;

  const open = async (skill: Skill) => {
    setOpening(skill.id);
    try {
      const detail = await unwrap(client.GET("/api/v1/skills/{skill_id}", { params: { path: { skill_id: skill.id } } }));
      setEditing({ skill: { ...toSkill(detail), body: detail.body } });
    } catch (failure) {
      toast(errorMessage(failure), "failure");
      reload();
    }
    setOpening(null);
  };

  const importFile = async (file: File | undefined) => {
    if (!file) return;
    const read = await readTextFile(file);
    if ("problem" in read) toast(read.problem, "failure");
    else {
      const start = readSkillFile(read.text);
      setEditing({
        start: { ...start, name: start.name?.slice(0, SKILL_NAME_MAX), description: start.description?.slice(0, SKILL_WHEN_MAX) },
      });
    }
  };

  const remove = async (skill: Skill) => {
    try {
      await removeSkill(skill.id);
      patch((value) => ({ ...value, skills: value.skills.filter((one) => one.id !== skill.id) }));
      if (chosen.includes(skill.id)) untick(skill.id);
      toast(`The skill “${skill.name}” was removed`);
    } catch (failure) {
      toast(errorMessage(failure), "failure");
    }
    reload();
  };

  const buttons = canEdit && (
    <div className="flex flex-wrap gap-2">
      <Button size="sm" variant="primary" icon={<Plus className="size-3.5" />} disabled={full} onClick={() => setEditing({})}>
        New skill
      </Button>
      <Button size="sm" icon={<FileUp className="size-3.5" />} disabled={full} onClick={() => picker.current?.click()}>
        Add from a .md file
      </Button>
    </div>
  );

  return (
    <div className="space-y-4">
      <input
        ref={picker}
        type="file"
        hidden
        aria-label="A skill as a .md file"
        accept={TEXT_ENDINGS.join(",")}
        onChange={(e) => {
          void importFile(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
      <GoneChoices gone={chosen.length - known.length} one="A skill" many="skills" onUntick={() => onChoose(known)} />
      {skills.length === 0 ? (
        <EmptyState
          compact
          icon={<BookMarked />}
          title="No skills yet"
          body={
            canEdit
              ? "Write one for a kind of work that has its own steps: how you check a GST invoice, how you answer a complaint."
              : "Guides an admin or owner writes for the agents will show up here."
          }
          action={buttons || undefined}
        />
      ) : (
        <>
          {buttons}
          {full && (
            <p className="text-caption text-ink-2">A company has {count(limit)} skills at most. Remove one before you add another.</p>
          )}
          <fieldset>
            <legend className="sr-only">Skills this agent has</legend>
            <ul className="divide-y divide-line rounded-lg border border-line">
              {skills.map((skill) => {
                const checked = chosen.includes(skill.id);
                return (
                  <li key={skill.id} className="flex items-start gap-3 px-3 py-2.5">
                    <label className="flex min-w-0 flex-1 cursor-pointer items-start gap-3">
                      <input
                        type="checkbox"
                        className="mt-0.5 size-4 shrink-0 accent-(--color-accent)"
                        checked={checked}
                        onChange={() => (checked ? untick(skill.id) : onChoose([...chosen, skill.id]))}
                      />
                      <span className="min-w-0">
                        <span className="block text-label break-words">{skill.name}</span>
                        <span className="line-clamp-2 text-caption break-words text-ink-2">{skill.description}</span>
                      </span>
                    </label>
                    {canEdit && (
                      <span className="flex shrink-0 items-center gap-1">
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={opening !== null}
                          aria-label={`Edit “${skill.name}”`}
                          onClick={() => void open(skill)}
                        >
                          {opening === skill.id ? "Opening…" : "Edit"}
                        </Button>
                        <IconButton size="sm" label={`Remove “${skill.name}”`} onClick={() => setRemoving(skill)}>
                          <Trash2 className="size-3.5" />
                        </IconButton>
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </fieldset>
        </>
      )}

      {editing && (
        <SkillEditor
          {...editing}
          onSaved={(saved) => {
            patch((value) => ({ ...value, skills: [...value.skills.filter((one) => one.id !== saved.id), saved].sort(byName) }));
            // A skill written from here is meant for this agent.
            if (!editing.skill) onChoose([...chosen, saved.id]);
            reload();
          }}
          onClose={() => setEditing(null)}
        />
      )}
      {removing && (
        <ConfirmDialog
          danger
          title={`Remove the skill “${removing.name}”?`}
          body={
            removing.agentIds.length > 0
              ? `${pluralize(removing.agentIds.length, "agent")} ${removing.agentIds.length === 1 ? "has" : "have"} it and will work without it from the next step on. You can't undo this.`
              : "No agent has it. You can't undo this."
          }
          confirmLabel="Remove skill"
          onConfirm={() => void remove(removing)}
          onClose={() => setRemoving(null)}
        />
      )}
    </div>
  );
}
