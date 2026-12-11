import { describe, expect, it } from "vitest";
import { outside, placeOf } from "./links";

describe("a link that opens the desktop app", () => {
  it("is the web app's address after the #, or short for a task", () => {
    expect(placeOf("opsdesk://board?company=c-1&task=t-9")).toBe("/board?company=c-1&task=t-9");
    expect(placeOf("opsdesk://settings?section=notifications")).toBe("/settings?section=notifications");
    expect(placeOf("opsdesk://agents/agent-7")).toBe("/agents/agent-7");
    expect(placeOf("opsdesk://chat")).toBe("/chat");
    expect(placeOf("opsdesk://task/t-9")).toBe("/board?task=t-9");
    expect(placeOf("opsdesk://task/t-9?company=c-1")).toBe("/board?company=c-1&task=t-9");
  });

  it("is read the way each system hands it over", () => {
    // Windows adds a slash, and nobody types the scheme in one case.
    expect(placeOf("opsdesk://board/?task=t-9")).toBe("/board?task=t-9");
    expect(placeOf("OPSDESK://Board")).toBe("/board");
    expect(placeOf("  opsdesk://chat\n")).toBe("/chat");
    expect(placeOf("opsdesk://board?task=t-9#top")).toBe("/board?task=t-9");
  });

  it("leads nowhere when it is not one of ours", () => {
    for (const link of [
      "opsdesk://",
      "opsdesk://task",
      "opsdesk://billing",
      "opsdesk://board/a/b",
      "opsdesk://board/..%2F..",
      "opsdesk://task/<script>",
      "https://example.com/#/board",
      "file:///etc/passwd",
      "",
    ]) {
      expect(placeOf(link), link).toBeNull();
    }
  });
});

describe("a link on a page", () => {
  const page = { href: "tauri://localhost/#/chat", origin: "tauri://localhost" } as Location;
  const anchor = (href: string | null) => {
    const a = document.createElement("a");
    if (href !== null) a.setAttribute("href", href);
    return a;
  };

  it("leads outside when it names another site or an email address", () => {
    expect(outside(anchor("https://example.com/prices?x=1"), page)).toBe("https://example.com/prices?x=1");
    expect(outside(anchor("http://example.com"), page)).toBe("http://example.com/");
    expect(outside(anchor("mailto:accounts@example.com"), page)).toBe("mailto:accounts@example.com");
  });

  it("stays inside when it is the app's own, or nothing a browser should be given", () => {
    for (const href of [
      "#/board",
      "#main",
      "/favicon.svg",
      "blob:tauri://localhost/1",
      "javascript:alert(1)",
      "file:///etc/passwd",
      "",
      null,
    ]) {
      expect(outside(anchor(href), page), String(href)).toBeNull();
    }
  });
});
