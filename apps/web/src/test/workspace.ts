import { activity } from "../data/activity";
import { agents } from "../data/agents";
import { approvals } from "../data/approvals";
import { company, settings, usage } from "../data/company";
import { integrations } from "../data/integrations";
import { tasks } from "../data/tasks";
import { useStore, type Workspace } from "../store/useStore";
import type { Task, TaskCount, Usage } from "../types";

/** What the server's task summary says for these tasks. */
export function countTasks(tasks: Pick<Task, "agentId" | "status">[]): TaskCount[] {
  const counts = new Map<string, TaskCount>();
  for (const { agentId, status } of tasks) {
    const key = `${agentId} ${status}`;
    counts.set(key, { agentId, status, count: (counts.get(key)?.count ?? 0) + 1 });
  }
  return [...counts.values()];
}

/** The demo company's month as the server would give it: the seed's totals, on the Growth plan. */
export const demoUsage = (): Usage => ({
  month: "2026-12",
  periodLabel: usage.periodLabel,
  nextPeriod: "1 January",
  current: true,
  months: ["2026-12"],
  plan: { name: "Growth", actionsIncluded: usage.actionsLimit, atLimit: "continue" },
  actionsUsed: usage.actionsUsed,
  actionsLimit: usage.actionsLimit,
  stopped: false,
  tokensIn: 0,
  tokensOut: 0,
  cost: usage.cost,
  ownKeyCost: 0,
  byAgent: usage.byAgent.map((row) => ({ ...row, tokensIn: 0, tokensOut: 0, cost: 0 })),
  byDay: [{ day: "2026-12-07", actions: usage.actionsUsed, cost: usage.cost }],
  byModel: [],
  byConnection: [],
});

/** The demo company (the same data the API is seeded with), in the shape the screens use. */
export const demoWorkspace = (): Workspace =>
  structuredClone({
    company: { ...company, version: 1 },
    agents: agents.map((agent) => ({ ...agent, skills: [], servers: [], files: [], version: 1 })),
    tasks,
    olderTasks: null,
    taskCounts: countTasks(tasks),
    // As the server gives them out: a reference, one reason, anyone who may approve, and nobody's answer yet.
    approvals: approvals.map((approval) => ({
      ...approval,
      ref: approval.id,
      reasons: [approval.reason],
      approver: "manager" as const,
      needed: 1,
      decisions: [],
    })),
    activity,
    integrations: integrations.map((integration) => ({ ...integration, connectable: false })),
    office: null,
    // Opsdesk pays the providers, and has an account with each: the ones that are switched on are ready.
    providers: (["claude", "openai", "gemini"] as const).map((provider) => ({
      provider,
      hasKey: false,
      ready: settings.enabledProviders[provider],
    })),
    settings: { ...settings, fileRetentionDays: null, hierarchy: false, version: 1 },
    usage: demoUsage(),
    chats: [],
    schedules: [],
    flows: [],
    notifications: [],
    olderNotifications: null,
    unread: 0,
  });

/** Puts the demo company in the store, as if it had just loaded from the API. Matches `signInAs`. */
export function loadDemo() {
  useStore.getState().hydrate("company-northstar", demoWorkspace());
}
