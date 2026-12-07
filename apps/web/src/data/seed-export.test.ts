import { expect, test, vi } from "vitest";

/**
 * Keeps the backend's demo seed in step with the demo data in this folder.
 *
 * The API loads `apps/api/src/opsdesk_api/seed/northstar.json` into PostgreSQL (`just seed`). This test builds the
 * same file from the TypeScript data and fails when the two differ. After changing the demo data, run
 * `just seed-export` to rewrite the file, then commit it.
 *
 * Timestamps are written relative to a fixed anchor, so the file is the same on every run. The loader shifts them
 * so that the anchor becomes the moment of seeding.
 */
const ANCHOR = "2026-01-01T06:00:00.000Z";
const SEED_FILE = "../../../api/src/opsdesk_api/seed/northstar.json";

// Formatted dates would freeze the anchor's date into text. Write a token instead; the loader formats it.
vi.mock("../lib/format", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  shortDate: (iso: string) => `{{date:${iso}}}`,
}));

test("the backend seed file matches the demo data", async () => {
  // The data modules read the clock once, when they are first imported.
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(ANCHOR) });
  const [{ company, settings, usage }, { integrations }, { agents }, { tasks }, { approvals }, { activity }] = await Promise.all([
    import("./company"),
    import("./integrations"),
    import("./agents"),
    import("./tasks"),
    import("./approvals"),
    import("./activity"),
  ]);
  vi.useRealTimers();

  const seed = {
    anchor: ANCHOR,
    company,
    settings,
    usage: { actionsUsed: usage.actionsUsed, actionsLimit: usage.actionsLimit, cost: usage.cost, byAgent: usage.byAgent },
    integrations,
    agents,
    tasks,
    approvals,
    activity,
  };
  await expect(`${JSON.stringify(seed, null, 2)}\n`).toMatchFileSnapshot(SEED_FILE);
});
