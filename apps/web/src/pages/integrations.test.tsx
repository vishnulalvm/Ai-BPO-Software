import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toOffice, toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi as api, problem, signInAs, type Call } from "../test/api";
import { renderWithQueries } from "../test/render";
import { GMAIL, OFFICE, replies, TALLY } from "../test/replies";
import { Settings } from "./Settings";

const state = () => useStore.getState();
/** The page reads the company's MCP servers when it opens: none, unless the test says otherwise. */
const mockApi = (routes: Parameters<typeof api>[0]) =>
  api({ "GET /mcp-servers": { body: { items: [], limit: 20, toolsLimit: 40 } }, ...routes });
/** What was asked of the server beside reading. */
const saves = (calls: Call[]) => calls.filter((call) => call.method !== "GET");
const CONNECTED: Schemas["IntegrationOut"] = {
  ...GMAIL,
  status: "connected",
  account: "accounts@northstar.example",
  lastSyncAt: new Date().toISOString(),
};

function load(role: Role = "owner", gmail: Schemas["IntegrationOut"] = GMAIL, computer?: Schemas["DeviceOut"]) {
  const own = signInAs(role);
  const data = replies();
  data.integrations = data.integrations.map((one) => (one.id === gmail.id ? gmail : one));
  if (computer) {
    data.devices = [computer];
    const books = { ...TALLY, status: "connected" as const, account: "Northstar Distribution on OFFICE-PC" };
    data.integrations = data.integrations.map((one) => (one.id === TALLY.id ? books : one));
  }
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

const office = () => within(screen.getByRole("region", { name: "Office computer" }));

const row = (name: string) => screen.getByRole("heading", { name }).closest("li")!;

beforeEach(() => {
  window.location.hash = "#/settings?section=integrations";
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
});

describe("integrations", () => {
  it("lists what each is, whether it is connected, and why one cannot be connected here", () => {
    load();
    mockApi({});
    renderWithQueries(<Settings section="integrations" />);

    const gmail = within(row("Gmail"));
    expect(gmail.getByText("Not connected")).toBeInTheDocument();
    expect(gmail.getByText("When connected, Opsdesk may")).toBeInTheDocument();
    expect(gmail.getByText("Save drafts in this mailbox")).toBeInTheDocument();
    expect(gmail.getByRole("button", { name: "Connect Gmail" })).toBeInTheDocument();
    expect(gmail.queryByRole("button", { name: "Disconnect Gmail" })).not.toBeInTheDocument();

    // Tally has no sign-in: it comes with the office computer, and its row says where to go.
    const tally = within(row("Tally"));
    expect(tally.getByText("Connects through the office computer. Pair one above.")).toBeInTheDocument();
    expect(tally.queryByRole("button")).not.toBeInTheDocument();
    expect(office().getByText(/reached through a computer at your office that runs Opsdesk Connector/)).toBeInTheDocument();
    expect(office().getByRole("button", { name: "Pair a computer" })).toBeInTheDocument();
  });

  it("gives a code to pair the office computer with, and says when it has paired", async () => {
    const user = userEvent.setup();
    load();
    const expiresAt = new Date(Date.now() + 600_000).toISOString();
    const calls = mockApi({ "POST /devices/pairing-code": { body: { code: "K7QM-2XFD", expiresAt } } });
    renderWithQueries(<Settings section="integrations" />);

    await user.click(office().getByRole("button", { name: "Pair a computer" }));

    const dialog = within(await screen.findByRole("dialog", { name: "Pair the office computer" }));
    expect(await dialog.findByText("K7QM-2XFD")).toBeInTheDocument();
    expect(dialog.getByText(`opsdesk-connector pair K7QM-2XFD --server ${window.location.origin}`)).toBeInTheDocument();
    expect(dialog.getByText(/Works once, for 10 minutes\./)).toBeInTheDocument();
    expect(dialog.getByRole("button", { name: "Copy the command" })).toBeInTheDocument();
    expect(saves(calls).map((call) => `${call.method} ${call.path}`)).toEqual(["POST /devices/pairing-code"]);

    // The computer pairs. This browser hears of it through the live updates.
    act(() => state().receiveOffice(toOffice([OFFICE])));

    expect(await dialog.findByText("OFFICE-PC is paired.")).toBeInTheDocument();
    expect(dialog.queryByText("K7QM-2XFD")).not.toBeInTheDocument();
    expect(dialog.getByText(/opsdesk-connector tally/)).toBeInTheDocument();
    await user.click(dialog.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(office().getByText("OFFICE-PC")).toBeInTheDocument();
  });

  it("says why no code came, and offers a new one when a code has run out", async () => {
    const user = userEvent.setup();
    load();
    const routes = {
      "POST /devices/pairing-code": problem(403, "forbidden", "Your role does not allow this."),
    };
    mockApi(routes);
    renderWithQueries(<Settings section="integrations" />);

    await user.click(office().getByRole("button", { name: "Pair a computer" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Your role does not allow this.");

    // A code that is already over: the dialog says so instead of showing it.
    mockApi({ "POST /devices/pairing-code": { body: { code: "K7QM-2XFD", expiresAt: new Date(Date.now() - 1000).toISOString() } } });
    await user.click(dialog.getByRole("button", { name: "Try again" }));
    expect(await dialog.findByText("This code has run out. A code works for 10 minutes.")).toBeInTheDocument();
    expect(dialog.queryByText("K7QM-2XFD")).not.toBeInTheDocument();

    mockApi({ "POST /devices/pairing-code": { body: { code: "R4TY-8WVN", expiresAt: new Date(Date.now() + 600_000).toISOString() } } });
    await user.click(dialog.getByRole("button", { name: "Get a new code" }));
    expect(await dialog.findByText("R4TY-8WVN")).toBeInTheDocument();
  });

  it("shows how the office computer is, and removes it after asking", async () => {
    const user = userEvent.setup();
    load("owner", GMAIL, OFFICE);
    const calls = mockApi({ "DELETE /devices/device-1": { status: 204 } });
    renderWithQueries(<Settings section="integrations" />);

    expect(office().getByText("Online")).toBeInTheDocument();
    expect(office().getByText("OFFICE-PC")).toBeInTheDocument();
    expect(office().getByText(/Connector 0\.1\.0 · Windows 11/)).toBeInTheDocument();
    expect(office().getByText("Northstar Distribution")).toBeInTheDocument();
    expect(office().getByText("Invoices, Statements")).toBeInTheDocument();
    const tally = within(row("Tally"));
    expect(tally.getByText("Connected")).toBeInTheDocument();
    expect(tally.getByText("Northstar Distribution on OFFICE-PC")).toBeInTheDocument();
    expect(tally.queryByRole("button")).not.toBeInTheDocument();

    // Pairing another one says that it takes this one's place.
    await user.click(office().getByRole("button", { name: "Pair another computer" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent("The one you pair now takes the place of OFFICE-PC.");
    await user.click(screen.getByRole("button", { name: "Close" }));

    await user.click(office().getByRole("button", { name: "Remove computer" }));
    const dialog = screen.getByRole("dialog", { name: "Remove OFFICE-PC?" });
    expect(dialog).toHaveTextContent("Nothing is deleted on the computer.");
    expect(calls.filter((call) => call.method === "DELETE")).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Remove computer" }));

    await waitFor(() => expect(state().office).toBeNull());
    expect(state().toasts.at(-1)?.message).toBe("OFFICE-PC removed");
    expect(within(row("Tally")).getByText("Not connected")).toBeInTheDocument();
    expect(office().getByRole("button", { name: "Pair a computer" })).toBeInTheDocument();
  });

  it("says what to do when the computer is quiet, or has Tally or folders not set up", () => {
    const quiet = {
      ...OFFICE,
      online: false,
      tally: null,
      folders: [{ name: "Invoices", problem: "The folder “Invoices” is not there." }],
    };
    load("manager", GMAIL, quiet);
    act(() =>
      state().receiveIntegrations(
        state().integrations.map((one) => (one.kind === "tally" ? { ...one, status: "not_connected", account: undefined } : one)),
      ),
    );
    mockApi({});
    renderWithQueries(<Settings section="integrations" />);

    expect(office().getByText("Offline")).toBeInTheDocument();
    expect(
      office().getByText(/Check that it is switched on and online, and that Opsdesk Connector is running on it\./),
    ).toBeInTheDocument();
    expect(office().getByText("Not set up on this computer")).toBeInTheDocument();
    expect(office().getByText("Invoices (not reachable)")).toBeInTheDocument();
    expect(
      within(row("Tally")).getByText("Tally is not set up on OFFICE-PC yet. Run “opsdesk-connector tally” there."),
    ).toBeInTheDocument();
    // Someone who may not manage integrations sees it and changes nothing.
    expect(office().queryByRole("button")).not.toBeInTheDocument();
  });

  it("sends the browser to the provider's sign-in to connect", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, hash: window.location.hash, assign });
    load();
    const calls = mockApi({
      "POST /integrations/int-gmail/connect": { body: { url: "https://accounts.google.test/consent?state=sealed" } },
    });
    renderWithQueries(<Settings section="integrations" />);

    await user.click(screen.getByRole("button", { name: "Connect Gmail" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.test/consent?state=sealed"));
    expect(saves(calls)).toHaveLength(1);
    // The page is on its way out: the button does not invite a second click.
    expect(screen.getByRole("button", { name: "Opening sign-in…" })).toBeDisabled();
  });

  it("says why when connecting cannot begin, and stays", async () => {
    const user = userEvent.setup();
    load();
    mockApi({
      "POST /integrations/int-gmail/connect": problem(
        409,
        "conflict",
        "Opsdesk is not registered with Google on this server yet, so Gmail cannot be connected.",
      ),
    });
    renderWithQueries(<Settings section="integrations" />);

    await user.click(screen.getByRole("button", { name: "Connect Gmail" }));

    await waitFor(() => expect(state().toasts.at(-1)?.message).toMatch(/not registered with Google/));
    expect(screen.getByRole("button", { name: "Connect Gmail" })).toBeEnabled();
  });

  it.each([
    ["connected", "status", "Gmail is connected. Agents that use it can work with it from their next step."],
    ["denied", "alert", "Gmail was not connected: the sign-in was cancelled. Connect it when you are ready."],
    ["partial", "alert", "Gmail was not connected: some of the permissions were left out. Connect again and allow everything in the list."],
    ["expired", "alert", "That sign-in took longer than 10 minutes, or was not started here. Connect again."],
    ["forbidden", "alert", "Your role no longer allows connecting integrations. Ask an admin or an owner."],
    ["failed", "alert", "Gmail could not be connected. Try again in a minute."],
  ])("says how a sign-in ended when the person comes back: %s", async (result, role, text) => {
    const user = userEvent.setup();
    window.location.hash = `#/settings?section=integrations&connect=${result}&integration=int-gmail`;
    load("owner", result === "connected" ? CONNECTED : GMAIL);
    mockApi({});
    renderWithQueries(<Settings section="integrations" />);

    expect(screen.getByText(text).closest(`[role="${role}"]`)).toBeInTheDocument();
    // The words leave the address, so loading the page again does not say it twice.
    await waitFor(() => expect(window.location.hash).toBe("#/settings?section=integrations"));

    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(text)).not.toBeInTheDocument();
  });

  it("shows nothing for a word in the address that it does not know", () => {
    window.location.hash = "#/settings?section=integrations&connect=<b>You won</b>&integration=int-gmail";
    load();
    mockApi({});
    renderWithQueries(<Settings section="integrations" />);

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText(/You won/)).not.toBeInTheDocument();
  });

  it("asks before it disconnects, and says what stops working", async () => {
    const user = userEvent.setup();
    load("owner", CONNECTED);
    const calls = mockApi({ "POST /integrations/int-gmail/disconnect": { body: GMAIL } });
    renderWithQueries(<Settings section="integrations" />);
    const gmail = within(row("Gmail"));

    expect(gmail.getByText("accounts@northstar.example")).toBeInTheDocument();
    expect(gmail.queryByRole("button", { name: "Connect Gmail" })).not.toBeInTheDocument();
    await user.click(gmail.getByRole("button", { name: "Disconnect Gmail" }));

    const dialog = screen.getByRole("dialog", { name: "Disconnect Gmail?" });
    expect(dialog).toHaveTextContent("Opsdesk forgets its access to accounts@northstar.example.");
    expect(saves(calls)).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Disconnect" }));

    await waitFor(() => expect(state().integrations.find((one) => one.id === "int-gmail")!.status).toBe("not_connected"));
    expect(state().toasts.at(-1)?.message).toBe("Gmail disconnected");
    expect(within(row("Gmail")).getByRole("button", { name: "Connect Gmail" })).toBeInTheDocument();
  });

  it("offers to connect again when a connection needs attention", () => {
    const note = "Gmail needs to be connected again: Google ended its sign-in.";
    load("owner", { ...CONNECTED, status: "attention", note });
    mockApi({});
    renderWithQueries(<Settings section="integrations" />);
    const gmail = within(row("Gmail"));

    expect(gmail.getByText("Needs attention")).toBeInTheDocument();
    expect(gmail.getByText(note)).toBeInTheDocument();
    expect(gmail.getByRole("button", { name: "Connect Gmail again" })).toBeInTheDocument();
    expect(gmail.getByRole("button", { name: "Disconnect Gmail" })).toBeInTheDocument();
  });

  it("lists the company's MCP servers, to change here and to give to an agent in its settings", async () => {
    const user = userEvent.setup();
    load();
    const server: Schemas["ServerOut"] = {
      id: "server-desk",
      name: "Ticket desk",
      host: "desk.example.com",
      access: "none",
      status: "connected",
      note: null,
      tools: [{ name: "find", title: "Find tickets", description: "", use: "look", reads: true, changed: false }],
      leftOut: [],
      agentIds: ["agent-accounts"],
      checkedAt: new Date().toISOString(),
      version: 1,
    };
    const calls = mockApi({
      "GET /mcp-servers": { body: { items: [server], limit: 20, toolsLimit: 40 } },
      "DELETE /mcp-servers/server-desk": { status: 204 },
    });
    renderWithQueries(<Settings section="integrations" />);

    const servers = within(await screen.findByRole("region", { name: "MCP servers" }));
    expect(await servers.findByText("Ticket desk")).toBeInTheDocument();
    // An agent is given one in its own settings, not here.
    expect(servers.queryByRole("checkbox")).not.toBeInTheDocument();
    await user.click(servers.getByRole("button", { name: "Options for Ticket desk" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove" }));
    expect(screen.getByRole("dialog", { name: "Remove Ticket desk?" })).toHaveTextContent(
      /1.agent has it and will work without its tools from the next step on\./,
    );
    expect(saves(calls)).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Remove server" }));

    await waitFor(() => expect(servers.queryByText("Ticket desk")).not.toBeInTheDocument());
    expect(saves(calls)).toHaveLength(1);
  });

  it("lets someone who may not manage integrations only look", () => {
    load("manager", CONNECTED);
    mockApi({});
    renderWithQueries(<Settings section="integrations" />);

    expect(screen.getByText("You can see what is connected. Only admins and owners can connect or disconnect.")).toBeInTheDocument();
    expect(within(row("Gmail")).queryByRole("button")).not.toBeInTheDocument();
  });
});
