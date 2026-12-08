import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { TeamPanel } from "./TeamPanel";

const member = (userId: string, name: string, role: string) => ({
  userId,
  name,
  email: `${name.split(" ")[0]?.toLowerCase()}@northstar.example`,
  role,
  title: "",
  joinedAt: "2026-03-04T06:00:00Z",
});

const MEMBERS = [
  member("user-priya", "Priya Raman", "owner"),
  member(ASHA.id, ASHA.name, "admin"),
  member("user-vikram", "Vikram Nair", "operator"),
];

const INVITE = {
  id: "inv-1",
  email: "meera@northstar.example",
  role: "manager",
  createdAt: "2026-12-01T06:00:00Z",
  expiresAt: "2026-12-15T06:00:00Z",
  expired: false,
};

const lastToast = () => useStore.getState().toasts.at(-1)?.message;
const row = (name: string) => {
  const item = screen.getByText(name).closest("li");
  if (!item) throw new Error(`No row for ${name}`);
  return within(item);
};

describe("TeamPanel", () => {
  it("lists members and open invites for an admin", async () => {
    signInAs("admin");
    mockApi({ "GET /members": { body: MEMBERS }, "GET /invitations": { body: [INVITE] } });

    render(<TeamPanel />);

    const members = await screen.findByRole("list", { name: "Members" });
    expect(within(members).getAllByRole("listitem")).toHaveLength(3);
    expect(row("Asha Menon").getByText("(you)")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Open invites" })).getByText("meera@northstar.example")).toBeInTheDocument();
  });

  it("lets an admin change people at or below their level, and nobody above", async () => {
    signInAs("admin");
    mockApi({ "GET /members": { body: MEMBERS }, "GET /invitations": { body: [] } });

    render(<TeamPanel />);
    await screen.findByRole("list", { name: "Members" });

    // The owner outranks an admin: plain text, no remove button.
    expect(screen.queryByRole("combobox", { name: "Role of Priya Raman" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove Priya Raman" })).not.toBeInTheDocument();
    // Nobody changes their own role, but anyone can leave.
    expect(screen.queryByRole("combobox", { name: "Role of Asha Menon" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Leave Northstar Distribution" })).toBeInTheDocument();
    // An admin cannot hand out the owner role.
    const options = within(screen.getByRole("combobox", { name: "Role of Vikram Nair" })).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["Admin", "Manager", "Operator", "Viewer"]);
  });

  it("changes a role and reloads the list", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({
      "GET /members": { body: MEMBERS },
      "GET /invitations": { body: [] },
      "PATCH /members/user-vikram": { body: { ...MEMBERS[2], role: "manager" } },
    });
    render(<TeamPanel />);

    await user.selectOptions(await screen.findByRole("combobox", { name: "Role of Vikram Nair" }), "manager");

    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ role: "manager" });
    expect(lastToast()).toBe("Vikram Nair's role is now Manager");
    expect(calls.filter((c) => c.path === "/members" && c.method === "GET")).toHaveLength(2);
  });

  it("shows the server's reason when a change is refused", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    mockApi({
      "GET /members": { body: MEMBERS },
      "GET /invitations": { body: [] },
      "PATCH /members/user-vikram": problem(403, "forbidden", "You cannot give a role above your own."),
    });
    render(<TeamPanel />);

    await user.selectOptions(await screen.findByRole("combobox", { name: "Role of Vikram Nair" }), "admin");

    expect(lastToast()).toBe("You cannot give a role above your own.");
  });

  it("removes a member after confirmation", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({
      "GET /members": { body: MEMBERS },
      "GET /invitations": { body: [] },
      "DELETE /members/user-vikram": { status: 204 },
    });
    render(<TeamPanel />);

    await user.click(await screen.findByRole("button", { name: "Remove Vikram Nair" }));
    const dialog = screen.getByRole("dialog", { name: "Remove Vikram Nair from Northstar Distribution?" });
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Remove member" }));

    expect(calls.some((c) => c.method === "DELETE" && c.path === "/members/user-vikram")).toBe(true);
    expect(lastToast()).toBe("Vikram Nair removed from Northstar Distribution");
  });

  it("reloads the account after leaving, so the company disappears", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    mockApi({
      "GET /members": { body: MEMBERS },
      "GET /invitations": { body: [] },
      [`DELETE /members/${ASHA.id}`]: { status: 204 },
      "GET /me": { body: { user: ASHA, memberships: [] } },
    });
    render(<TeamPanel />);

    await user.click(await screen.findByRole("button", { name: "Leave Northstar Distribution" }));
    await user.click(screen.getByRole("button", { name: "Leave company" }));

    await expect.poll(() => useSession.getState().companyId).toBeNull();
  });

  it("sends an invite and says where it went", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({
      "GET /members": { body: MEMBERS },
      "GET /invitations": { body: [] },
      "POST /invitations": { status: 201, body: { ...INVITE, emailSent: true } },
    });
    render(<TeamPanel />);

    await user.type(await screen.findByLabelText("Email address"), " Meera@Northstar.example ");
    await user.selectOptions(screen.getByLabelText("Role"), "manager");
    await user.click(screen.getByRole("button", { name: "Send invite" }));

    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ email: "meera@northstar.example", role: "manager" });
    await expect.poll(lastToast).toBe("Invite sent to meera@northstar.example");
    expect(screen.getByLabelText("Email address")).toHaveValue("");
  });

  it("says so when the invite was saved but no email went out", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    mockApi({
      "GET /members": { body: MEMBERS },
      "GET /invitations": { body: [] },
      "POST /invitations": { status: 201, body: { ...INVITE, emailSent: false } },
    });
    render(<TeamPanel />);

    await user.type(await screen.findByLabelText("Email address"), "meera@northstar.example");
    await user.click(screen.getByRole("button", { name: "Send invite" }));

    await expect.poll(lastToast).toBe("Invite saved. No email went out: ask meera@northstar.example to sign up here with that address.");
  });

  it("checks the address before calling the server and keeps what was typed", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({ "GET /members": { body: MEMBERS }, "GET /invitations": { body: [] } });
    render(<TeamPanel />);

    await user.type(await screen.findByLabelText("Email address"), "meera");
    await user.click(screen.getByRole("button", { name: "Send invite" }));

    expect(screen.getByRole("alert")).toHaveTextContent("Enter an email address like name@company.com.");
    expect(screen.getByLabelText("Email address")).toHaveValue("meera");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("cancels an open invite", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({
      "GET /members": { body: MEMBERS },
      "GET /invitations": { body: [INVITE] },
      "DELETE /invitations/inv-1": { status: 204 },
    });
    render(<TeamPanel />);

    await user.click(await screen.findByRole("button", { name: "Cancel invite" }));

    expect(calls.some((c) => c.method === "DELETE" && c.path === "/invitations/inv-1")).toBe(true);
    await expect.poll(lastToast).toBe("Invite to meera@northstar.example cancelled");
  });

  it("shows an operator the members only: no invites, no role controls", async () => {
    signInAs("operator", { id: "user-vikram", email: "vikram@northstar.example", name: "Vikram Nair" });
    const calls = mockApi({ "GET /members": { body: MEMBERS } });

    render(<TeamPanel />);

    expect(await screen.findByText("Only owners and admins can invite people or change roles.")).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Email address")).not.toBeInTheDocument();
    expect(calls.map((c) => c.path)).toEqual(["/members"]);
  });

  it("offers a retry when the team cannot be loaded", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    let attempts = 0;
    mockApi({
      "GET /members": () => (++attempts === 1 ? problem(500, "internal", "") : { body: MEMBERS }),
      "GET /invitations": { body: [] },
    });
    render(<TeamPanel />);

    expect(await screen.findByRole("alert")).toHaveTextContent("The server had a problem. Try again in a moment.");
    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("list", { name: "Members" })).toBeInTheDocument();
  });
});
