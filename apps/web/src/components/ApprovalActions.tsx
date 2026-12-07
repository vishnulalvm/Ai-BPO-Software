import { Check, X } from "lucide-react";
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

/** Approve and Reject for one pending approval. Updates local demo state only. */
export function ApprovalActions({ approval, size = "sm", comment, fill }: ApprovalActionsProps) {
  const decide = useStore((s) => s.decideApproval);
  const grow = fill ? "flex-1" : "";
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
