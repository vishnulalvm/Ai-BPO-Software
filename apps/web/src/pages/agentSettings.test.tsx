import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import { ServerSignIn } from "../components/ServerSignIn";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { rememberWay } from "../lib/servers";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs, type Call } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, WORKFLOW, file, replies } from "../test/replies";
import { AgentBuilder } from "./AgentBuilder";

const AT = "2026-12-20T06:00:00Z";

const SKILL: Schemas["SkillDetail"] = {
  id: "skill-gst",
  name: "Check a GST invoice",
  description: "When a bill has GST on it.",
  body: "1. Read the GST number.",
  length: 23,
  agentIds: ["agent-sales"],
  updatedAt: AT,
  version: 3,
};
const { body: _guide, ...LISTED } = SKILL;

const tool = (name: string, title: string, use: Schemas["ToolUse"]): Schemas["ServerToolOut"] => ({
  name,
  title,
  description: "",
  use,
  reads: use === "look",
  changed: false,
});

const DESK: Schemas["ServerOut"] = {
  id: "server-desk",
  name: "Ticket desk",
  host: "desk.example.com",
  access: "key",
  status: "connected",
  note: null,
  tools: [tool("find", "Find tickets", "look"), tool("close", "Close a ticket", "change")],
  leftOut: [],
  agentIds: [],
  checkedAt: AT,
  version: 1,
};

const NOTE: Schemas["NoteOut"] = {
  id: "note-1",
  title: "Shree Packaging",
  text: "Paid within 30 days.",
  status: "approved",
  agentId: AGENT.id,
  createdBy: "Asha Menon",
  suggestedById: null,
  taskId: null,
  taskRef: null,
  createdAt: AT,
  updatedAt: AT,
  used: 0,
  lastUsedAt: null,
};

const lists = (skills: Schemas["SkillOut"][] = [], servers: Schemas["ServerOut"][] = [], notes: Schemas["NoteOut"][] = []) => ({
  "GET /skills": { body: { items: skills, limit: 100 } },
  "GET /mcp-servers": { body: { items: servers, limit: 20, toolsLimit: 40 } },
  "GET /knowledge": { body: { items: notes, limit: 200 } },
});
/** The server takes the agent as it is sent. */
const saves = {
  "PATCH /agents/agent-accounts": (call: Call) => ({
    body: { agent: { ...AGENT, ...(call.body as { skills: string[] }), files: [], version: 2 }, workflow: WORKFLOW },
  }),
};

