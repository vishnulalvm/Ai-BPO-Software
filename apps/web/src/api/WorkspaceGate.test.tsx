import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ApiError } from "../lib/api";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { ASHA, membership, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, COMPANY, TASK, emptyReplies, workspaceRoutes } from "../test/replies";
import { WorkspaceGate } from "./WorkspaceGate";
import { createQueryClient } from "./queryClient";

/** Stands in for the screens: shows which company's data they would draw. */
function Loaded() {
  const tasks = useStore((s) => s.tasks);
  const agents = useStore((s) => s.agents);
  return (
    <p>
      {agents.length} agents, tasks: {tasks.map((task) => task.ref).join(" ")}
    </p>
  );
}

const renderGate = () =>
  renderWithQueries(
    <WorkspaceGate>
      <Loaded />
    </WorkspaceGate>,
  );

describe("WorkspaceGate", () => {
  it("says what it is loading, then shows the screens with the company's data", async () => {
    signInAs("manager");
    const calls = mockApi(workspaceRoutes());

    renderGate();

    expect(screen.getByRole("status")).toHaveTextContent("Loading Northstar Distribution…");
    expect(await screen.findByText("1 agents, tasks: ACC-7842")).toBeInTheDocument();
    expect(useStore.getState()).toMatchObject({ workspaceId: "company-northstar", company: { name: "Northstar Distribution" } });
    expect(calls).toHaveLength(11);
    expect(calls.every((call) => call.method === "GET")).toBe(true);
  });

  it("follows the cursor until it has every task", async () => {
    signInAs("manager");
    const second = { ...TASK, id: "task-2", ref: "ACC-7843" };
    const calls = mockApi({
      ...workspaceRoutes(),
      "GET /tasks": ({ query }) =>
        query.get("cursor") === "page-2"
          ? { body: { items: [second], nextCursor: null } }
          : { body: { items: [TASK], nextCursor: "page-2" } },
    });

    renderGate();

    expect(await screen.findByText("1 agents, tasks: ACC-7842 ACC-7843")).toBeInTheDocument();
    const taskCalls = calls.filter((call) => call.path === "/tasks");
    expect(taskCalls.map((call) => call.query.get("cursor"))).toEqual([null, "page-2"]);
    expect(taskCalls[0]?.query.get("limit")).toBe("100");
  });

  it("shows a company with nothing in it", async () => {
    signInAs("owner");
    mockApi(workspaceRoutes(emptyReplies()));

    renderGate();

    expect(await screen.findByText("0 agents, tasks:")).toBeInTheDocument();
  });

  it("explains a failure and loads on the next try", async () => {
    const user = userEvent.setup();
    signInAs("manager");
    let down = true;
    mockApi({
      ...workspaceRoutes(),
      "GET /agents": () => (down ? problem(403, "forbidden", "Your role does not allow this.") : { body: [AGENT] }),
    });

    renderGate();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We couldn't load Northstar Distribution");
    expect(alert).toHaveTextContent("Your role does not allow this.");
    expect(screen.queryByText(/agents, tasks/)).not.toBeInTheDocument();

    down = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("1 agents, tasks: ACC-7842")).toBeInTheDocument();
  });

  it("loads the other company after a switch and never draws the first one's data for it", async () => {
    const northstar = membership("manager");
    const acme = membership("owner", "Acme Traders", "company-acme");
    useSession.setState({ status: "ready", user: ASHA, memberships: [northstar, acme], companyId: northstar.company.id });
    const acmeData = { ...emptyReplies(), company: { ...COMPANY, id: "company-acme", name: "Acme Traders", departments: [] } };
    // The replies are picked by the company the request names, as the API does.
    const routes = Object.fromEntries(
      Object.keys(workspaceRoutes()).map((key) => [
        key,
        ({ headers }: { headers: Headers }) =>
          (headers.get("X-Company-ID") === "company-acme" ? workspaceRoutes(acmeData) : workspaceRoutes())[key as "GET /company"],
      ]),
    );
    mockApi(routes);
    renderGate();
    expect(await screen.findByText("1 agents, tasks: ACC-7842")).toBeInTheDocument();

    useSession.getState().switchCompany("company-acme");

    expect(await screen.findByRole("status")).toHaveTextContent("Loading Acme Traders…");
    expect(screen.queryByText(/ACC-7842/)).not.toBeInTheDocument();
    expect(await screen.findByText("0 agents, tasks:")).toBeInTheDocument();
    expect(useStore.getState().workspaceId).toBe("company-acme");
  });
});

describe("retries", () => {
  const retry = createQueryClient().getDefaultOptions().queries?.retry as (failures: number, error: unknown) => boolean;

  it("tries again when the server could not be reached or had a fault", () => {
    expect(retry(0, new ApiError(0, "network", ""))).toBe(true);
    expect(retry(1, new ApiError(503, "http-503", ""))).toBe(true);
  });

  it("gives up after 2 retries, and at once for an answer that will not change", () => {
    expect(retry(2, new ApiError(503, "http-503", ""))).toBe(false);
    expect(retry(0, new ApiError(403, "forbidden", ""))).toBe(false);
    expect(retry(0, new Error("bug"))).toBe(false);
  });
});
