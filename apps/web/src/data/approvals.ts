import type { Approval } from "../types";
import { ago, daysAgo } from "./clock";

/** A request as the seed file holds it. What the server adds when it loads one (its reference, who decides) is not here. */
export type SeedApproval = Pick<Approval, "id" | "taskId" | "agentId" | "action" | "reason" | "requestedAt" | "status"> &
  Partial<Pick<Approval, "amount" | "decidedAt" | "comment">>;

/** Every pending approval points at a task whose status is "waiting_approval". */
export const approvals: SeedApproval[] = [
  {
    id: "APR-311",
    taskId: "ACC-7836",
    agentId: "accounts",
    action: "Release the payment run to 7 vendors",
    reason: "Every payment run is approved by a person before the bank file is exported.",
    amount: 842500,
    requestedAt: ago(52),
    status: "pending",
  },
  {
    id: "APR-314",
    taskId: "ACC-7839",
    agentId: "accounts",
    action: "Post the invoice to Tally as a purchase entry",
    reason: "The invoice total is above the ₹1,00,000 auto-posting limit.",
    amount: 184500,
    requestedAt: ago(5),
    status: "pending",
  },
  {
    id: "APR-313",
    taskId: "PUR-1024",
    agentId: "purchase",
    action: "Send purchase order PO-1024 to Om Sai Hardware",
    reason: "The Purchase Agent needs approval for every purchase order.",
    amount: 248000,
    requestedAt: ago(11),
    status: "pending",
  },
  {
    id: "APR-312",
    taskId: "HR-0912",
    agentId: "hr",
    action: "Approve leave for 3 warehouse staff",
    reason: "Leave and attendance changes are approved by a manager.",
    requestedAt: ago(34),
    status: "pending",
  },
  {
    id: "APR-306",
    taskId: "INV-5538",
    agentId: "inventory",
    action: "Share the low-stock list with the Purchase Agent",
    reason: "First run of this task after the reorder levels were changed.",
    requestedAt: ago(240),
    status: "approved",
    decidedAt: ago(233),
    comment: "Reorder levels look right.",
  },
  {
    id: "APR-298",
    taskId: "ACC-7820",
    agentId: "accounts",
    action: "Post a ₹4,12,000 advance to Trident Logistics",
    reason: "The vendor has no open purchase order.",
    amount: 412000,
    requestedAt: daysAgo(1),
    status: "rejected",
    decidedAt: daysAgo(1),
    comment: "Wait for the signed contract.",
  },
];
