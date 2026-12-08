import { Check, X } from "lucide-react";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Approval } from "../types";
import { Button } from "./ui/Button";

interface ApprovalActionsProps {
  approval: Approval;
  size?: "sm" | "md";
  comment?: string;
  /** Stretch the two buttons to fill the row, as on task cards. */
  fill?: boolean;
}

/** Approve and Reject for one pending approval. People whose role cannot decide see who can instead. */
export function ApprovalActions({ approval, size = "sm", comment, fill }: ApprovalActionsProps) {
  const decide = useStore((s) => s.decideApproval);
  const canDecide = useCan("approvals.decide");
  const grow = fill ? "flex-1" : "";
  if (!canDecide) return <p className="relative z-1 text-caption text-ink-2">A manager, admin or owner can approve this.</p>;
  return (
    <div className="relative z-1 flex items-center gap-2">
      <Button
        size={size}
        variant="danger"
        className={grow}
        icon={<X className="size-3.5" />}
        onClick={() => decide(approval.id, "rejected", comment)}
      >
        Reject
      </Button>
      <Button
        size={size}
        variant="primary"
        className={grow}
        icon={<Check className="size-3.5" />}
        onClick={() => decide(approval.id, "approved", comment)}
      >
        Approve
      </Button>
    </div>
  );
}
