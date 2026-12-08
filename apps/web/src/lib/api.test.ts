import { describe, expect, it, vi } from "vitest";
import { mockApi, problem } from "../test/api";
import { ApiError, api, errorMessage, setApiCompany, setTokenSource } from "./api";

describe("api", () => {
  it("sends the session token and the active company", async () => {
    const calls = mockApi({ "GET /members": { body: [] } });
    setTokenSource(async () => "token-123");
    setApiCompany("company-1");

    await api("/members");

    expect(calls[0]?.headers).toMatchObject({ Authorization: "Bearer token-123", "X-Company-ID": "company-1" });
    setTokenSource(async () => null);
  });

  it("leaves both headers out when there is no session and no company", async () => {
    const calls = mockApi({ "GET /me": { body: {} } });

    await api("/me");

    expect(calls[0]?.headers).not.toHaveProperty("Authorization");
    expect(calls[0]?.headers).not.toHaveProperty("X-Company-ID");
  });

  it("sends a JSON body and returns the parsed reply", async () => {
    const calls = mockApi({ "POST /companies": { status: 201, body: { role: "owner" } } });

    const created = await api<{ role: string }>("/companies", { method: "POST", body: { name: "Acme" } });

    expect(created).toEqual({ role: "owner" });
    expect(calls[0]?.body).toEqual({ name: "Acme" });
    expect(calls[0]?.headers["Content-Type"]).toBe("application/json");
  });

  it("returns nothing for 204", async () => {
    mockApi({ "DELETE /members/u1": { status: 204 } });

    await expect(api("/members/u1", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("turns a problem reply into an error with the server's wording and code", async () => {
    mockApi({ "POST /invitations": problem(409, "conflict", "This person is already a member of the company.") });

    const error = await api("/invitations", { method: "POST", body: {} }).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, code: "conflict", message: "This person is already a member of the company." });
  });

  it("falls back to plain wording when the reply is not a problem document", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("<html>Bad gateway</html>", { status: 502 })),
    );

    const error = await api("/me").catch((e: unknown) => e);

    expect(error).toMatchObject({ status: 502, code: "http-502", message: "The server had a problem. Try again in a moment." });
  });

  it("explains a network failure", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );

    const error = await api("/me").catch((e: unknown) => e);

    expect(error).toMatchObject({ status: 0, code: "network" });
    expect(errorMessage(error)).toBe("We couldn't reach the server. Check your connection and try again.");
  });

  it("does not show the text of unexpected errors", () => {
    expect(errorMessage(new Error("Cannot read properties of undefined"))).toBe(
      "Something unexpected happened. Reload the page and try again.",
    );
  });
});
