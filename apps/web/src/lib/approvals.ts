/** Words and small rules about approval requests and the rules that make them. The API decides; this is for showing. */
import type { ActionKind, Approval, Approver, ApprovalRule, PartyMatch } from "../types";
import { money } from "./format";
import type { Role } from "./permissions";

const RANK: Record<Role, number> = { viewer: 0, operator: 1, manager: 2, admin: 3, owner: 4 };

/** Who may decide a request, as a sentence starts. */
export const APPROVER_WHO: Record<Approver, string> = {
  manager: "A manager, admin or owner",
  admin: "An admin or the owner",
  owner: "The owner",
};

/** The same, as a choice in a form. */
export const APPROVER_LABEL: Record<Approver, string> = {
  manager: "Anyone who may approve",
  admin: "An admin or the owner",
  owner: "The owner",
};

export const APPROVERS: Approver[] = ["manager", "admin", "owner"];

export const KIND_LABEL: Record<ActionKind, string> = {
  posting: "Entries in the books",
  payment: "Payments",
  email: "Emails that are sent",
  sheet: "Changes to a spreadsheet",
  file: "Files saved in a shared folder",
  other: "Other changes outside Opsdesk",
};

/** The kinds a rule can be about, in the order the form lists them. */
export const KINDS: ActionKind[] = ["posting", "payment", "email", "sheet", "file"];

export const PARTY_LABEL: Record<PartyMatch, string> = {
  any: "Anyone",
  new: "Someone Opsdesk has done nothing with before",
  listed: "Only the names on this list",
  unlisted: "Anyone who is not on this list",
};

export const PARTIES: PartyMatch[] = ["any", "new", "listed", "unlisted"];

/** Whether a person with this role may decide a request that asks for this approver. */
export function mayDecide(role: Role | undefined, approver: Approver): boolean {
  return role !== undefined && RANK[role] >= RANK[approver];
}

export function approvalsGiven(approval: Approval): number {
  return approval.decisions.filter((decision) => decision.approved).length;
}

/** "1 of 2 approvals", for a request that needs more than one person. Null for the others. */
export function approvalCount(approval: Approval): string | null {
  return approval.needed > 1 ? `${approvalsGiven(approval)} of ${approval.needed} approvals` : null;
}

/** What a rule asks for, in one line: "Payments above ₹1,00,000 · the owner decides · two people". */
export function ruleSummary(rule: ApprovalRule): string {
  const kinds = rule.actions.length ? rule.actions.map((kind) => KIND_LABEL[kind]).join(", ") : "Every change outside Opsdesk";
  const parts = [rule.threshold !== undefined ? `${kinds} above ${money(rule.threshold)}` : kinds];
  if (rule.parties === "new") parts.push("first time with that party");
  if (rule.parties === "listed") parts.push(`for ${count(rule.partyNames.length)} on its list`);
  if (rule.parties === "unlisted") parts.push(`for anyone but the ${count(rule.partyNames.length)} on its list`);
  if (rule.approver !== "manager") parts.push(rule.approver === "owner" ? "the owner decides" : "an admin or the owner decides");
  if (rule.approvalsNeeded === 2) parts.push("two people must approve");
  return parts.join(" · ");
}

const count = (names: number) => `${names} ${names === 1 ? "name" : "names"}`;
