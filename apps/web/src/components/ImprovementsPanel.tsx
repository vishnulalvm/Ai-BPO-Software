import { Lightbulb } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { toImprovement } from "../api/adapt";
import { decideImprovement } from "../api/writes";
import { ApiError, client, errorMessage, unwrap } from "../lib/api";
import { relative } from "../lib/format";
import { KIND_WORDS } from "../lib/improvements";
import { href } from "../lib/route";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Agent, Improvement } from "../types";
import { EmptyState } from "./Common";
import { Button } from "./ui/Button";
import { TextInput } from "./ui/Fields";

type Loaded = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; items: Improvement[] };

async function fetchImprovements(): Promise<Loaded> {
  try {
    const list = await unwrap(client.GET("/api/v1/improvements"));
    return { state: "ready", items: list.items.map(toImprovement) };
  } catch (failure) {
    return { state: "failed", message: errorMessage(failure) };
  }
}

/** Who reported it, out of which work, and when. */
function Origin({ improvement, agent }: { improvement: Improvement; agent?: Agent }) {
  const openTask = useStore((s) => s.openTask);
  const { taskId, taskRef } = improvement;
  return (
    <p className="text-caption text-ink-2">
      {agent?.name ?? "An agent that was removed"}
      {taskId && taskRef ? (
        <>
          {" while working on "}
          <button
            type="button"
            className="rounded-sm underline hover:text-ink"
            aria-label={`Open task ${taskRef}`}
            onClick={() => openTask(taskId)}
          >
            {taskRef}
          </button>
        </>
      ) : (
        " in a chat"
      )}
      , {relative(improvement.createdAt).toLowerCase()}
    </p>
  );
}

function Described({ label, text }: { label: string; text: string }) {
  return (
    <div className="min-w-0">
      <p className="text-caption text-ink-2">{label}</p>
      <p className="mt-0.5 max-w-[65ch] text-body break-words whitespace-pre-line text-ink">{text}</p>
    </div>
  );
}

interface WaitingProps {
  improvement: Improvement;
  agent?: Agent;
  canDecide: boolean;
  busy: boolean;
  onDecide: (accept: boolean, comment: string) => void;
}

function Waiting({ improvement, agent, canDecide, busy, onDecide }: WaitingProps) {
  const [comment, setComment] = useState("");
  const commentId = useId();
  const words = KIND_WORDS[improvement.kind];
  const changes = improvement.instructions !== undefined;
  return (
    <li className="flex flex-col gap-4 p-4">
      <div className="flex flex-col gap-1">
        <p className="text-caption text-ink-2">{words.label}</p>
        <p className="text-label break-words">{improvement.title}</p>
        <Origin improvement={improvement} agent={agent} />
      </div>
      <Described label="What it ran into" text={improvement.problem} />
      <Described label="What it would change" text={improvement.suggestion} />
      {changes && (
        <div className="grid gap-4 rounded-md bg-paper p-3 sm:grid-cols-2">
          <Described label="Description now" text={agent?.description || "None"} />
          <Described label="Suggested description" text={improvement.instructions ?? ""} />
        </div>
      )}
      <p className="max-w-[65ch] text-caption text-ink-2">
        {changes && !agent ? "The agent was removed, so there is nothing to change. Reject the suggestion." : words.next}{" "}
        {improvement.kind === "workflow" && agent && (
          <a className="underline hover:text-ink" href={href(`/agents/${agent.id}`)}>
            Open {agent.name}'s workflow
          </a>
        )}
        {improvement.kind === "procedure" && (
          <a className="underline hover:text-ink" href={href("/settings?section=knowledge")}>
            Open Knowledge
          </a>
        )}
      </p>
      {canDecide && (
        <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
          <div className="flex min-w-0 flex-1 basis-64 flex-col gap-1.5">
            <label htmlFor={commentId} className="text-caption text-ink-2">
              Comment (optional)
            </label>
            <TextInput id={commentId} value={comment} maxLength={500} onChange={(e) => setComment(e.target.value)} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="primary"
              disabled={busy || (changes && !agent)}
              aria-label={`Accept “${improvement.title}”`}
              onClick={() => onDecide(true, comment)}
            >
              {changes ? "Accept and change description" : "Accept"}
            </Button>
            <Button disabled={busy} aria-label={`Reject “${improvement.title}”`} onClick={() => onDecide(false, comment)}>
              Reject
            </Button>
          </div>
        </div>
      )}
    </li>
  );
}

/** One line that says how a suggestion ended. */
function outcome(improvement: Improvement, agent?: Agent) {
  const who = improvement.decidedBy ?? "Someone who left";
  const when = improvement.decidedAt ? `, ${relative(improvement.decidedAt).toLowerCase()}` : "";
  if (improvement.status === "rejected") return `Rejected by ${who}${when}.`;
  const changed = improvement.replaced !== undefined ? ` ${agent?.name ?? "The agent"}'s description was changed.` : "";
  return `Accepted by ${who}${when}.${changed}`;
}

