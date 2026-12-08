import { activity } from "../data/activity";
import { agents } from "../data/agents";
import { approvals } from "../data/approvals";
import { company, settings, usage } from "../data/company";
import { integrations } from "../data/integrations";
import { tasks } from "../data/tasks";
import { useStore, type Workspace } from "../store/useStore";

/** The demo company (the same data the API is seeded with), in the shape the screens use. */
export const demoWorkspace = (): Workspace =>
  structuredClone({
    company: { ...company, version: 1 },
    agents: agents.map((agent) => ({ ...agent, version: 1 })),
    tasks,
    approvals,
    activity,
    integrations,
    settings: { ...settings, version: 1 },
    usage,
    chats: [],
    schedules: [],
  });

/** Puts the demo company in the store, as if it had just loaded from the API. Matches `signInAs`. */
export function loadDemo() {
  useStore.getState().hydrate("company-northstar", demoWorkspace());
}