function load(role: Role = "owner", change: (agent: Schemas["AgentOut"]) => Schemas["AgentOut"] = (agent) => agent) {
  const own = signInAs(role);
  const data = replies();
  data.agents = [change(AGENT)];
  useStore.getState().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

/** Opens the builder at one part of the agent's settings. */
function open(part: string, agentId: string | null = AGENT.id) {
  renderWithQueries(<AgentBuilder agentId={agentId ?? undefined} settings={part} />);
  return within(screen.getByRole("dialog", { name: "Agent settings" }));
}

type User = ReturnType<typeof userEvent.setup>;
async function save(user: User, calls: Call[]) {
  await user.click(screen.getByRole("button", { name: "Save agent" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  return calls.filter((call) => call.method === "PATCH" && call.path === "/agents/agent-accounts").at(-1)!.body;
}
const lastToast = () => useStore.getState().toasts.at(-1)?.message;
const md = (text: string, name: string) => new File([text], name, { type: "text/markdown" });

beforeEach(() => {
  load();
  window.sessionStorage.clear();
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe("the job description", () => {
  it("is written in a window of its own, and saved with the agent", async () => {
    const user = userEvent.setup();
    const calls = mockApi(saves);
    const agent = open("job");

    await user.click(agent.getByRole("button", { name: "Edit" }));
    const editor = within(screen.getByRole("dialog", { name: "Job description and rules" }));
    const box = editor.getByRole("textbox", { name: "Job description and rules" });
    expect(box).toHaveValue(AGENT.description);
    await user.clear(box);
    await user.type(box, "# Bills{enter}Book every bill.");
    await user.click(editor.getByRole("button", { name: "Done" }));

    // It is a draft until the agent is saved, and reads there as it will be read.
    expect(agent.getByRole("heading", { name: "Bills" })).toBeInTheDocument();
    expect(calls).toHaveLength(0);
    expect(await save(user, calls)).toMatchObject({ description: "# Bills\nBook every bill.", purpose: "# Bills\nBook every bill." });
  });

  it("can come from a .md file, which is looked at before it takes the place of the one there is", async () => {
    const user = userEvent.setup();
    const agent = open("job");

    await user.upload(agent.getByLabelText("A job description as a .md file"), md("# From a file", "job.md"));
    const editor = within(await screen.findByRole("dialog", { name: "Job description and rules" }));
    expect(editor.getByRole("textbox")).toHaveValue("# From a file");
    await user.click(editor.getByRole("button", { name: "Done" }));

    expect(agent.getByRole("heading", { name: "From a file" })).toBeInTheDocument();
    expect(screen.getByText("Unsaved")).toBeInTheDocument();
  });
});

describe("skills", () => {
  it("gives the agent the ones that are ticked", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ ...lists([LISTED]), ...saves });
    const agent = open("skills");

    await user.click(await agent.findByRole("checkbox", { name: /^Check a GST invoice/ }));
    expect(agent.getByRole("tab", { name: "Skills 1" })).toBeInTheDocument();
    expect(await save(user, calls)).toMatchObject({ skills: ["skill-gst"] });
  });

  it("takes a new one from a .md file, saves it at once and ticks it for this agent", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ ...lists(), "POST /skills": { status: 201, body: SKILL } });
    const agent = open("skills");

    await agent.findByText("No skills yet");
    const text = "---\nname: Check a GST invoice\ndescription: When a bill has GST on it.\n---\n\n1. Read the GST number.\n";
    await user.upload(agent.getByLabelText("A skill as a .md file"), md(text, "gst.md"));
    const editor = within(await screen.findByRole("dialog", { name: "New skill" }));
    expect(editor.getByLabelText("Name")).toHaveValue("Check a GST invoice");
    expect(editor.getByLabelText("When to use it")).toHaveValue("When a bill has GST on it.");
    expect(editor.getByLabelText("Guide")).toHaveValue("1. Read the GST number.");
    mockApi({ ...lists([LISTED]), "POST /skills": (call) => (calls.push(call), { status: 201, body: SKILL }) });
    await user.click(editor.getByRole("button", { name: "Add skill" }));

    expect(await agent.findByRole("checkbox", { name: /^Check a GST invoice/ })).toBeChecked();
    expect(calls.at(-1)!.body).toEqual({
      name: "Check a GST invoice",
      description: "When a bill has GST on it.",
      body: "1. Read the GST number.",
    });
  });

  it("asks for a name and for when to use it before it is saved", async () => {
    const user = userEvent.setup();
    mockApi(lists());
    const agent = open("skills");

    await user.click(await agent.findByRole("button", { name: "New skill" }));
    const editor = within(screen.getByRole("dialog", { name: "New skill" }));
    await user.type(editor.getByLabelText("Guide"), "Read it.");
    await user.click(editor.getByRole("button", { name: "Add skill" }));
    expect(await editor.findByRole("alert")).toHaveTextContent("Give the skill a name, for example “Check a GST invoice”.");
    await user.type(editor.getByLabelText("Name"), "Read a bill");
    await user.click(editor.getByRole("button", { name: "Add skill" }));
    expect(await editor.findByRole("alert")).toHaveTextContent("Say when agents should use this skill");
  });

  it("changes one with the version that was read, and says it when someone else was faster", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      ...lists([LISTED]),
      "GET /skills/skill-gst": { body: SKILL },
      "PATCH /skills/skill-gst": problem(409, "stale-version", "This skill changed after you opened it."),
    });
    const agent = open("skills");

    await user.click(await agent.findByRole("button", { name: "Edit “Check a GST invoice”" }));
    const editor = within(await screen.findByRole("dialog", { name: "Edit the skill “Check a GST invoice”" }));
    expect(editor.getByText(/agent has this skill and will read the new words from the next step on\.$/)).toBeInTheDocument();
    await user.type(editor.getByLabelText("Guide"), " Then compare it.");
    await user.click(editor.getByRole("button", { name: "Save skill" }));

    expect(await editor.findByRole("alert")).toHaveTextContent("This skill changed after you opened it.");
    expect(calls.at(-1)!.body).toMatchObject({ version: 3, body: "1. Read the GST number. Then compare it." });
  });

  it("removes one after a question, and names a ticked one that is gone", async () => {
    const user = userEvent.setup();
    load("owner", (agent) => ({ ...agent, skills: ["skill-old", "skill-gst"] }));
    const calls = mockApi({ ...lists([LISTED]), "DELETE /skills/skill-gst": { status: 204 }, ...saves });
    const agent = open("skills");

    // Someone else removed the other one: it has no line to untick it on.
    await user.click(await agent.findByRole("button", { name: "Untick it" }));
    await user.click(agent.getByRole("button", { name: "Remove “Check a GST invoice”" }));
    mockApi({
      ...lists(),
      "DELETE /skills/skill-gst": { status: 204 },
      "PATCH /agents/agent-accounts": (call) => (calls.push(call), saves["PATCH /agents/agent-accounts"](call)),
    });
    await user.click(screen.getByRole("button", { name: "Remove skill" }));

    expect(await agent.findByText("No skills yet")).toBeInTheDocument();
    expect(await save(user, calls)).toMatchObject({ skills: [] });
  });

  it("offers no writing to someone who may not change agents", async () => {
    load("operator");
    mockApi(lists([LISTED]));
    const agent = open("skills");

    await agent.findByText("Check a GST invoice");
    expect(agent.queryByRole("button", { name: "New skill" })).not.toBeInTheDocument();
    expect(agent.queryByRole("button", { name: /^Edit/ })).not.toBeInTheDocument();
  });
});

