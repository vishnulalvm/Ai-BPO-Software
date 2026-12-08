/** Roles and permissions. The API is the authority: the lists of both come from its contract. */
import type { Schemas } from "./api";

export type Role = Schemas["Role"];
export type Permission = Schemas["Permission"];

/** Highest first. */
export const ROLES: Role[] = ["owner", "admin", "manager", "operator", "viewer"];

export const ROLE_LABEL: Record<Role, string> = {
  owner: "Owner",
  admin: "Admin",
  manager: "Manager",
  operator: "Operator",
  viewer: "Viewer",
};

export const ROLE_SUMMARY: Record<Role, string> = {
  owner: "Everything, including billing and deleting the company",
  admin: "Edits agents, integrations, settings and the team",
  manager: "Approves or rejects what agents ask for",
  operator: "Creates and manages tasks, chats with agents",
  viewer: "Sees everything, changes nothing",
};

const RANK: Record<Role, number> = { viewer: 0, operator: 1, manager: 2, admin: 3, owner: 4 };

/** Roles a person with `role` may hand out: their own level and below. */
export function grantableRoles(role: Role): Role[] {
  return ROLES.filter((candidate) => RANK[candidate] <= RANK[role]);
}

export function outranks(role: Role, other: Role): boolean {
  return RANK[role] > RANK[other];
}
