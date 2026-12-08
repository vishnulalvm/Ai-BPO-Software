import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { useSession } from "../store/useSession";
import { ASHA, membership, mockApi, problem } from "../test/api";
import { SessionGate } from "./screens";

const renderGate = (onSignOut = vi.fn()) =>
  render(
    <SessionGate onSignOut={onSignOut}>
      <p>The app</p>
    </SessionGate>,
  );

describe("SessionGate", () => {
  it("shows the app once the account has loaded", async () => {
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [membership("operator")] } } });

    renderGate();

    expect(screen.getByRole("status")).toHaveTextContent("Loading your account…");
    expect(await screen.findByText("The app")).toBeInTheDocument();
  });

  it("asks someone with no company to create one, then lets them in as owner", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /me": { body: { user: ASHA, memberships: [] } },
      "POST /companies": { status: 201, body: membership("owner", "Acme Traders", "company-acme") },
    });
    renderGate();

    expect(await screen.findByRole("heading", { name: "Set up your company" })).toBeInTheDocument();
    expect(screen.getByText(/signed in as asha@northstar.example/)).toBeInTheDocument();
    expect(screen.queryByText("The app")).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("Company name"), "  Acme Traders ");
    await user.click(screen.getByRole("button", { name: "Create company" }));

    expect(await screen.findByText("The app")).toBeInTheDocument();
    expect(calls.at(-1)?.body).toEqual({ name: "Acme Traders" });
    expect(useSession.getState().companyId).toBe("company-acme");
  });

  it("asks for a longer name without calling the server", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "GET /me": { body: { user: ASHA, memberships: [] } } });
    renderGate();

    await user.type(await screen.findByLabelText("Company name"), "A");
    await user.click(screen.getByRole("button", { name: "Create company" }));

    expect(screen.getByRole("alert")).toHaveTextContent("Enter the company's name, at least 2 characters.");
    expect(calls).toHaveLength(1);
  });

  it("keeps the typed name and shows the reason when creating fails", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /me": { body: { user: ASHA, memberships: [] } },
      "POST /companies": problem(503, "unavailable", "The database is not reachable. Try again in a moment."),
    });
    renderGate();

    await user.type(await screen.findByLabelText("Company name"), "Acme Traders");
    await user.click(screen.getByRole("button", { name: "Create company" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The database is not reachable. Try again in a moment.");
    expect(screen.getByLabelText("Company name")).toHaveValue("Acme Traders");
    expect(screen.getByRole("button", { name: "Create company" })).toBeEnabled();
  });

  it("explains a failed load and retries on request", async () => {
    const user = userEvent.setup();
    let attempts = 0;
    mockApi({
      "GET /me": () =>
        ++attempts === 1
          ? problem(403, "email-not-verified", "Verify your email address, then sign in again.")
          : { body: { user: ASHA, memberships: [membership("viewer")] } },
    });
    renderGate();

    expect(await screen.findByRole("heading", { name: "We couldn't load your account" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Verify your email address, then sign in again.");

    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("The app")).toBeInTheDocument();
  });

  it("offers sign-out from the failure and first-run screens", async () => {
    const user = userEvent.setup();
    const onSignOut = vi.fn();
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [] } } });
    renderGate(onSignOut);

    await user.click(await screen.findByRole("button", { name: "Sign out" }));

    expect(onSignOut).toHaveBeenCalledOnce();
  });
});

describe("SessionGate without a sign-in provider", () => {
  const renderLocal = () =>
    render(
      <SessionGate>
        <p>The app</p>
      </SessionGate>,
    );

  it("lets the API's development user in", async () => {
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [membership("owner")] } } });

    renderLocal();

    expect(await screen.findByText("The app")).toBeInTheDocument();
  });

  it("tells a developer what to set when the API wants a sign-in", async () => {
    mockApi({ "GET /me": problem(401, "unauthorized", "Sign in to continue.") });

    renderLocal();

    expect(await screen.findByRole("heading", { name: "Sign-in is not set up" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("OPSDESK_DEV_LOGIN_EMAIL");
    expect(screen.getByRole("alert")).toHaveTextContent("VITE_CLERK_PUBLISHABLE_KEY");
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });

  it("offers a retry and no sign-out when the API cannot be reached", async () => {
    mockApi({ "GET /me": problem(503, "unavailable", "The server had a problem. Try again in a moment.") });

    renderLocal();

    expect(await screen.findByRole("heading", { name: "We couldn't load your account" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });

  it("has no sign-out on the first company form", async () => {
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [] } } });

    renderLocal();

    expect(await screen.findByRole("heading", { name: "Set up your company" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });
});
