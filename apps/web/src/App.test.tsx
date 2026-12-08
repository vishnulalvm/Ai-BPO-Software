import { act, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import App from "./App";
import { mockApi, problem, signInAs } from "./test/api";
import { renderWithQueries } from "./test/render";
import { useStore } from "./store/useStore";
import { emptyReplies, replies, workspaceRoutes } from "./test/replies";

const go = (path: string) =>
  act(() => {
    window.location.hash = path;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });

beforeEach(() => {
  window.location.hash = "";
  // jsdom has no layout: some screens ask whether the window is wide.
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("App", () => {
  it("draws every screen for a company that has nothing yet", async () => {
    signInAs("owner");
    mockApi({ ...workspaceRoutes(emptyReplies()), "GET /members": { body: [] }, "GET /invitations": { body: [] } });

    renderWithQueries(<App />);

    expect(await screen.findByRole("heading", { name: "What should your agents work on?" })).toBeInTheDocument();
    expect(screen.getByText(/You need an agent first/)).toBeInTheDocument();

    go("/board");
    expect(document.title).toBe("Board | Opsdesk");
    expect(screen.getByRole("main")).not.toBeEmptyDOMElement();

    go("/agents");
    expect(screen.getByRole("main")).not.toBeEmptyDOMElement();

    for (const section of ["company", "team", "departments", "agents", "statuses", "rules", "notifications", "providers", "billing"]) {
      go(`/settings?section=${section}`);
      expect(screen.getByRole("button", { current: "page" })).toBeInTheDocument();
    }
    expect(screen.getByText(/actions used, no monthly limit/)).toBeInTheDocument();
  });

  it("keeps the header and says why when the company's data cannot be loaded", async () => {
    signInAs("owner");
    mockApi({ ...workspaceRoutes(), "GET /tasks": problem(403, "forbidden", "Your role does not allow this.") });

    renderWithQueries(<App />);

    expect(await screen.findByRole("alert")).toHaveTextContent("We couldn't load Northstar Distribution");
    expect(screen.getByRole("button", { name: /Account menu/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("loads the company again, without hiding the screen, when an action finds the data out of date", async () => {
    signInAs("owner");
    let decided = false;
    const data = replies();
    const calls = mockApi({
      ...workspaceRoutes(data),
      // Someone else approved the request after this browser loaded it.
      "GET /approvals": () => ({
        body: { items: decided ? [{ ...data.approvals[0]!, status: "approved" }] : data.approvals, nextCursor: null },
      }),
      "GET /tasks": () => ({
        body: { items: decided ? [{ ...data.tasks[0]!, status: "running" }] : data.tasks, nextCursor: null },
      }),
      "POST /approvals/approval-1/decision": () => {
        decided = true;
        return problem(409, "already-decided", "This request was already approved. Nothing was changed.");
      },
    });

    renderWithQueries(<App />);
    await screen.findByRole("heading", { name: "What should your agents work on?" });
    const loads = () => calls.filter((call) => call.method === "GET" && call.path === "/approvals").length;
    expect(loads()).toBe(1);

    await act(() => useStore.getState().decideApproval("approval-1", "rejected"));

    expect(screen.getByText("This request was already approved. Nothing was changed.")).toBeInTheDocument();
    await waitFor(() => expect(useStore.getState().approvals[0]?.status).toBe("approved"));
    expect(useStore.getState().tasks[0]?.status).toBe("running");
    expect(loads()).toBe(2);
    expect(screen.queryByText(/^Loading/)).not.toBeInTheDocument();
  });
});
