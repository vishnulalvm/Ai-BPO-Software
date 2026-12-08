import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { client, unwrap } from "../lib/api";
import { ASHA, membership, mockApi, problem, signInAs } from "../test/api";
import { useCan, useMembership, useSession } from "./useSession";

const state = () => useSession.getState();
const northstar = membership("manager");
const acme = membership("owner", "Acme Traders", "company-acme");

describe("before the account loads", () => {
  it("has no user and allows nothing", () => {
    expect(state().status).toBe("idle");
    expect(renderHook(() => useCan("tasks.create")).result.current).toBe(false);
    expect(renderHook(() => useMembership()).result.current).toBeNull();
  });
});

describe("load", () => {
  it("loads the user and opens their first company", async () => {
    const calls = mockApi({ "GET /me": { body: { user: ASHA, memberships: [northstar, acme] } }, "GET /members": { body: [] } });

    await state().load();

    expect(state()).toMatchObject({ status: "ready", user: ASHA, companyId: "company-northstar" });
    expect(localStorage.getItem("opsdesk-company")).toBe("company-northstar");

    // The first request is about no company; later ones are about the one that opened.
    await unwrap(client.GET("/api/v1/members"));
    expect(calls[0]?.headers.has("X-Company-ID")).toBe(false);
    expect(calls[1]?.headers.get("X-Company-ID")).toBe("company-northstar");
  });

  it("reopens the company used last time", async () => {
    localStorage.setItem("opsdesk-company", "company-acme");
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [northstar, acme] } } });

    await state().load();

    expect(state().companyId).toBe("company-acme");
  });

  it("ignores a remembered company the user is no longer in", async () => {
    localStorage.setItem("opsdesk-company", "company-gone");
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [northstar] } } });

    await state().load();

    expect(state().companyId).toBe("company-northstar");
  });

  it("is ready with no company for someone who has none", async () => {
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [] } } });

    await state().load();

    expect(state()).toMatchObject({ status: "ready", companyId: null, memberships: [] });
  });

  it("keeps the server's message when loading fails", async () => {
    mockApi({ "GET /me": problem(403, "email-not-verified", "Verify your email address, then sign in again.") });

    await state().load();

    expect(state()).toMatchObject({
      status: "failed",
      error: "Verify your email address, then sign in again.",
      errorCode: "email-not-verified",
      user: null,
    });
  });
});

describe("refresh", () => {
  it("takes a new role without leaving the company", async () => {
    useSession.setState({ status: "ready", user: ASHA, memberships: [northstar, acme], companyId: "company-acme" });
    mockApi({ "GET /me": { body: { user: ASHA, memberships: [northstar, membership("viewer", "Acme Traders", "company-acme")] } } });

    await state().refresh();

    expect(state()).toMatchObject({ status: "ready", companyId: "company-acme" });
    expect(renderHook(() => useCan("tasks.create")).result.current).toBe(false);
  });

  it("moves to another company when the person was removed from the open one", async () => {
    useSession.setState({ status: "ready", user: ASHA, memberships: [northstar, acme], companyId: "company-acme" });
    const calls = mockApi({ "GET /me": { body: { user: ASHA, memberships: [northstar] } }, "GET /members": { body: [] } });

    await state().refresh();
    await unwrap(client.GET("/api/v1/members"));

    expect(state().companyId).toBe("company-northstar");
    expect(calls[1]?.headers.get("X-Company-ID")).toBe("company-northstar");
    expect(localStorage.getItem("opsdesk-company")).toBe("company-northstar");
  });

  it("keeps what it has when the account cannot be read", async () => {
    signInAs("manager");
    mockApi({ "GET /me": problem(500, "internal-error", "Something went wrong on our side.") });

    await state().refresh();

    expect(state()).toMatchObject({ status: "ready", companyId: "company-northstar", error: null });
  });

  it("does nothing before the account has loaded", async () => {
    const calls = mockApi({});

    await state().refresh();

    expect(calls).toHaveLength(0);
  });
});

describe("companies", () => {
  it("switches company and sends the new one with later requests", async () => {
    useSession.setState({ status: "ready", user: ASHA, memberships: [northstar, acme], companyId: "company-northstar" });

    state().switchCompany("company-acme");
    const calls = mockApi({ "GET /members": { body: [] } });
    await unwrap(client.GET("/api/v1/members"));

    expect(state().companyId).toBe("company-acme");
    expect(calls[0]?.headers.get("X-Company-ID")).toBe("company-acme");
    expect(localStorage.getItem("opsdesk-company")).toBe("company-acme");
  });

  it("refuses to switch to a company the user is not in", () => {
    signInAs("manager");

    state().switchCompany("company-other");

    expect(state().companyId).toBe("company-northstar");
  });

  it("creates a company and moves into it as owner", async () => {
    signInAs("viewer");
    const calls = mockApi({ "POST /companies": { status: 201, body: acme } });

    await state().createCompany("Acme Traders");

    expect(calls[0]?.body).toEqual({ name: "Acme Traders" });
    expect(state().companyId).toBe("company-acme");
    expect(state().memberships).toHaveLength(2);
    expect(renderHook(() => useCan("company.delete")).result.current).toBe(true);
  });
});

describe("useCan", () => {
  it("follows the role in the active company", () => {
    useSession.setState({ status: "ready", user: ASHA, memberships: [northstar, acme], companyId: "company-northstar" });
    const { result, rerender } = renderHook(() => [useCan("approvals.decide"), useCan("agents.edit")]);
    expect(result.current).toEqual([true, false]);

    state().switchCompany("company-acme");
    rerender();

    expect(result.current).toEqual([true, true]);
  });

  it("allows nothing before the account has loaded", () => {
    useSession.setState({ status: "loading" });

    expect(renderHook(() => useCan("tasks.create")).result.current).toBe(false);
  });

  it("forgets the user on sign-out", () => {
    signInAs("owner");

    state().clear();

    expect(state()).toMatchObject({ user: null, memberships: [], companyId: null });
  });
});