describe("context", () => {
  const upload = {
    "POST /files": {
      status: 201,
      body: {
        file: file("f1", "prices.pdf", { status: "uploading", kind: null, pages: null }),
        upload: { url: "http://localhost/api/v1/storage/token-f1", headers: {} },
      },
    },
    "POST /files/f1/complete": { body: file("f1", "prices.pdf") },
  };

  it("keeps the files the agent has, adds new ones and lets one go", async () => {
    const user = userEvent.setup();
    load("owner", (agent) => ({ ...agent, files: [file("f-old", "old.pdf"), file("f-policy", "policy.pdf")] }));
    const calls = mockApi({ ...lists(), ...upload, ...saves });
    const agent = open("context");

    await user.click(agent.getByRole("button", { name: "Remove old.pdf" }));
    await user.upload(agent.getByLabelText("Files for this agent"), new File(["x"], "prices.pdf", { type: "application/pdf" }));
    await agent.findByRole("button", { name: "Remove prices.pdf" });
    expect(agent.getByRole("tab", { name: "Context 2" })).toBeInTheDocument();

    await waitFor(() => expect(calls.some((call) => call.path === "/files/f1/complete")).toBe(true));
    expect(await save(user, calls)).toMatchObject({ files: ["f-policy", "f1"] });
    // It is the agent's now: closing the builder does not take it back.
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);
  });

  it("does not save while a file is on its way", async () => {
    const user = userEvent.setup();
    mockApi({ ...lists(), ...upload, "POST /files/f1/complete": () => new Promise(() => undefined) });
    const agent = open("context");

    await user.upload(agent.getByLabelText("Files for this agent"), new File(["x"], "prices.pdf", { type: "application/pdf" }));
    expect(await agent.findByText("Checking…")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save agent" }));

    expect(agent.getByRole("alert")).toHaveTextContent("A file is still on its way. Save the agent when it has arrived.");
  });

  it("shows the notes for this agent alone, and writes a new one for it", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      ...lists([], [], [NOTE, { ...NOTE, id: "note-2", title: "For all", agentId: null }]),
      "POST /knowledge": { status: 201, body: NOTE },
    });
    const agent = open("context");

    expect(await agent.findByText("Shree Packaging")).toBeInTheDocument();
    expect(agent.queryByText("For all")).not.toBeInTheDocument();
    expect(agent.getByText(/It is also given the 1.note every agent has/)).toBeInTheDocument();
    await user.click(agent.getByRole("button", { name: "Add a note" }));
    const dialog = within(screen.getByRole("dialog", { name: "Add a note" }));
    expect(dialog.getByLabelText("Given to")).toHaveValue(AGENT.id);
    await user.type(dialog.getByLabelText("Title"), "Freight");
    await user.type(dialog.getByLabelText("Note"), "Freight is booked under indirect expenses.");
    await user.click(dialog.getByRole("button", { name: "Add note" }));

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add a note" })).not.toBeInTheDocument());
    expect(calls.find((call) => call.method === "POST")!.body).toMatchObject({ title: "Freight", agentId: AGENT.id });
  });

  it("asks to create a new agent before a note can be for it", async () => {
    mockApi(lists());
    const agent = open("context", null);
    expect(await agent.findByText(/^Create the agent first\./)).toBeInTheDocument();
    expect(agent.queryByRole("button", { name: "Add a note" })).not.toBeInTheDocument();
  });
});

