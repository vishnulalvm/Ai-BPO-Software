import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import App from "./App";
import { mockApi, problem, signInAs } from "./test/api";
import { renderWithQueries } from "./test/render";
import { useStore } from "./store/useStore";
import userEvent from "@testing-library/user-event";
import { TASK, TASK_DETAIL, emptyReplies, file, replies, workspaceRoutes } from "./test/replies";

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

    // With no agent to write to, an owner is offered the team designer, which proposes the first ones.
    expect(await screen.findByRole("heading", { name: "Which agents does your company need?" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Message to the team designer" })).toBeInTheDocument();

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

  it("says so when nothing is running the tasks, and stays quiet while agents work", async () => {
    const own = signInAs("owner");
    let running = true;
    mockApi({ ...workspaceRoutes(emptyReplies()), "GET /engine": () => ({ body: { running } }) });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(client.getQueryData(["engine", own.company.id])).toEqual({ running: true }));
    expect(screen.queryByText("Agents are not working right now.")).not.toBeInTheDocument();

    // The worker stops. The page asks again every 20 seconds; the test does not wait for that.
    running = false;
    await act(() => client.invalidateQueries({ queryKey: ["engine"] }));

    expect(await screen.findByText("Agents are not working right now.")).toBeInTheDocument();
    expect(screen.getByText("Tasks keep their place and go on when the agents are back.")).toBeInTheDocument();
  });

  it("opens a file over the task it is on, and Escape closes the file only", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    const data = replies();
    const notes = file("f1", "notes.txt", { kind: "document", pages: null, made: true });
    data.tasks = [{ ...TASK, files: [notes] }];
    mockApi({
      ...workspaceRoutes(data),
      "GET /tasks/task-1": { body: { ...TASK_DETAIL, files: [notes] } },
      "GET /files/f1/preview": { body: { kind: "text", sheets: [], blocks: [], text: "Call the bank.", more: false } },
    });
    renderWithQueries(<App />);
    await screen.findByRole("heading", { name: "How can Opsdesk help?" });
    act(() => useStore.getState().openTask("task-1"));

    const card = await screen.findByRole("button", { name: /^notes\.txt/ });
    await user.click(card);
    expect(await screen.findByText("Call the bank.")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "notes.txt" })).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "notes.txt" })).not.toBeInTheDocument();
    // The task is still open, and the keyboard is back where the person was.
    expect(useStore.getState().drawerTaskId).toBe("task-1");
    expect(card).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(useStore.getState().drawerTaskId).toBeNull();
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
    const data = replies();
    const calls = mockApi({
      ...workspaceRoutes(data),
      "POST /approvals/approval-1/decision": () => {
        // Someone else approved the request after this browser loaded it.
        data.approvals[0]!.status = "approved";
        data.tasks[0]!.status = "running";
        return problem(409, "already-decided", "This request was already approved. Nothing was changed.");
      },
    });

    renderWithQueries(<App />);
    await screen.findByRole("heading", { name: "How can Opsdesk help?" });
    const loads = () => calls.filter((call) => call.method === "GET" && call.path === "/approvals").length;
    expect(loads()).toBe(1);

    await act(() => useStore.getState().decideApproval("approval-1", "rejected"));

    expect(screen.getByText("This request was already approved. Nothing was changed.")).toBeInTheDocument();
    // The request no longer waits, so it is not among the ones that load with the company.
    await waitFor(() => expect(useStore.getState().approvals).toEqual([]));
    expect(useStore.getState().tasks[0]?.status).toBe("running");
    expect(loads()).toBe(2);
    expect(screen.queryByText(/^Loading/)).not.toBeInTheDocument();
  });
});
