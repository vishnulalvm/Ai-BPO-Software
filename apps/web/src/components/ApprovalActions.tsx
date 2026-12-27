import { Check, Undo2, X } from "lucide-react";
import { APPROVER_WHO, mayDecide } from "../lib/approvals";
import { cn } from "../lib/format";
import { useCan, useMembership, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Approval } from "../types";
import { Button } from "./ui/Button";

interface ApprovalActionsProps {
  approval: Approval;
  size?: "sm" | "md";
  comment?: string;
  /** Stretch the two buttons to fill the row, as on task cards. */
  fill?: boolean;
  /**
   * Opens the request where all of it can be read. Given where there is no room for that: a request that holds
   * a whole call to an MCP server is then opened from here and not answered unread.
   */
  onRead?: () => void;
  /** For what a stage of a flow left: asks what must change. Without it, the decision is made in the open task. */
  onSendBack?: () => void;
}

/** Approve and Reject for one pending approval. People whose role cannot decide see who can instead. */
export function ApprovalActions({ approval, size = "sm", comment, fill, onRead, onSendBack }: ApprovalActionsProps) {
  const decide = useStore((s) => s.decideApproval);
  const openTask = useStore((s) => s.openTask);
  const canDecide = useCan("approvals.decide");
  const role = useMembership()?.role;
  const me = useSession((s) => s.user?.id);
  const grow = fill ? "flex-1" : "";
  // The request names the least role that may decide it. The API checks again.
  if (!canDecide || !mayDecide(role, approval.approver)) {
    return <p className="relative z-1 text-caption text-ink-2">{APPROVER_WHO[approval.approver]} can approve this.</p>;
  }
  if (approval.call && onRead) {
    return (
      <Button size={size} variant="primary" className={cn("relative z-1", fill && "w-full")} onClick={onRead}>
        Read it and decide
      </Button>
    );
  }
  // What a stage left is read before it is answered, and there is no room for it here.
  if (approval.canSendBack && !onSendBack) {
    return (
      <Button size={size} className={cn("relative z-1", fill && "w-full")} onClick={() => openTask(approval.taskId)}>
        Look and decide
      </Button>
    );
  }
  const approved = approval.decisions.some((decision) => decision.approved && decision.userId === me);
  return (
    <div className="relative z-1 flex flex-wrap items-center gap-2">
      {approved && <p className="text-caption text-ink-2">You approved this. It needs a second person.</p>}
      <Button
        size={size}
        variant="danger"
        className={grow}
        icon={<X className="size-3.5" />}
        onClick={() => decide(approval.id, "rejected", comment)}
      >
        Reject
      </Button>
      {onSendBack && (
        <Button size={size} className={grow} icon={<Undo2 className="size-3.5" />} onClick={onSendBack}>
          Send back
        </Button>
      )}
      {!approved && (
        <Button
          size={size}
          variant="primary"
          className={grow}
          icon={<Check className="size-3.5" />}
          onClick={() => decide(approval.id, "approved", comment)}
        >
          Approve
        </Button>
      )}
    </div>
  );
}
