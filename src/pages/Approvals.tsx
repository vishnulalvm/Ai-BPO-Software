import { Check, History } from "lucide-react";
import { useState } from "react";
import { ApprovalActions } from "../components/ApprovalActions";
import { AgentMark, PriorityBadge } from "../components/Badges";
import { EmptyState, PageHeader } from "../components/Common";
import { Segmented } from "../components/ui/Fields";
import { cn, money, pluralize, relative } from "../lib/format";
import { href } from "../lib/route";
import { PRIORITY_RANK } from "../lib/selectors";
import { useStore } from "../store/useStore";
import type { Approval } from "../types";

function ApprovalCard({ approval }: { approval: Approval }) {
  const task = useStore((s) => s.tasks.find((t) => t.id === approval.taskId));
  const agent = useStore((s) => s.agents.find((a) => a.id === approval.agentId));
  const openTask = useStore((s) => s.openTask);
  const pending = approval.status === "pending";

  return (
    <li className="grid gap-x-6 gap-y-3 px-4 py-4 lg:grid-cols-[minmax(0,1fr)_8rem_7rem_12rem] lg:items-center">
      <div className="min-w-0">
        <div className="flex items-center gap-2 text-caption text-ink-2">
          {agent && <AgentMark agent={agent} size="sm" />}
          <span className="truncate">{agent?.name ?? "Removed agent"}</span>
          <span aria-hidden="true" className="text-line-2">/</span>
          <span className="mono">{approval.taskId}</span>
        </div>
        <button type="button" onClick={() => openTask(approval.taskId)} className="mt-1.5 block max-w-full rounded text-start text-heading hover:underline hover:underline-offset-4">
          {task?.title ?? approval.action}
        </button>
        <p className="mt-0.5 text-label font-normal text-ink">{approval.action}</p>
        <p className="mt-0.5 text-caption text-ink-2">{approval.reason}</p>
        {!pending && approval.comment && <p className="mt-1 text-caption text-ink-2">Comment: “{approval.comment}”</p>}
      </div>

      <div className="flex items-center justify-between gap-3 lg:block lg:text-end">
        <p className="text-caption text-ink-2 lg:hidden">Value</p>
        <p className={cn("num text-heading", approval.amount === undefined && "font-normal text-ink-2")}>
          {approval.amount !== undefined ? money(approval.amount) : "No amount"}
        </p>
      </div>

      <div className="flex items-center justify-between gap-3 lg:block">
        {task && <PriorityBadge priority={task.priority} />}
        <p className="text-caption text-ink-2 lg:mt-1">
          <time dateTime={approval.requestedAt}>{relative(approval.requestedAt)}</time>
        </p>
      </div>

      {pending ? (
        <div className="flex lg:justify-end"><ApprovalActions approval={approval} size="md" /></div>
      ) : (
        <p className={cn("text-label lg:text-end", approval.status === "approved" ? "text-ok" : "text-bad")}>
          {approval.status === "approved" ? "Approved" : "Rejected"}
          {approval.decidedAt && <span className="block text-caption font-normal text-ink-2">{relative(approval.decidedAt)}</span>}
        </p>
      )}
    </li>
  );
}

export function Approvals() {
  const approvals = useStore((s) => s.approvals);
  const tasks = useStore((s) => s.tasks);
  const [tab, setTab] = useState<"pending" | "decided">("pending");

  const rank = (a: Approval) => PRIORITY_RANK[tasks.find((t) => t.id === a.taskId)?.priority ?? "low"];
  const pending = approvals.filter((a) => a.status === "pending").sort((a, b) => rank(a) - rank(b) || a.requestedAt.localeCompare(b.requestedAt));
  const decided = approvals.filter((a) => a.status !== "pending").sort((a, b) => (b.decidedAt ?? "").localeCompare(a.decidedAt ?? ""));
  const total = pending.reduce((sum, a) => sum + (a.amount ?? 0), 0);
  const list = tab === "pending" ? pending : decided;

  return (
    <div className="mx-auto max-w-300 space-y-4 px-4 py-6 sm:px-6">
      <PageHeader
        title="Approvals"
        summary={
          pending.length
            ? `${pluralize(pending.length, "request")} waiting, worth ${money(total)} in total. Most urgent first.`
            : "No requests are waiting. Agents will stop and ask here when a rule applies."
        }
        actions={
          <a href={href("/settings?section=rules")} className="inline-flex h-9 items-center rounded-md border border-line-2 bg-surface px-3.5 text-label hover:bg-paper">
            Edit approval rules
          </a>
        }
      />

      <Segmented
        label="Approval list"
        value={tab}
        onChange={setTab}
        options={[
          { value: "pending", label: "Pending", count: pending.length },
          { value: "decided", label: "Decided", count: decided.length },
        ]}
      />

      <div className="rounded-lg border border-line bg-surface">
        <div className="grid-cols-[minmax(0,1fr)_8rem_7rem_12rem] gap-x-6 border-b border-line bg-paper/60 px-4 py-2 text-caption font-medium text-ink-2 max-lg:hidden lg:grid">
          <span>Request</span>
          <span className="text-end">Value</span>
          <span>Priority and time</span>
          <span className="text-end">{tab === "pending" ? "Decision" : "Outcome"}</span>
        </div>
        {list.length === 0 ? (
          tab === "pending" ? (
            <EmptyState icon={<Check />} title="You're all caught up" body="When an agent needs a decision, the request shows up here with the amount, the reason and the data behind it." />
          ) : (
            <EmptyState icon={<History />} title="No decisions yet" body="Requests you approve or reject move here with your comment." />
          )
        ) : (
          <ul className="divide-y divide-line">
            {list.map((a) => (
              <ApprovalCard key={a.id} approval={a} />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
