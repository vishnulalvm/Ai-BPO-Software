import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { GMAIL, replies } from "../test/replies";
import { Settings } from "./Settings";

const state = () => useStore.getState();
const CONNECTED: Schemas["IntegrationOut"] = {
  ...GMAIL,
  status: "connected",
  account: "accounts@northstar.example",
  lastSyncAt: new Date().toISOString(),
};

function load(role: Role = "owner", gmail: Schemas["IntegrationOut"] = GMAIL) {
  const own = signInAs(role);
  const data = replies();
  data.integrations = data.integrations.map((one) => (one.id === gmail.id ? gmail : one));
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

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

    const tally = within(row("Tally"));
    expect(tally.getByText("Tally cannot be connected from Opsdesk yet.")).toBeInTheDocument();
    expect(tally.queryByRole("button")).not.toBeInTheDocument();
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
    expect(calls).toHaveLength(1);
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

    expect(screen.getByRole(role)).toHaveTextContent(text);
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
    expect(calls).toHaveLength(0);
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

  it("lets someone who may not manage integrations only look", () => {
    load("manager", CONNECTED);
    mockApi({});
    renderWithQueries(<Settings section="integrations" />);

    expect(screen.getByText("You can see what is connected. Only admins and owners can connect or disconnect.")).toBeInTheDocument();
    expect(within(row("Gmail")).queryByRole("button")).not.toBeInTheDocument();
  });
});
