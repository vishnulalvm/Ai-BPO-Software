import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, TASK, replies } from "../test/replies";
import { Board } from "./Board";

const state = () => useStore.getState();

function load(role: Role, change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  change(data);
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

const column = () => screen.getByRole("region", { name: AGENT.name });
const lines = (menu: HTMLElement) =>
  within(menu)
    .getAllByRole("menuitem")
    .map((item) => item.textContent);

beforeEach(() => {
  window.localStorage.clear();
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("an agent with no task", () => {
  it("says it is free and offers a task, with the agent chosen", async () => {
    const user = userEvent.setup();
    load("owner", (data) => {
      data.tasks = [];
    });
    mockApi({});
    renderWithQueries(<Board />);

    expect(within(column()).getByText("I’m free!")).toBeInTheDocument();
    expect(within(column()).getByText("No tasks at the moment.")).toBeInTheDocument();
    await user.click(within(column()).getByRole("button", { name: `Give ${AGENT.name} a task` }));

    expect(within(screen.getByRole("dialog")).getByRole("combobox", { name: /agent/i })).toHaveValue(AGENT.id);
  });

  it("offers no task to someone who may not add one, and says so when the agent is paused", () => {
    load("viewer", (data) => {
      data.tasks = [];
      data.agents = data.agents.map((agent) => ({ ...agent, paused: true }));
    });
    mockApi({});
    renderWithQueries(<Board />);

    expect(within(column()).getByText("Paused", { selector: "p.font-semibold" })).toBeInTheDocument();
    expect(within(column()).queryByText("I’m free!")).not.toBeInTheDocument();
    expect(within(column()).queryByRole("button", { name: /^Give / })).not.toBeInTheDocument();
  });
});

describe("a right click on the board", () => {
  it("opens the agent's options on its column", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    renderWithQueries(<Board />);

    fireEvent.contextMenu(within(column()).getByRole("heading", { name: new RegExp(AGENT.name) }));
    const menu = screen.getByRole("menu", { name: `Options for ${AGENT.name}` });
    expect(lines(menu)).toEqual([
      "Chat with agent",
      "Edit workflow",
      "Add task",
      "Move to first",
      "Move left",
      "Move right",
      "Pause agent",
    ]);

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("opens the task's options on a task, not the agent's, and opens the task from there", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    renderWithQueries(<Board />);

    fireEvent.contextMenu(screen.getByRole("button", { name: TASK.title }));
    expect(screen.getAllByRole("menu")).toHaveLength(1);
    const menu = screen.getByRole("menu", { name: `Options for ${TASK.title}` });
    expect(within(menu).getByText(TASK.ref)).toBeInTheDocument();
    expect(lines(menu)[0]).toBe("Open task");
    // A click in the menu is not a click on the card under it.
    fireEvent.click(menu);
    expect(state().drawerTaskId).toBeNull();

    await user.click(within(menu).getByRole("menuitem", { name: "Open task" }));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(state().drawerTaskId).toBe(TASK.id);
  });
});
