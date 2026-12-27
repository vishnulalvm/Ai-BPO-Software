/** MCP servers: the words for them, and the way back after signing in to one. */
import type { ServerTool, ToolServer, ToolUse } from "../types";

export const SERVER_STATUS: Record<ToolServer["status"], { label: string; className: string }> = {
  connected: { label: "Connected", className: "bg-ok-soft text-ok" },
  "sign-in": { label: "Sign in needed", className: "bg-warn-soft text-warn" },
  attention: { label: "Needs attention", className: "bg-warn-soft text-warn" },
};

/** What agents may do with a tool. The approval settings of an agent count for the ones that change something. */
export const USE_LABEL: Record<ToolUse, string> = {
  look: "Only looks things up",
  change: "Changes something",
  off: "Not used",
};

/** The tools that only look things up by the server's own word, and count as changing something until a person agrees. */
export const saidToRead = (tools: ServerTool[]) => tools.filter((tool) => tool.reads && tool.use === "change");

/** How many of a server's tools agents are given. */
export const usedTools = (tools: ServerTool[]) => tools.filter((tool) => tool.use !== "off").length;

/** Signing in leaves the app. This tab remembers where the person was, for the page they come back to. */
const BACK = "opsdesk-mcp-back";

export const rememberWay = (path: string) => window.sessionStorage.setItem(BACK, path);

/** Where the person was, once. Without it: Settings, where the servers are too. */
export function wayBack(): string {
  const path = window.sessionStorage.getItem(BACK);
  window.sessionStorage.removeItem(BACK);
  return path ?? "/settings?section=integrations";
}
