import { Bell, Building2, Check, ChevronsUpDown, CircleAlert, FlaskConical, Menu as MenuIcon, PanelLeft, RotateCcw, Search, Settings, ShieldCheck } from "lucide-react";
import { useMemo, useState } from "react";
import { cn, initials, relative } from "../lib/format";
import { navigate } from "../lib/route";
import { useStore } from "../store/useStore";
import { AgentMark, StatusBadge } from "./Badges";
import { EmptyState } from "./Common";
import { IconButton } from "./ui/Button";
import { Tip } from "./ui/Fields";
import { Menu, useDismiss } from "./ui/Menu";

function GlobalSearch() {
  const tasks = useStore((s) => s.tasks);
  const agents = useStore((s) => s.agents);
  const openTask = useStore((s) => s.openTask);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return { tasks: [], agents: [] };
    return {
      agents: agents.filter((a) => a.name.toLowerCase().includes(q)).slice(0, 3),
      tasks: tasks.filter((t) => `${t.id} ${t.title} ${t.description}`.toLowerCase().includes(q)).slice(0, 6),
    };
  }, [query, tasks, agents]);
  const empty = results.tasks.length + results.agents.length === 0;

  const pick = (fn: () => void) => {
    fn();
    setOpen(false);
    setQuery("");
  };

  return (
    <div ref={ref} className="relative w-full max-w-md">
      <Search className="pointer-events-none absolute start-2.5 top-1/2 size-4 -translate-y-1/2 text-ink-2" aria-hidden="true" />
      <input
        type="search"
        role="combobox"
        aria-expanded={open && Boolean(query.trim())}
        aria-controls="global-search-results"
        aria-label="Search tasks and agents"
        placeholder="Search tasks and agents"
        value={query}
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
        className="h-9 w-full rounded-md border border-transparent bg-paper-2 ps-8 pe-3 text-body text-ink transition-colors placeholder:text-ink-2 hover:border-line-2 focus:border-accent focus:bg-surface focus:ring-2 focus:ring-accent/20 focus:outline-none [&::-webkit-search-cancel-button]:hidden"
      />
      {open && query.trim() && (
        <div id="global-search-results" className="absolute inset-x-0 top-full z-(--z-dropdown) mt-1 max-h-[70dvh] animate-pop-in overflow-y-auto rounded-lg border border-line bg-surface p-1 shadow-pop">
          {empty && <EmptyState compact title={`No results for “${query.trim()}”`} body="Try a task ID such as ACC-7842, a vendor name or an agent name." />}
          {results.agents.map((agent) => (
            <button key={agent.id} type="button" onClick={() => pick(() => navigate(`/agents/${agent.id}`))} className="flex w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-start hover:bg-paper-2">
              <AgentMark agent={agent} size="sm" />
              <span className="flex-1 truncate text-label">{agent.name}</span>
              <span className="text-caption text-ink-2">Agent</span>
            </button>
          ))}
          {results.tasks.map((task) => (
            <button key={task.id} type="button" onClick={() => pick(() => openTask(task.id))} className="flex w-full items-center gap-3 rounded-md px-2 py-1.5 text-start hover:bg-paper-2">
              <span className="mono w-18 shrink-0 text-caption text-ink-2">{task.id}</span>
              <span className="min-w-0 flex-1 truncate text-label font-normal">{task.title}</span>
              <StatusBadge status={task.status} />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function Notifications() {
  const approvals = useStore((s) => s.approvals);
  const tasks = useStore((s) => s.tasks);
  const openTask = useStore((s) => s.openTask);
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));

  const items = useMemo(() => {
    const pending = approvals
      .filter((a) => a.status === "pending")
      .map((a) => ({ id: a.id, taskId: a.taskId, at: a.requestedAt, kind: "approval" as const, text: a.action }));
    const failed = tasks
      .filter((t) => t.status === "failed")
      .map((t) => ({ id: t.id, taskId: t.id, at: t.updatedAt, kind: "failed" as const, text: `${t.title} stopped` }));
    return [...failed, ...pending].sort((a, b) => b.at.localeCompare(a.at));
  }, [approvals, tasks]);

  return (
    <div ref={ref} className="relative">
      <IconButton label={`Notifications, ${items.length} need attention`} aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <Bell className="size-4.5" />
        {items.length > 0 && <span className="absolute end-1.5 top-1.5 size-2 rounded-full bg-bad ring-2 ring-paper" />}
      </IconButton>
      {open && (
        <div className="absolute end-0 top-full z-(--z-dropdown) mt-1 w-80 max-w-[calc(100vw-2rem)] animate-pop-in rounded-lg border border-line bg-surface shadow-pop">
          <p className="border-b border-line px-3 py-2.5 text-heading">Needs your attention</p>
          {items.length === 0 ? (
            <EmptyState compact icon={<Check />} title="You're all caught up" body="Approval requests and failed tasks show up here." />
          ) : (
            <ul className="max-h-80 overflow-y-auto p-1">
              {items.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => {
                      openTask(item.taskId);
                      setOpen(false);
                    }}
                    className="flex w-full items-start gap-2.5 rounded-md px-2 py-2 text-start hover:bg-paper-2"
                  >
                    {item.kind === "failed" ? <CircleAlert className="mt-0.5 size-4 shrink-0 text-bad" /> : <ShieldCheck className="mt-0.5 size-4 shrink-0 text-warn" />}
                    <span className="min-w-0 flex-1">
                      <span className="block text-label font-normal text-ink">{item.text}</span>
                      <span className="block text-caption text-ink-2">
                        {item.kind === "failed" ? "Task failed" : "Approval requested"}, {relative(item.at).toLowerCase()}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

interface TopbarProps {
  onToggleSidebar: () => void;
  onOpenMobileNav: () => void;
  onReset: () => void;
}

export function Topbar({ onToggleSidebar, onOpenMobileNav, onReset }: TopbarProps) {
  const company = useStore((s) => s.company);
  const toast = useStore((s) => s.toast);

  return (
    <header className="flex h-14 shrink-0 items-center gap-2 border-b border-line bg-paper px-3 sm:gap-3 sm:px-4">
      <IconButton label="Open navigation" className="lg:hidden" onClick={onOpenMobileNav}>
        <MenuIcon className="size-4.5" />
      </IconButton>
      <IconButton label="Collapse or expand the sidebar" className="max-lg:hidden" onClick={onToggleSidebar}>
        <PanelLeft className="size-4.5" />
      </IconButton>

      <Menu
        align="start"
        width="w-64"
        trigger={(props) => (
          <button type="button" {...props} className="flex h-9 min-w-0 items-center gap-2 rounded-md px-2 text-label hover:bg-paper-2 max-sm:hidden">
            <Building2 className="size-4 shrink-0 text-ink-2" />
            <span className="truncate">{company.name}</span>
            <ChevronsUpDown className="size-3.5 shrink-0 text-ink-2" />
          </button>
        )}
        items={[
          { label: company.name, hint: "Demo company, signed in", icon: <Check />, onSelect: () => undefined },
          { label: "Company settings", icon: <Settings />, onSelect: () => navigate("/settings?section=company") },
          {
            label: "Add a company",
            hint: "Not part of this prototype",
            icon: <Building2 />,
            onSelect: () => toast("Switching companies is not part of this prototype", "info"),
          },
        ]}
      />

      <div className="flex min-w-0 flex-1 justify-center px-1">
        <GlobalSearch />
      </div>

      <Tip text="Everything here is demo data. No agents run, and nothing is sent to Gmail, Tally or any other system.">
        <span className="flex h-7 items-center gap-1.5 rounded-md border border-line-2 px-2 text-caption font-medium text-ink-2 max-md:hidden">
          <FlaskConical className="size-3.5" />
          Prototype
        </span>
      </Tip>

      <Notifications />

      <Menu
        width="w-60"
        trigger={(props) => (
          <button
            type="button"
            {...props}
            aria-label={`Account menu for ${company.user.name}`}
            className={cn("flex size-8 shrink-0 items-center justify-center rounded-full bg-ink text-caption font-semibold text-paper")}
          >
            {initials(company.user.name)}
          </button>
        )}
        items={[
          { label: company.user.name, hint: company.user.role, onSelect: () => navigate("/settings?section=company") },
          { label: "Settings", icon: <Settings />, onSelect: () => navigate("/settings") },
          { label: "Reset demo data", icon: <RotateCcw />, onSelect: onReset },
        ]}
      />
    </header>
  );
}
