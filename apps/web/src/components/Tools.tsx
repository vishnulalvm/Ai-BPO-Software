import { BookOpenCheck, Contact, Database, FileSpreadsheet, Folder, Mail, Sheet, Wrench, type LucideIcon } from "lucide-react";
import { cn } from "../lib/format";
import { useStore } from "../store/useStore";
import type { IntegrationKind, IntegrationStatus } from "../types";

export const TOOL_ICON: Record<IntegrationKind, LucideIcon> = {
  gmail: Mail,
  sheets: Sheet,
  excel: FileSpreadsheet,
  tally: BookOpenCheck,
  erp: Database,
  crm: Contact,
  folders: Folder,
};

/** Each tool keeps one recognisable colour wherever it appears. */
export const TOOL_COLOR: Record<IntegrationKind, string> = {
  gmail: "#e0533d",
  sheets: "#1e9e5a",
  excel: "#1d7044",
  tally: "#2f6bed",
  erp: "#6b5bd6",
  crm: "#dc7b05",
  folders: "#5d6b7e",
};

/** How a connection stands, in the words and colours every screen uses for it. */
export const TOOL_STATUS: Record<IntegrationStatus, { label: string; className: string }> = {
  connected: { label: "Connected", className: "bg-ok-soft text-ok" },
  attention: { label: "Needs attention", className: "bg-warn-soft text-warn" },
  not_connected: { label: "Not connected", className: "bg-paper-2 text-ink-2" },
};

/** Overlapping round tool badges, like an avatar stack. */
export function ToolStack({ toolIds, max = 3, size = "sm" }: { toolIds: string[]; max?: number; size?: "sm" | "md" }) {
  const integrations = useStore((s) => s.integrations);
  const tools = toolIds.map((id) => integrations.find((i) => i.id === id)).filter((t) => t !== undefined);
  if (tools.length === 0) return null;
  const shown = tools.slice(0, max);
  const extra = tools.length - shown.length;
  const box = size === "sm" ? "size-6" : "size-7";
  const icon = size === "sm" ? "size-3" : "size-3.5";

  return (
    <span className="flex items-center -space-x-1.5" aria-label={`Uses ${tools.map((t) => t.name).join(", ")}`}>
      {shown.map((tool) => {
        const Icon = TOOL_ICON[tool.kind] ?? Wrench;
        const color = TOOL_COLOR[tool.kind] ?? "#5d6b7e";
        return (
          <span
            key={tool.id}
            title={
              tool.status === "connected"
                ? tool.name
                : `${tool.name} (${tool.status === "attention" ? "needs attention" : "not connected"})`
            }
            className={cn("relative flex items-center justify-center rounded-full ring-2 ring-surface", box)}
            style={{ background: `${color}1a`, color }}
          >
            <Icon className={icon} strokeWidth={2.25} />
            {tool.status === "attention" && <span className="absolute -end-0.5 -top-0.5 size-2 rounded-full bg-bad ring-2 ring-surface" />}
          </span>
        );
      })}
      {extra > 0 && (
        <span
          className={cn(
            "flex items-center justify-center rounded-full bg-paper-2 text-[0.6875rem] font-medium text-ink-2 ring-2 ring-surface",
            box,
          )}
        >
          +{extra}
        </span>
      )}
    </span>
  );
}
