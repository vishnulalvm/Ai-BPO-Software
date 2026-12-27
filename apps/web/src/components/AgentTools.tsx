import { Wrench } from "lucide-react";
import { cn } from "../lib/format";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Integration } from "../types";
import { OfficeSetup } from "./IntegrationsPanel";
import { TOOL_COLOR, TOOL_ICON, TOOL_STATUS } from "./Tools";
import { Button } from "./ui/Button";

export function AppIcon({ app, className }: { app: Integration; className?: string }) {
  const Icon = TOOL_ICON[app.kind] ?? Wrench;
  const color = TOOL_COLOR[app.kind] ?? "#5d6b7e";
  return (
    <span
      className={cn("flex shrink-0 items-center justify-center rounded-md", className)}
      style={{ background: `${color}1a`, color }}
      aria-hidden="true"
    >
      <Icon className="size-3.5" strokeWidth={2} />
    </span>
  );
}

/**
 * The way to connect an app from here, or why there is none: signing in starts here, and so does pairing
 * the office computer for what it brings (`OfficeSetup`). Nothing sends the person to Settings.
 */
export function ConnectApp({ app, onConnect }: { app: Integration; onConnect: (app: Integration) => void }) {
  const canManage = useCan("integrations.manage");
  if (app.status === "connected") return null;
  const byComputer = app.way === "computer";
  if (canManage && !byComputer && app.connectable)
    return (
      <Button size="sm" variant="primary" className="self-start" onClick={() => onConnect(app)}>
        {app.status === "attention" ? `Connect ${app.name} again` : `Connect ${app.name}`}
      </Button>
    );
  if (canManage && byComputer) return <OfficeSetup app={app} />;
  const why = app.note ?? (canManage ? app.setup : "Ask an admin or an owner to connect it.");
  return why ? <p className="text-caption text-ink-2">{why}</p> : null;
}

interface AgentAppsProps {
  /** The ids of the apps ticked for the agent. */
  chosen: string[];
  onChoose: (ids: string[]) => void;
  onConnect: (app: Integration) => void;
}

/** The apps Opsdesk connects to, with a tick for each one the agent may use. */
export function AgentAppList({ chosen, onChoose, onConnect }: AgentAppsProps) {
  const integrations = useStore((s) => s.integrations);
  return (
    <fieldset>
      <legend className="sr-only">Apps this agent can use</legend>
      <ul className="divide-y divide-line rounded-lg border border-line">
        {integrations.map((app) => {
          const checked = chosen.includes(app.id);
          return (
            <li key={app.id} className="flex flex-col gap-2 px-3 py-2.5">
              <label className="flex cursor-pointer items-center gap-3">
                <input
                  type="checkbox"
                  className="size-4 shrink-0 accent-(--color-accent)"
                  checked={checked}
                  onChange={() => onChoose(checked ? chosen.filter((id) => id !== app.id) : [...chosen, app.id])}
                />
                <AppIcon app={app} className="size-8" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-label">{app.name}</span>
                  <span className="line-clamp-2 text-caption text-ink-2">{app.description}</span>
                </span>
                <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-caption font-medium", TOOL_STATUS[app.status].className)}>
                  {TOOL_STATUS[app.status].label}
                </span>
              </label>
              {/* An app the agent is to use and cannot reach: the way to connect it is right here. */}
              {checked && app.status !== "connected" && (
                <div className="flex flex-col gap-2 ps-18 pb-1">
                  <ConnectApp app={app} onConnect={onConnect} />
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}
