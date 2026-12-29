import { act, fireEvent, screen, within } from "@testing-library/react";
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

describe("the list with no task", () => {
  beforeEach(() => window.localStorage.setItem("opsdesk-board-view", "list"));

  it("says there are no tasks, not that there are no agents, and offers to give one", async () => {
    const user = userEvent.setup();
    load("owner", (data) => {
      data.tasks = [];
    });
    mockApi({});
    renderWithQueries(<Board />);

    expect(screen.getByText("No tasks yet")).toBeInTheDocument();
    expect(screen.getByText("This list shows tasks only. To see your agents, switch to Board.")).toBeInTheDocument();
    expect(screen.queryByText("No agents switched on")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Give an agent a task" }));

    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("offers nothing to someone who may not add a task", () => {
    load("viewer", (data) => {
      data.tasks = [];
    });
    mockApi({});
    renderWithQueries(<Board />);

    expect(screen.getByText("No tasks yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Give an agent a task" })).not.toBeInTheDocument();
  });

  it("says that no agent is switched on when that is so", () => {
    load("owner", (data) => {
      data.tasks = [];
      data.agents = data.agents.map((agent) => ({ ...agent, enabled: false }));
    });
    mockApi({});
    renderWithQueries(<Board />);

    expect(screen.getByText("No agents switched on")).toBeInTheDocument();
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

describe("the order of the columns", () => {
  const FREE = { ...AGENT, id: "free-1", name: "Free One" };
  const FREE_TOO = { ...AGENT, id: "free-2", name: "Free Two" };
  const names = () => screen.getAllByRole("region").map((region) => region.getAttribute("aria-label"));

  it("puts agents that have work first and the free ones last, each group in the person's own order", () => {
    load("owner", (data) => {
      data.agents = [FREE, FREE_TOO, ...data.agents];
    });
    mockApi({});
    renderWithQueries(<Board />);

    expect(names()).toEqual([AGENT.name, "Free One", "Free Two"]);
    // Once its work is finished it is free like the others, and stands where the person put it.
    act(() => useStore.setState((s) => ({ tasks: s.tasks.map((task) => ({ ...task, status: "completed" as const })) })));
    expect(names()).toEqual(["Free One", "Free Two", AGENT.name]);
  });

  it("moves a free agent among the free ones only", async () => {
    const user = userEvent.setup();
    load("owner", (data) => {
      data.agents = [FREE, FREE_TOO, ...data.agents];
    });
    mockApi({});
    renderWithQueries(<Board />);

    await user.click(screen.getByRole("button", { name: "Free One options" }));
    expect(screen.getByRole("menuitem", { name: "Move left" })).toBeDisabled();
    await user.click(screen.getByRole("menuitem", { name: "Move right" }));

    expect(names()).toEqual([AGENT.name, "Free Two", "Free One"]);
  });
});
