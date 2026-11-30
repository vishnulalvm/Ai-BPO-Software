import { Activity, Bot, ChartColumn, CircleCheckBig, LayoutDashboard, ListChecks, Plug, Settings, type LucideIcon } from "lucide-react";
import { cn, count } from "../lib/format";
import { href, type PageId } from "../lib/route";
import { useStore } from "../store/useStore";
import { Progress } from "./ui/Fields";

const NAV: { page: PageId; label: string; icon: LucideIcon }[] = [
  { page: "overview", label: "Overview", icon: LayoutDashboard },
  { page: "agents", label: "Agents", icon: Bot },
  { page: "tasks", label: "Tasks", icon: ListChecks },
  { page: "approvals", label: "Approvals", icon: CircleCheckBig },
  { page: "activity", label: "Activity", icon: Activity },
  { page: "integrations", label: "Integrations", icon: Plug },
  { page: "reports", label: "Reports", icon: ChartColumn },
  { page: "settings", label: "Settings", icon: Settings },
];

export function Logo({ compact }: { compact?: boolean }) {
  return (
    <a href={href("/overview")} className="flex items-center gap-2.5 rounded-md" aria-label="Opsdesk, go to overview">
      <svg viewBox="0 0 32 32" className="size-7 shrink-0" aria-hidden="true">
        <rect width="32" height="32" rx="7" fill="var(--color-ink)" />
        <path d="M9 21V11h6.5a3.5 3.5 0 0 1 0 7H13" fill="none" stroke="var(--color-surface)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="22" cy="20.5" r="1.9" fill="#8f88ee" />
      </svg>
      {!compact && <span className="text-heading tracking-tight">Opsdesk</span>}
    </a>
  );
}

interface SidebarProps {
  page: PageId;
  collapsed: boolean;
  onNavigate?: () => void;
}

export function Sidebar({ page, collapsed, onNavigate }: SidebarProps) {
  const pending = useStore((s) => s.approvals.filter((a) => a.status === "pending").length);
  const usage = useStore((s) => s.usage);
  const used = Math.round((usage.actionsUsed / usage.actionsLimit) * 100);

  return (
    <div className="flex h-full flex-col">
      <div className={cn("flex h-14 shrink-0 items-center", collapsed ? "justify-center" : "px-4")}>
        <Logo compact={collapsed} />
      </div>

      <nav aria-label="Main" className={cn("flex-1 overflow-y-auto py-2", collapsed ? "px-2" : "px-3")}>
        <ul className="flex flex-col gap-0.5">
          {NAV.map(({ page: target, label, icon: Icon }) => {
            const active = page === target;
            const badge = target === "approvals" && pending > 0 ? pending : null;
            return (
              <li key={target}>
                <a
                  href={href(`/${target}`)}
                  onClick={onNavigate}
                  aria-current={active ? "page" : undefined}
                  title={collapsed ? label : undefined}
                  className={cn(
                    "relative flex h-9 items-center gap-2.5 rounded-md text-label transition-colors",
                    collapsed ? "justify-center" : "px-2.5",
                    active ? "bg-paper-2 text-ink" : "font-normal text-ink-2 hover:bg-paper-2/60 hover:text-ink",
                  )}
                >
                  <Icon className={cn("size-4 shrink-0", active && "text-accent")} strokeWidth={active ? 2.25 : 2} />
                  {!collapsed && <span className="flex-1">{label}</span>}
                  {badge !== null &&
                    (collapsed ? (
                      <span className="absolute end-1.5 top-1.5 size-2 rounded-full bg-warn ring-2 ring-paper" aria-label={`${badge} pending`} />
                    ) : (
                      <span className="tnum rounded bg-warn-soft px-1.5 text-caption font-medium text-warn" aria-label={`${badge} pending`}>
                        {badge}
                      </span>
                    ))}
                </a>
              </li>
            );
          })}
        </ul>
      </nav>

      {!collapsed && (
        <div className="m-3 rounded-lg border border-line p-3">
          <div className="flex items-baseline justify-between gap-2">
            <p className="text-label">Automation usage</p>
            <p className="tnum text-caption text-ink-2">{used}%</p>
          </div>
          <p className="tnum mt-0.5 mb-2 text-caption text-ink-2">
            {count(usage.actionsUsed)} of {count(usage.actionsLimit)} actions
          </p>
          <Progress value={used} label="Automation usage this period" />
          <a href={href("/settings?section=billing")} onClick={onNavigate} className="mt-2.5 inline-block text-caption font-medium text-accent hover:underline hover:underline-offset-4">
            View usage and billing
          </a>
        </div>
      )}
    </div>
  );
}
