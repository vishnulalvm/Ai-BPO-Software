import { describe, expect, it, vi } from "vitest";
import { mockApi, problem } from "../test/api";
import { ApiError, apiOrigin, atApi, client, errorMessage, setApiCompany, setTokenSource, unwrap } from "./api";

describe("where the API is", () => {
  it("is the page's own site, unless the build names another: the desktop app's pages come from the app", () => {
    expect(apiOrigin(undefined, "https://app.example.com")).toBe("https://app.example.com");
    expect(apiOrigin("", "http://localhost:5173")).toBe("http://localhost:5173");
    expect(apiOrigin("https://api.example.com/", "tauri://localhost")).toBe("https://api.example.com");
  });

  it("is where a file's address leads when the API gave only a path", () => {
    expect(atApi("/api/v1/files/bytes/token")).toBe(`${window.location.origin}/api/v1/files/bytes/token`);
    expect(atApi("https://bucket.example.com/key?signature=1")).toBe("https://bucket.example.com/key?signature=1");
  });
});

describe("api client", () => {
  it("sends the session token and the active company", async () => {
    const calls = mockApi({ "GET /members": { body: [] } });
    setTokenSource(async () => "token-123");
    setApiCompany("company-1");

    await unwrap(client.GET("/api/v1/members"));

    expect(calls[0]?.headers.get("Authorization")).toBe("Bearer token-123");
    expect(calls[0]?.headers.get("X-Company-ID")).toBe("company-1");
    setTokenSource(async () => null);
  });

  it("leaves both headers out when there is no session and no company", async () => {
    const calls = mockApi({ "GET /me": { body: {} } });

    await unwrap(client.GET("/api/v1/me"));

    expect(calls[0]?.headers.has("Authorization")).toBe(false);
    expect(calls[0]?.headers.has("X-Company-ID")).toBe(false);
  });

  it("sends a JSON body and returns the parsed reply", async () => {
    const calls = mockApi({ "POST /companies": { status: 201, body: { role: "owner" } } });

    const created = await unwrap(client.POST("/api/v1/companies", { body: { name: "Acme" } }));

    expect(created).toEqual({ role: "owner" });
    expect(calls[0]?.body).toEqual({ name: "Acme" });
    expect(calls[0]?.headers.get("Content-Type")).toBe("application/json");
  });

  it("puts path and query parameters in the address", async () => {
    const calls = mockApi({ "GET /tasks": { body: { items: [], nextCursor: null } }, "GET /tasks/t-1": { body: {} } });

    await unwrap(client.GET("/api/v1/tasks", { params: { query: { status: ["failed", "paused"], limit: 20 } } }));
    await unwrap(client.GET("/api/v1/tasks/{task_id}", { params: { path: { task_id: "t-1" } } }));

    expect(calls[0]?.query.getAll("status")).toEqual(["failed", "paused"]);
    expect(calls[0]?.query.get("limit")).toBe("20");
    expect(calls[1]?.path).toBe("/tasks/t-1");
  });

  it("returns nothing for 204", async () => {
    mockApi({ "DELETE /members/u1": { status: 204 } });

    await expect(unwrap(client.DELETE("/api/v1/members/{user_id}", { params: { path: { user_id: "u1" } } }))).resolves.toBeUndefined();
  });

  it("turns a problem reply into an error with the server's wording and code", async () => {
    mockApi({ "POST /companies": problem(409, "conflict", "A company with this name already exists.") });

    const error = await unwrap(client.POST("/api/v1/companies", { body: { name: "Acme" } })).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, code: "conflict", message: "A company with this name already exists." });
  });

  it("falls back to plain wording when the reply is not a problem document", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("<html>Bad gateway</html>", { status: 502 })),
    );

    const error = await unwrap(client.GET("/api/v1/me")).catch((e: unknown) => e);

    expect(error).toMatchObject({ status: 502, code: "http-502", message: "The server had a problem. Try again in a moment." });
  });

  it("explains a network failure", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );

    const error = await unwrap(client.GET("/api/v1/me")).catch((e: unknown) => e);

    expect(error).toMatchObject({ status: 0, code: "network" });
    expect(errorMessage(error)).toBe("We couldn't reach the server. Check your connection and try again.");
  });

  it("does not show the text of unexpected errors", () => {
    expect(errorMessage(new Error("Cannot read properties of undefined"))).toBe(
      "Something unexpected happened. Reload the page and try again.",
    );
  });
});