describe("MCP servers", () => {
  it("adds one by its address, asks for the key it wants, and ticks it for this agent", async () => {
    const user = userEvent.setup();
    const refused = problem(422, "invalid", "desk.example.com asks for a key. Make one in your account there and paste it here.");
    const add = vi
      .fn()
      .mockReturnValueOnce({ ...refused, body: { ...refused.body, field: "key" } })
      .mockReturnValue({ status: 201, body: DESK });
    mockApi({ ...lists(), "POST /mcp-servers": add });
    const agent = open("tools");

    await user.click(await agent.findByRole("button", { name: "Add MCP server" }));
    const dialog = within(screen.getByRole("dialog", { name: "Add an MCP server" }));
    await user.type(dialog.getByLabelText("Web address"), "https://desk.example.com/mcp");
    await user.click(dialog.getByRole("button", { name: "Add server" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("desk.example.com asks for a key.");
    await user.type(dialog.getByLabelText("Key or token"), "secret-1");
    await user.click(dialog.getByRole("button", { name: "Add server" }));

    expect(await agent.findByRole("checkbox", { name: /^Ticket desk/ })).toBeChecked();
    expect((add.mock.calls[1]![0] as Call).body).toEqual({ address: "https://desk.example.com/mcp", key: "secret-1" });
    // Its tools are open, so the person sees what the agent gets.
    expect(agent.getByLabelText("What agents may do with Close a ticket")).toHaveDisplayValue("Changes something");
  });

  it("says what agents may do with a tool, for every agent that has the server", async () => {
    const user = userEvent.setup();
    const off = { ...DESK, version: 2, tools: [DESK.tools[0]!, tool("close", "Close a ticket", "off")] };
    const calls = mockApi({ ...lists([], [DESK]), "PATCH /mcp-servers/server-desk": { body: off } });
    const agent = open("tools");

    await user.click(await agent.findByRole("button", { name: "Tools of Ticket desk: 2 of 2 used" }));
    expect(agent.getByText(/What you choose here counts for every agent that has Ticket desk\./)).toBeInTheDocument();
    await user.selectOptions(agent.getByLabelText("What agents may do with Close a ticket"), "Not used");

    expect(await agent.findByRole("button", { name: "Tools of Ticket desk: 1 of 2 used" })).toBeInTheDocument();
    expect(calls.at(-1)!.body).toEqual({ version: 1, uses: { close: "off" } });
    // The tick is the agent's own, and was not touched.
    expect(screen.queryByText("Unsaved")).not.toBeInTheDocument();
  });

  it("takes the server's word that a tool only reads when a person agrees, and says when it changed one", async () => {
    const user = userEvent.setup();
    const [find, close] = [DESK.tools[0]!, DESK.tools[1]!];
    const server = {
      ...DESK,
      tools: [
        { ...find, use: "change" as const },
        { ...close, use: "off" as const, changed: true },
      ],
    };
    const calls = mockApi({
      ...lists([], [server]),
      "PATCH /mcp-servers/server-desk": { body: { ...server, tools: [find, close], version: 2 } },
    });
    const agent = open("tools");

    expect(await agent.findByText(/^Ticket desk changed 1.tool\. It is switched off until/)).toBeInTheDocument();
    await user.click(agent.getByRole("button", { name: "Tools of Ticket desk: 1 of 2 used" }));
    expect(agent.getByText(/^Ticket desk changed what this tool says or takes\./)).toBeInTheDocument();
    expect(agent.getByLabelText("What agents may do with Close a ticket")).toHaveDisplayValue("Choose again…");
    expect(agent.getByText(/^Ticket desk says that “Find tickets” only looks things up\. Opsdesk cannot check that\./)).toBeInTheDocument();
    await user.click(agent.getByRole("button", { name: "It only looks things up" }));

    await waitFor(() => expect(agent.queryByRole("button", { name: "It only looks things up" })).not.toBeInTheDocument());
    expect(calls.at(-1)!.body).toEqual({ version: 1, uses: { find: "look" } });
  });

  it("saves the agent before the person leaves for a sign-in page, whose address they read first", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, hash: window.location.hash, assign });
    const waiting: Schemas["ServerOut"] = { ...DESK, access: "sign-in", status: "sign-in", tools: [] };
    const page = { url: "https://login.example.com/authorize?state=x", host: "login.example.com" };
    const calls = mockApi({ ...lists([], [waiting]), ...saves, "POST /mcp-servers/server-desk/sign-in": { body: page } });
    const agent = open("tools");

    await user.click(await agent.findByRole("checkbox", { name: /^Ticket desk/ }));
    await user.click(agent.getByRole("button", { name: "Sign in to Ticket desk" }));
    const question = within(await screen.findByRole("dialog", { name: "Sign in to Ticket desk?" }));
    expect(question.getByText(/This opens login\.example\.com.*Your changes to this agent are saved first\./)).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
    await user.click(question.getByRole("button", { name: "Go to login.example.com" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith(page.url));
    expect(calls.at(-1)!.body).toMatchObject({ servers: ["server-desk"] });
    expect(window.sessionStorage.getItem("opsdesk-mcp-back")).toBe(`/agents/${AGENT.id}?settings=tools`);
  });

  it("shows one that stopped working with the reason, and takes a new key", async () => {
    const user = userEvent.setup();
    const lost: Schemas["ServerOut"] = { ...DESK, status: "attention", note: "Ticket desk does not accept Opsdesk's sign-in any more." };
    const calls = mockApi({ ...lists([], [lost]), "PATCH /mcp-servers/server-desk": { body: DESK } });
    const agent = open("tools");

    expect(await agent.findByText("Ticket desk does not accept Opsdesk's sign-in any more.")).toBeInTheDocument();
    await user.click(agent.getByRole("button", { name: "Give it a new key" }));
    const dialog = within(screen.getByRole("dialog", { name: "A key for Ticket desk" }));
    await user.type(dialog.getByLabelText("Key or token"), "secret-2");
    await user.click(dialog.getByRole("button", { name: "Save key" }));

    await waitFor(() => expect(agent.queryByText(/does not accept/)).not.toBeInTheDocument());
    expect(calls.at(-1)!.body).toEqual({ version: 1, key: "secret-2" });
  });

  it("lets people without the permission tick a server but not add or change one", async () => {
    const user = userEvent.setup();
    load("manager");
    mockApi(lists([], [DESK]));
    const agent = open("tools");

    await user.click(await agent.findByRole("button", { name: /^Tools of Ticket desk/ }));
    expect(agent.queryByRole("button", { name: "Add MCP server" })).not.toBeInTheDocument();
    expect(agent.queryByLabelText(/^What agents may do with/)).not.toBeInTheDocument();
    expect(agent.getByText("Changes something")).toBeInTheDocument();
  });

  it("reads the list again when a server changes elsewhere", async () => {
    mockApi(lists([], [DESK]));
    const agent = open("tools");
    await agent.findByText("Ticket desk");

    mockApi(lists([], [{ ...DESK, name: "Help desk" }]));
    act(() => useStore.getState().serverChanged());

    expect(await agent.findByText("Help desk")).toBeInTheDocument();
  });
});

describe("back from an MCP server's sign-in page", () => {
  const replace = vi.fn();
  beforeEach(() => {
    replace.mockReset();
    vi.stubGlobal("location", { ...window.location, hash: "#/mcp-sign-in?answer=x", replace });
  });

  it("ends the sign-in once and goes back to the agent", async () => {
    const calls = mockApi({ "POST /mcp-servers/sign-in": { body: DESK } });
    rememberWay("/agents/agent-accounts?settings=tools");

    render(<ServerSignIn answer="login.example.com/callback?code=1" />);

    await waitFor(() => expect(replace).toHaveBeenCalledWith("#/agents/agent-accounts?settings=tools"));
    expect(calls.map((call) => call.body)).toEqual([{ answer: "login.example.com/callback?code=1" }]);
    expect(lastToast()).toMatch(/^Signed in to Ticket desk\. It offers 2.tools\.$/);
  });

  it("says why it did not work, and goes to Settings when it does not know the way", async () => {
    mockApi({ "POST /mcp-servers/sign-in": problem(409, "conflict", "This sign-in took too long. Sign in again.") });

    render(<ServerSignIn answer="old" />);

    await waitFor(() => expect(replace).toHaveBeenCalledWith("#/settings?section=integrations"));
    expect(lastToast()).toBe("This sign-in took too long. Sign in again.");
  });
});
