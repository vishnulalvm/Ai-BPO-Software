import { vi } from "vitest";
import type { Membership, SessionUser } from "../store/useSession";
import { useSession } from "../store/useSession";
import type { Permission, Role } from "../lib/permissions";

export interface Call {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: unknown;
}

type Reply = { status?: number; body?: unknown } | ((call: Call) => { status?: number; body?: unknown });

/**
 * Replaces `fetch` with a table of replies keyed by "METHOD /path" (the path after `/api/v1`).
 * Returns the calls made, in order. A request with no reply fails the test with a clear message.
 */
export function mockApi(routes: Record<string, Reply>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const call: Call = {
        method: init.method ?? "GET",
        path: url.replace("/api/v1", ""),
        headers: (init.headers ?? {}) as Record<string, string>,
        body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
      };
      calls.push(call);
      const route = routes[`${call.method} ${call.path}`];
      if (!route) throw new Error(`No mocked reply for ${call.method} ${call.path}`);
      const { status = 200, body } = typeof route === "function" ? route(call) : route;
      return new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: { "Content-Type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    }),
  );
  return calls;
}

export function problem(status: number, code: string, detail: string) {
  return { status, body: { type: `/problems/${code}`, title: code, status, detail } };
}

const PERMISSIONS: Record<Role, Permission[]> = {
  viewer: [],
  operator: ["tasks.create", "tasks.manage", "chat.use", "schedules.manage"],
  manager: ["tasks.create", "tasks.manage", "chat.use", "schedules.manage", "approvals.decide"],
  admin: [
    "tasks.create",
    "tasks.manage",
    "chat.use",
    "schedules.manage",
    "approvals.decide",
    "agents.edit",
    "integrations.manage",
    "settings.edit",
    "members.manage",
  ],
  owner: [
    "tasks.create",
    "tasks.manage",
    "chat.use",
    "schedules.manage",
    "approvals.decide",
    "agents.edit",
    "integrations.manage",
    "settings.edit",
    "members.manage",
    "billing.manage",
    "company.delete",
  ],
};

export const ASHA: SessionUser = { id: "user-asha", email: "asha@northstar.example", name: "Asha Menon" };

export function membership(role: Role, name = "Northstar Distribution", id = "company-northstar"): Membership {
  return {
    company: {
      id,
      slug: name.toLowerCase().replaceAll(" ", "-"),
      name,
      industry: "",
      location: "",
      timezone: "Asia/Kolkata",
      currency: "INR",
      locale: "en-IN",
    },
    role,
    title: "",
    permissions: PERMISSIONS[role],
  };
}

/** Puts the session store in the state it has after sign-in, as `role` in one company. */
export function signInAs(role: Role, user: SessionUser = ASHA) {
  const own = membership(role);
  useSession.setState({ status: "ready", error: null, user, memberships: [own], companyId: own.company.id });
  return own;
}
