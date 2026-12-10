import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import { followCompany } from "../api/live";
import { planWords, usedPercent } from "../components/UsagePanel";
import { UsageNotice } from "../components/UsageNotice";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, eventStream, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { USAGE, emptyReplies, replies } from "../test/replies";
import { Settings } from "./Settings";

type Usage = Schemas["UsageOut"];

const state = () => useStore.getState();
const NOVEMBER: Usage = {
  ...USAGE,
  periodStart: "2026-11-01T00:00:00+05:30",
  periodEnd: "2026-12-01T00:00:00+05:30",
  current: false,
  actionsUsed: 90,
  costMinor: 4_500,
  byAgent: [],
  byDay: [{ day: "2026-11-20", actions: 90, costMinor: 4_500 }],
  byModel: [],
  byConnection: [],
};

function load(role: Role = "owner", usage: Usage = USAGE) {
  const own = signInAs(role);
  state().hydrate(own.company.id, toWorkspace({ ...replies(), usage }, ASHA, own));
}

/** The usage screen, with the server answering for each month. */
function open(usage: Usage = USAGE, role: Role = "owner") {
  load(role, usage);
  const calls = mockApi({
    "GET /usage": (call) => ({ body: call.query.get("month") === "2026-11" ? NOVEMBER : usage }),
    "GET /usage/export": new Response("day,provider\n2026-12-01,claude\n", { headers: { "Content-Type": "text/csv" } }),
  });
  renderWithQueries(<Settings section="billing" />);
  return calls;
}

/** The line that says how much of the month is used, once it reads so. */
const used = (words: string) => waitFor(() => expect(screen.getByText(/actions used/)).toHaveTextContent(words));

const rows = (name: string) =>
  within(screen.getByRole("table", { name }))
    .getAllByRole("row")
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    );

beforeEach(() => load());

describe("what a plan and a month say", () => {
  it("puts a plan in a sentence", () => {
    expect(planWords({ name: "Starter", actionsIncluded: 2000, atLimit: "stop" })).toBe(
      "2,000 agent actions a month. When they are used up, agents stop until the next month.",
    );
    expect(planWords({ name: "Growth", actionsIncluded: 10000, atLimit: "continue" })).toBe(
      "10,000 agent actions a month. When they are used up, agents go on working.",
    );
    expect(planWords({ name: "Pilot", actionsIncluded: null, atLimit: "continue" })).toBe("No limit on agent actions.");
  });

  it("counts the share that is used the way the server does", () => {
    expect(usedPercent({ actionsUsed: 1599, actionsLimit: 2000 })).toBe(79);
    expect(usedPercent({ actionsUsed: 2600, actionsLimit: 2000 })).toBe(130);
    expect(usedPercent({ actionsUsed: 0, actionsLimit: 0 })).toBe(100);
    expect(usedPercent({ actionsUsed: 9, actionsLimit: null })).toBeNull();
  });
});

