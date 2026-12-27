import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { Settings } from "../pages/Settings";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { ASHA, membership, mockApi, signInAs } from "../test/api";
import { loadDemo } from "../test/workspace";
import { ApprovalActions } from "./ApprovalActions";
import { Header } from "./Header";

const pendingApproval = () => {
  const approval = useStore.getState().approvals.find((a) => a.status === "pending");
  if (!approval) throw new Error("Seed data needs at least one pending approval");
  return approval;
};

beforeEach(loadDemo);

describe("approval buttons", () => {
  it("are there for a manager", () => {
    signInAs("manager");
    render(<ApprovalActions approval={pendingApproval()} />);
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
  });

  it.each(["viewer", "operator"] as const)("are replaced by who can approve for a %s", (role) => {
    signInAs(role);

    render(<ApprovalActions approval={pendingApproval()} />);

    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(screen.getByText("A manager, admin or owner can approve this.")).toBeInTheDocument();
  });
});

describe("header", () => {
  it("has no account menu before the account has loaded", () => {
    render(<Header page="board" />);

    expect(screen.queryByRole("button", { name: /Account menu/ })).not.toBeInTheDocument();
  });

  it("offers no sign-out where there is no sign-in provider", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    render(<Header page="board" />);

    await user.click(screen.getByRole("button", { name: /Account menu/ }));

    expect(screen.getByRole("menuitem", { name: "Create company" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Sign out" })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Manage account" })).not.toBeInTheDocument();
  });

  it("does not count another company's approvals while its own data loads", () => {
    const acme = membership("owner", "Acme Traders", "company-acme");
    useSession.setState({ status: "ready", user: ASHA, memberships: [acme], companyId: acme.company.id });

    render(<Header page="board" />);

    expect(screen.queryByText(/waiting for you/)).not.toBeInTheDocument();
  });

  it("only tells people who can approve that approvals are waiting for them", () => {
    signInAs("operator");
    const { unmount } = render(<Header page="board" />);
    expect(screen.queryByText(/waiting for you/)).not.toBeInTheDocument();
    unmount();

    signInAs("manager");
    render(<Header page="board" />);
    expect(screen.getByText(/waiting for you/)).toBeInTheDocument();
  });

  it("counts the tasks that stopped for want of something, for people who can do something about them", () => {
    const stop = () =>
      useStore.setState((s) => ({
        tasks: s.tasks.map((task, i) => (i ? task : { ...task, status: "failed" as const, stopped: "missing" as const })),
      }));
    signInAs("operator");
    stop();
    const { unmount } = render(<Header page="board" />);
    expect(screen.getByText("1 waiting for you")).toBeInTheDocument();
    unmount();

    signInAs("viewer");
    stop();
    render(<Header page="board" />);
    expect(screen.queryByText(/waiting for you/)).not.toBeInTheDocument();
  });

  it("switches company from the account menu", async () => {
    const user = userEvent.setup();
    const northstar = membership("viewer");
    const acme = membership("owner", "Acme Traders", "company-acme");
    useSession.setState({ status: "ready", user: ASHA, memberships: [northstar, acme], companyId: northstar.company.id });
    render(<Header page="board" />);

    await user.click(screen.getByRole("button", { name: "Account menu for Asha Menon" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getByText("asha@northstar.example")).toBeInTheDocument();
    await user.click(within(menu).getByRole("menuitem", { name: /Acme Traders/ }));

    expect(useSession.getState().companyId).toBe("company-acme");
    expect(screen.getByRole("link", { name: "Acme Traders, go to chat" })).toBeInTheDocument();
  });

  it("signs out and opens the account page through the sign-in provider", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    const done: string[] = [];
    useSession.setState({ account: { signOut: () => done.push("signOut"), manageAccount: () => done.push("manageAccount") } });
    render(<Header page="board" />);

    await user.click(screen.getByRole("button", { name: /Account menu/ }));
    await user.click(screen.getByRole("menuitem", { name: "Manage account" }));
    await user.click(screen.getByRole("button", { name: /Account menu/ }));
    await user.click(screen.getByRole("menuitem", { name: "Sign out" }));

    expect(done).toEqual(["manageAccount", "signOut"]);
  });

  it("creates another company from the account menu", async () => {
    const user = userEvent.setup();
    signInAs("viewer");
    mockApi({ "POST /companies": { status: 201, body: membership("owner", "Acme Traders", "company-acme") } });
    render(<Header page="board" />);

    await user.click(screen.getByRole("button", { name: /Account menu/ }));
    await user.click(screen.getByRole("menuitem", { name: "Create company" }));
    const dialog = screen.getByRole("dialog", { name: "Create a company" });
    await user.type(within(dialog).getByLabelText("Company name"), "Acme Traders");
    await user.click(within(dialog).getByRole("button", { name: "Create company" }));

    expect(await screen.findByRole("link", { name: "Acme Traders, go to chat" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("settings", () => {
  it("shows the team to a signed-in member", async () => {
    signInAs("operator");
    mockApi({ "GET /members": { body: [] } });

    render(<Settings section="team" />);

    expect(screen.getByRole("heading", { name: "Team" })).toBeInTheDocument();
    expect(await screen.findByRole("list", { name: "Members" })).toBeInTheDocument();
  });

  it("is read-only below admin", () => {
    signInAs("manager");

    render(<Settings section="company" />);

    expect(screen.getByText("You can look at these settings. Only admins and owners can change them.")).toBeInTheDocument();
    expect(screen.getByLabelText("Company name")).toBeDisabled();
  });

  it("is editable for an admin", () => {
    signInAs("admin");

    render(<Settings section="company" />);

    expect(screen.queryByText(/Only admins and owners can change them/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Company name")).toBeEnabled();
  });
});
