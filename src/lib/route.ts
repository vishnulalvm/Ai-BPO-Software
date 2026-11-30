import { useMemo, useSyncExternalStore } from "react";

export type PageId =
  | "overview"
  | "agents"
  | "tasks"
  | "approvals"
  | "activity"
  | "integrations"
  | "reports"
  | "settings";

const PAGES: PageId[] = [
  "overview",
  "agents",
  "tasks",
  "approvals",
  "activity",
  "integrations",
  "reports",
  "settings",
];

export interface Route {
  page: PageId;
  /** Second path segment, for example the agent id in /agents/accounts. */
  param?: string;
  query: URLSearchParams;
}

function parse(hash: string): Route {
  const [path = "", search = ""] = hash.replace(/^#\/?/, "").split("?");
  const [first, second] = path.split("/");
  const page = PAGES.includes(first as PageId) ? (first as PageId) : "overview";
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

export function href(path: string) {
  return `#${path.startsWith("/") ? path : `/${path}`}`;
}

export function navigate(path: string) {
  window.location.hash = href(path);
}