describe("the usage screen", () => {
  it("shows the month against the plan and where the actions went", async () => {
    open();

    expect(screen.getByText(/of 5,000 actions used/)).toHaveTextContent("1,240 of 5,000 actions used");
    expect(screen.getByRole("progressbar", { name: "Actions used in December 2026" })).toHaveAttribute("aria-valuenow", "24");
    expect(screen.getByText(/Opsdesk sets the plan with you/)).toHaveTextContent(
      "Starter plan. 5,000 agent actions a month. When they are used up, agents stop until the next month. Opsdesk sets the plan with you; it cannot be changed here.",
    );
    expect(screen.getByText(/^Cost of the AI models/)).toHaveTextContent("Cost of the AI models ₹3,180");
    // A quarter of the month is no reason to say anything.
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    await waitFor(() => expect(rows("Usage by agent in December 2026")).toEqual([["Accounts agent", "1,240", "27,10,000", "₹3,180"]]));
    expect(rows("Model calls in December 2026")).toEqual([
      ["Claudeclaude-sonnet-5-5", "Opsdesk", "1,8904 failed", "24,00,000", "3,10,000", "₹3,180"],
    ]);
    expect(rows("Use of connections in December 2026")).toEqual([["Gmail", "86"]]);
    expect(rows("Actions per day in December 2026")).toEqual([
      ["1 December", "400", "₹1,000"],
      ["3 December", "840", "₹2,180"],
    ]);
  });

  it("reads a day of the chart with the arrow keys", async () => {
    open();
    const chart = screen.getByRole("group", { name: /^Actions per day in December 2026/ });

    // Focus lands on the last day something happened.
    fireEvent.focus(chart);
    expect(chart).toHaveTextContent(/^840 actions3 December · ₹2,180$/);

    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(chart).toHaveTextContent(/^0 actions2 December$/);
    fireEvent.keyDown(chart, { key: "Home" });
    expect(chart).toHaveTextContent("400 actions1 December · ₹1,000");
    fireEvent.keyDown(chart, { key: "End" });
    expect(chart).toHaveTextContent("0 actions31 December");

    fireEvent.blur(chart);
    expect(chart).not.toHaveTextContent("actions");
  });

  it("reads another month when it is chosen", async () => {
    const user = userEvent.setup();
    const calls = open();

    await user.selectOptions(screen.getByRole("combobox", { name: "Month" }), "November 2026");

    await used("90 of 5,000 actions used");
    expect(calls.some((call) => call.path === "/usage" && call.query.get("month") === "2026-11")).toBe(true);
    expect(screen.getByRole("progressbar", { name: "Actions used in November 2026" })).toBeInTheDocument();
    // Nothing is said about a limit in a month that is over, and nothing is listed that the month does not have.
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: /Usage by agent/ })).not.toBeInTheDocument();

    await user.selectOptions(screen.getByRole("combobox", { name: "Month" }), "December 2026");
    await used("1,240 of 5,000 actions used");
  });

  it.each([
    [{ actionsUsed: 4100 }, "82% of this month's actions are used. At 100% agents stop until 1 January."],
    [{ actionsUsed: 4100, plan: { ...USAGE.plan, atLimit: "continue" } }, "82% of this month's actions are used."],
    [
      { actionsUsed: 5200, plan: { ...USAGE.plan, atLimit: "continue" } },
      "This month's actions are used up. Agents go on working, above what your plan includes.",
    ],
    [
      { actionsUsed: 5000, stopped: true },
      "This month's actions are used up, so agents do no more work until 1 January. To go on sooner, ask Opsdesk to raise your plan.",
    ],
  ])("says where the month stands near its limit: %#", async (change, words) => {
    open({ ...USAGE, ...change } as Usage);

    expect(await screen.findByRole("status")).toHaveTextContent(words);
  });

  it("has no limit to show for a plan without one, and no chart for a month without work", async () => {
    open(emptyReplies().usage);

    expect(await screen.findByText(/actions used, no monthly limit/)).toHaveTextContent("0 actions used, no monthly limit");
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.getByText("Agents did nothing in December 2026.")).toBeInTheDocument();
    expect(screen.getByText(/Opsdesk sets the plan with you/)).toHaveTextContent("Pilot plan. No limit on agent actions.");
  });

  it("gives who manages billing the month's model calls as a file", async () => {
    const user = userEvent.setup();
    const calls = open();
    const saved: string[] = [];
    URL.createObjectURL = vi.fn(() => "blob:usage");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download);
    });

    await user.click(screen.getByRole("button", { name: "Download model usage (CSV)" }));

    await waitFor(() => expect(saved).toEqual(["opsdesk-model-usage-2026-12.csv"]));
    expect(calls.find((call) => call.path === "/usage/export")!.query.get("month")).toBe("2026-12");
  });

  it("offers no download to someone who does not manage billing", async () => {
    open(USAGE, "admin");

    await used("1,240 of 5,000 actions used");
    expect(screen.queryByRole("button", { name: /Download/ })).not.toBeInTheDocument();
  });

  it("says so when the month cannot be read, and tries again", async () => {
    const user = userEvent.setup();
    let down = true;
    load();
    mockApi({ "GET /usage": () => (down ? problem(500, "internal-error", "Something went wrong on our side.") : { body: NOVEMBER }) });
    renderWithQueries(<Settings section="billing" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("The usage could not be loaded. Something went wrong on our side.");
    down = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));

    await used("90 of 5,000 actions used");
  });
});

describe("agents that the plan has stopped", () => {
  let stop = () => {};
  afterEach(() => stop());

  it("is said on every page, until the plan is raised", async () => {
    renderWithQueries(<UsageNotice />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    // The company is told that its month is used up: the browser reads where it stands.
    const stream = eventStream();
    let usage: Usage = { ...USAGE, actionsUsed: 5000, stopped: true };
    const calls = mockApi({ "GET /stream": stream.reply, "GET /usage": () => ({ body: usage }) });
    stop = followCompany(0);
    await waitFor(() => expect(state().live).toBe("live"));
    stream.send("usage.noticed", { id: "company-northstar" });

    const notice = await screen.findByRole("status");
    expect(notice).toHaveTextContent("This month's agent actions are used up.");
    expect(notice).toHaveTextContent("Agents do no more work until 1 January, or until Opsdesk raises your plan.");
    expect(within(notice).getByRole("link", { name: "See usage" })).toHaveAttribute("href", "#/settings?section=billing");

    usage = { ...USAGE, actionsUsed: 5000, actionsLimit: 20000, plan: { ...USAGE.plan, actionsIncluded: 20000 } };
    stream.send("usage.plan", { id: "company-northstar" });

    await waitFor(() => expect(screen.queryByRole("status")).not.toBeInTheDocument());
    expect(calls.filter((call) => call.path === "/usage")).toHaveLength(2);
    expect(state().usage.actionsLimit).toBe(20000);
  });

  it("is quiet for a company that is not loaded", () => {
    act(() => state().receiveUsage({ ...state().usage, stopped: true }));
    signInAs("owner");
    useStore.setState({ workspaceId: "another-company" });

    renderWithQueries(<UsageNotice />);

    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