/**
 * Settings, Improvements: what agents said should change, for a person to accept or reject.
 * Remount it when the company changes.
 */
export function ImprovementsPanel() {
  const canDecide = useCan("agents.edit");
  const agents = useStore((s) => s.agents);
  const toast = useStore((s) => s.toast);
  const reloadCompany = useStore((s) => s.reload);
  const [data, setData] = useState<Loaded>({ state: "loading" });
  const [deciding, setDeciding] = useState<string | null>(null);

  // Bumped after every decision, so the list always shows what the server holds.
  const [version, setVersion] = useState(0);
  const reload = () => setVersion((v) => v + 1);
  // An agent reported something, or someone else decided: read the list again.
  const changedElsewhere = useStore((s) => s.improvementChanges);

  useEffect(() => {
    let stale = false;
    void fetchImprovements().then((result) => {
      if (!stale) setData(result);
    });
    return () => {
      stale = true;
    };
  }, [version, changedElsewhere]);

  const agentOf = (improvement: Improvement) => agents.find((agent) => agent.id === improvement.agentId);

  const decide = async (improvement: Improvement, accept: boolean, comment: string) => {
    const agent = agentOf(improvement);
    const changes = accept && improvement.instructions !== undefined;
    setDeciding(improvement.id);
    try {
      await decideImprovement(improvement.id, { accept, comment, agentVersion: changes ? agent?.version : undefined });
      toast(
        !accept
          ? "Suggestion rejected"
          : changes
            ? `Suggestion accepted. ${agent?.name ?? "The agent"} works by the new description from its next step on.`
            : "Suggestion accepted",
      );
      // The agent is another one now: show it as the server holds it.
      if (changes) reloadCompany();
    } catch (failure) {
      toast(errorMessage(failure), "failure");
      // The agent or the suggestion is not what this page shows.
      if (failure instanceof ApiError && failure.status === 409) reloadCompany();
    }
    setDeciding(null);
    reload();
  };

  if (data.state === "loading") {
    return (
      <p role="status" className="text-body text-ink-2">
        Loading the suggestions…
      </p>
    );
  }
  if (data.state === "failed") {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p role="alert" className="text-body text-ink-2">
          We couldn't load the suggestions. {data.message}
        </p>
        <Button onClick={reload}>Try again</Button>
      </div>
    );
  }

  const waiting = data.items.filter((improvement) => improvement.status === "open");
  const decided = data.items.filter((improvement) => improvement.status !== "open");

  if (data.items.length === 0) {
    return (
      <EmptyState
        icon={<Lightbulb />}
        title="No suggestions yet"
        body="When an agent keeps meeting the same obstacle, such as a description that does not cover a case or a system it cannot reach, it reports it here for you to decide."
      />
    );
  }

  return (
    <div className="flex flex-col gap-8">
      <section aria-labelledby="waiting-improvements">
        <h3 id="waiting-improvements" className="text-label">
          Waiting for a decision
        </h3>
        {waiting.length === 0 ? (
          <p className="mt-1 text-caption text-ink-2">Nothing waits. New suggestions from your agents show up here.</p>
        ) : (
          <>
            {!canDecide && <p className="mt-0.5 text-caption text-ink-2">An admin or owner decides about these.</p>}
            <ul aria-label="Suggestions that wait" className="mt-3 divide-y divide-line rounded-lg border border-line">
              {waiting.map((improvement) => (
                <Waiting
                  key={improvement.id}
                  improvement={improvement}
                  agent={agentOf(improvement)}
                  canDecide={canDecide}
                  busy={deciding !== null}
                  onDecide={(accept, comment) => void decide(improvement, accept, comment)}
                />
              ))}
            </ul>
          </>
        )}
      </section>

      {decided.length > 0 && (
        <section aria-labelledby="decided-improvements">
          <h3 id="decided-improvements" className="text-label">
            Decided
          </h3>
          <ul aria-label="Decided suggestions" className="mt-1 divide-y divide-line">
            {decided.map((improvement) => (
              <li key={improvement.id} className="flex flex-col gap-1 py-4 last:pb-0">
                <p className="text-caption text-ink-2">{KIND_WORDS[improvement.kind].label}</p>
                <p className="text-label break-words">{improvement.title}</p>
                <p className="max-w-[65ch] text-body break-words whitespace-pre-line text-ink">{improvement.suggestion}</p>
                <p className="max-w-[65ch] text-caption break-words text-ink-2">
                  {outcome(improvement, agentOf(improvement))}
                  {improvement.comment && ` “${improvement.comment}”`}
                </p>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
