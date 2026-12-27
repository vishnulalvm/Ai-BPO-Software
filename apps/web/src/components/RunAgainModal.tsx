import { Check, RotateCcw } from "lucide-react";
import { useId, useState } from "react";
import { cn } from "../lib/format";
import { HUES } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Agent, Task } from "../types";
import { AgentMark } from "./Badges";
import { Button } from "./ui/Button";
import { Field, Textarea } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

/** Where the work can begin again: with an agent, or at a stage of the task's flow. */
interface Choice {
  key: string;
  agent: Agent;
  title: string;
  about: string;
}

/**
 * A person read the result and wants the work done again. What they write is told to the agent, which still has
 * what it found the first time. When the task went through several agents, they say which one does it again.
 */
export function RunAgainModal({ task, onClose }: { task: Task; onClose: () => void }) {
  const agents = useStore((s) => s.agents);
  const runTaskAgain = useStore((s) => s.runTaskAgain);
  const stages = task.stages;
  // An agent that is switched off or removed cannot do it again.
  const able = (id: string) => agents.filter((a) => a.id === id && a.enabled);
  // In a flow a person says which stage it begins again at. Otherwise which of the agents that worked on it does
  // it again: the one that has it comes first.
  const worked = [task.agentId, ...(task.handoffs ?? []).map((h) => h.from).reverse()];
  const choices: Choice[] = stages
    ? stages
        .filter((stage) => stage.round > 0)
        .flatMap((stage) =>
          able(stage.agentId).map((agent) => ({
            key: String(stage.position),
            agent,
            title: `${stage.position + 1}. ${stage.name}`,
            about: agent.name,
          })),
        )
    : [...new Set(worked)].flatMap(able).map((agent) => ({
        key: agent.id,
        agent,
        title: agent.name,
        about: agent.id === task.agentId ? "Wrote this result" : "Worked on it before",
      }));
  const [by, setBy] = useState(choices[0]?.key ?? "");
  const [note, setNote] = useState("");
  const chosen = choices.find((choice) => choice.key === by);
  const byId = useId();

  const submit = () => {
    if (!chosen) return;
    void runTaskAgain(task.id, { note, ...(stages ? { stage: Number(chosen.key) } : { agentId: chosen.agent.id }) });
    onClose();
  };

  return (
    <Modal
      title="Run this task again"
      description={
        chosen
          ? stages
            ? `${chosen.agent.name} begins, and the stages after it are done again. Each keeps what was found the first time.`
            : `${chosen.agent.name} starts from the top. It keeps what was found the first time and is told what you write here.`
          : "The agents that worked on this task are switched off. Switch one on, or hand the task off."
      }
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!chosen} icon={<RotateCcw className="size-4" />} onClick={submit}>
            Run again
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <Field label="What should be different?" optional hint="For example what is wrong in the result, or what was left out.">
          {(id) => (
            <Textarea
              id={id}
              data-autofocus
              value={note}
              maxLength={500}
              onChange={(e) => setNote(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
              }}
              placeholder="The due date is wrong. Take 30 November as today."
              className="min-h-24"
            />
          )}
        </Field>

        {choices.length > 1 && (
          <div>
            <p id={byId} className="mb-2 text-label text-ink">
              {stages ? "Which stage it begins at" : "Who does it again"}
            </p>
            <div role="radiogroup" aria-labelledby={byId} className="grid gap-2">
              {choices.map(({ key, agent, title, about }) => {
                const checked = key === by;
                const hue = HUES[agent.hue];
                return (
                  <button
                    key={key}
                    type="button"
                    role="radio"
                    aria-checked={checked}
                    onClick={() => setBy(key)}
                    style={checked ? { borderColor: hue.fg, background: hue.soft } : undefined}
                    className={cn(
                      "flex items-center gap-3 rounded-xl border px-3 py-2.5 text-start transition-[border-color,background-color]",
                      checked ? "" : "border-line hover:border-line-2",
                    )}
                  >
                    <AgentMark agent={agent} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-label text-ink">{title}</span>
                      <span className="block truncate text-caption text-ink-2">{about}</span>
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
            {!stages && (
              <p className="mt-2 text-caption text-ink-2">
                The task stays with the agent you pick. It is not passed on again to an agent that already had it.
              </p>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
