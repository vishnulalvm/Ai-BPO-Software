import { useMemo, useSyncExternalStore } from "react";

export type PageId = "chat" | "board" | "agents" | "settings";

const PAGES: PageId[] = ["chat", "board", "agents", "settings"];

export interface Route {
  page: PageId;
  /** Second path segment: an agent id ("new" for a new one) or a chat id. */
  param?: string;
  query: URLSearchParams;
}

/** Where the sign-in page of an MCP server sends a person back to: `#/mcp-sign-in?answer=<what it said>`. */
export const SERVER_SIGN_IN = "mcp-sign-in";

function parse(hash: string): Route {
  const [path = "", search = ""] = hash.replace(/^#\/?/, "").split("?");
  const [first, second] = path.split("/");
  if (first === SERVER_SIGN_IN) return { page: "settings", param: first, query: new URLSearchParams(search) };
  const page = PAGES.includes(first as PageId) ? (first as PageId) : "chat";
  return { page, param: second || undefined, query: new URLSearchParams(search) };
}

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

/** Tiny hash router. Keeps the prototype dependency-free and works from a file server or a Tauri shell. */
export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  return useMemo(() => parse(hash), [hash]);
}

/** The second path segment of the page that shows a proposed team: `#/agents/team?plan=<id>`. */
export const TEAM = "team";

export const teamPlanPath = (planId: string) => `/agents/${TEAM}?plan=${planId}`;

export function href(path: string) {
  return `#${path.startsWith("/") ? path : `/${path}`}`;
}

export function navigate(path: string) {
  window.location.hash = href(path);
}

/** The same, without a way back to where the person is now: for an address that has done its work. */
export function replaceRoute(path: string) {
  window.location.replace(href(path));
}
