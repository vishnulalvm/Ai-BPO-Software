import { ArrowRight, Check } from "lucide-react";
import { useState } from "react";
import { firstTime } from "../lib/entrance";
import { stageNow } from "../lib/flows";
import { cn, pluralize } from "../lib/format";
import { HUES, isOpen } from "../lib/selectors";
import { useStore } from "../store/useStore";
import { AgentMark } from "./Badges";
import { Button } from "./ui/Button";
import { Field, Textarea } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

/** Opened from a card, the list or the task drawer. Lives at the app root so it is never clipped by a card. */
export function HandoffModal() {
  const taskId = useStore((s) => s.handoffTaskId);
  const task = useStore((s) => s.tasks.find((t) => t.id === taskId));
  if (!task) return null;
  return <HandoffForm key={task.id} taskId={task.id} />;
}

function HandoffForm({ taskId }: { taskId: string }) {
  const task = useStore((s) => s.tasks.find((t) => t.id === taskId))!;
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const close = useStore((s) => s.startHandoff);
  const handoffTask = useStore((s) => s.handoffTask);
  const from = agents.find((a) => a.id === task.agentId);
  const choices = agents.filter((a) => a.enabled && a.id !== task.agentId);
  const [to, setTo] = useState(task.route?.[0] ?? choices[0]?.id ?? "");
  const [note, setNote] = useState("");
  const target = agents.find((a) => a.id === to);
  // In a flow the other agent gets the stage the task is in, or the last one of a task that is through it.
  const stage = stageNow(task) ?? task.stages?.at(-1);

  const submit = () => {
    if (!to) return;
    void handoffTask(task.id, to, { note });
    close(null);
  };

  return (
    <Modal
      title={stage ? `Give “${stage.name}” to another agent` : "Hand off to another agent"}
      description={
        stage ? (
          <>
            The agent you pick does this stage of “{task.title}” in place of {from?.name ?? "its agent"}. It starts from the top, reads what
            the stages before it left, and is told your note.
          </>
        ) : (
          <>
            “{task.title}” moves from {from?.name ?? "its agent"} to the agent you pick. It starts its own steps from the top, reads what
            was found so far, and is told your note.
          </>
        )
      }
      onClose={() => close(null)}
      footer={
        <>
          <Button onClick={() => close(null)}>Cancel</Button>
          <Button variant="primary" disabled={!target} icon={<ArrowRight className="size-4" />} onClick={submit}>
            {target ? `Hand to ${target.name}` : "Hand off"}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div role="radiogroup" aria-label="Agent" className="grid gap-2 sm:grid-cols-2">
          {choices.map((agent, i) => {
            const checked = agent.id === to;
            const open = tasks.filter((t) => t.agentId === agent.id && isOpen(t)).length;
            const hue = HUES[agent.hue];
            const nextInLine = task.route?.[0] === agent.id;
            return (
              <button
                key={agent.id}
                type="button"
                role="radio"
                aria-checked={checked}
                onClick={() => setTo(agent.id)}
                data-entering={firstTime(`handoff:${agent.id}`)}
                style={{ animationDelay: `${i * 30}ms`, ...(checked ? { borderColor: hue.fg, background: hue.soft } : {}) }}
                className={cn(
                  "flex entering:animate-rise-in items-center gap-3 rounded-xl border px-3 py-2.5 text-start transition-[border-color,background-color]",
                  checked ? "" : "border-line hover:border-line-2",
                )}
              >
                <AgentMark agent={agent} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-label text-ink">{agent.name}</span>
                  <span className="block truncate text-caption text-ink-2">
                    {nextInLine ? "Next in line" : agent.paused ? "Paused" : open ? pluralize(open, "open task") : "Free now"}
                  </span>
                </span>
                <span
                  className={cn(
                    "flex size-5 shrink-0 items-center justify-center rounded-full border transition-colors",
                    checked ? "border-transparent text-white" : "border-line-2",
                  )}
                  style={checked ? { background: hue.fg } : undefined}
                >
                  {checked && <Check className="size-3" strokeWidth={3} />}
                </span>
              </button>
            );
          })}
        </div>
        <Field label="Handover note" optional>
          {(id) => (
            <Textarea
              id={id}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder={target ? `What should ${target.name} do next?` : "What should the next agent do?"}
              className="min-h-20"
            />
          )}
        </Field>
      </div>
    </Modal>
  );
}
