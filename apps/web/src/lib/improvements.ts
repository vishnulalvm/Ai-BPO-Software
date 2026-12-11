import type { ImprovementKind } from "../types";

/**
 * What each kind of suggestion is about, and what accepting it does. Only `instructions` changes anything by
 * itself: keep these sentences true to `ImprovementService.decide` in the API, and the one about Opsdesk itself
 * to what `opsdesk_api/feedback.py` reads.
 */
export const KIND_WORDS: Record<ImprovementKind, { label: string; next: string }> = {
  instructions: {
    label: "Agent's description",
    next: "Accepting puts the suggested description in place of the one the agent has now.",
  },
  workflow: {
    label: "Workflow",
    next: "Accepting changes nothing by itself. Change the agent's steps in its workflow.",
  },
  procedure: {
    label: "Missing rule",
    next: "Accepting changes nothing by itself. Decide the rule and write it down as a note under Knowledge.",
  },
  product: {
    label: "Opsdesk itself",
    next: "Nobody at your company can change this. Unless you reject it, the people who build Opsdesk can read this report, and they decide what is built.",
  },
};
