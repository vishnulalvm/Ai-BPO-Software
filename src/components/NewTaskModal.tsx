import { useState, type FormEvent } from "react";
import { PRIORITY_LABEL } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Priority } from "../types";
import { Button } from "./ui/Button";
import { Field, Select, Textarea, TextInput } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

export function NewTaskModal({ agentId, onClose }: { agentId?: string; onClose: () => void }) {
  const agents = useStore((s) => s.agents).filter((a) => a.enabled);
  const addTask = useStore((s) => s.addTask);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [agent, setAgent] = useState(agentId ?? agents[0]?.id ?? "");
  const [priority, setPriority] = useState<Priority>("medium");
  const [error, setError] = useState("");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      setError("Say what the agent should do, for example “Reconcile petty cash for November”.");
      return;
    }
    addTask({ title: title.trim(), description: description.trim(), agentId: agent, priority });
    onClose();
  };

  return (
    <Modal
      title="Add a task"
      description="The task joins the agent's queue. In this prototype it stays queued and nothing runs."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="new-task-form">
            Add task
          </Button>
        </>
      }
    >
      <form id="new-task-form" onSubmit={submit} className="grid gap-5 sm:grid-cols-2">
        <Field label="What should the agent do?" className="sm:col-span-2">
          {(id) => (
            <>
              <TextInput
                id={id}
                data-autofocus
                value={title}
                aria-invalid={Boolean(error)}
                onChange={(e) => {
                  setTitle(e.target.value);
                  setError("");
                }}
                placeholder="Reconcile petty cash for November"
              />
              {error && <p className="text-caption text-bad">{error}</p>}
            </>
          )}
        </Field>
        <Field label="Details" optional className="sm:col-span-2">
          {(id) => <Textarea id={id} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        <Field label="Agent">
          {(id) => (
            <Select id={id} value={agent} onChange={(e) => setAgent(e.target.value)}>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Priority">
          {(id) => (
            <Select id={id} value={priority} onChange={(e) => setPriority(e.target.value as Priority)}>
              {(Object.keys(PRIORITY_LABEL) as Priority[]).map((p) => (
                <option key={p} value={p}>
                  {PRIORITY_LABEL[p]}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </form>
    </Modal>
  );
}
