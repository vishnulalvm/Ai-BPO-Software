import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ConfirmDialog } from "./components/Common";
import { Sidebar } from "./components/Sidebar";
import { TaskDetailDrawer } from "./components/TaskDetailDrawer";
import { Topbar } from "./components/Topbar";
import { IconButton } from "./components/ui/Button";
import { useOverlay } from "./components/ui/Overlay";
import { Toaster } from "./components/ui/Toaster";
import { cn } from "./lib/format";
import { navigate, useRoute, type PageId } from "./lib/route";
import { Activity } from "./pages/Activity";
import { AgentDetails } from "./pages/AgentDetails";
import { AgentsWorkspace } from "./pages/AgentsWorkspace";
import { Approvals } from "./pages/Approvals";
import { Integrations } from "./pages/Integrations";
import { Overview } from "./pages/Overview";
import { Reports } from "./pages/Reports";
import { Settings } from "./pages/Settings";
import { Tasks } from "./pages/Tasks";
import { useStore } from "./store/useStore";

const TITLES: Record<PageId, string> = {
  overview: "Overview",
  agents: "Agents",
  tasks: "Tasks",
  approvals: "Approvals",
  activity: "Activity",
  integrations: "Integrations",
  reports: "Reports",
  settings: "Settings",
};

const COLLAPSE_KEY = "opsdesk-sidebar-collapsed";

function readCollapsed() {
  try {
    return window.localStorage.getItem(COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}

function MobileNav({ page, onClose }: { page: PageId; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useOverlay(ref, onClose);
  return (
    <div className="fixed inset-0 z-(--z-overlay) lg:hidden">
      <div className="absolute inset-0 animate-fade-in bg-ink/30" onClick={onClose} aria-hidden="true" />
      <div ref={ref} role="dialog" aria-modal="true" aria-label="Navigation" tabIndex={-1} className="absolute inset-y-0 start-0 w-64 max-w-[85vw] animate-fade-in border-e border-line bg-paper outline-none">
        <IconButton label="Close navigation" size="sm" className="absolute end-3 top-3.5" onClick={onClose}>
          <X className="size-4" />
        </IconButton>
        <Sidebar page={page} collapsed={false} onNavigate={onClose} />
      </div>
    </div>
  );
}

export default function App() {
  const route = useRoute();
  const resetDemo = useStore((s) => s.resetDemo);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [mobileNav, setMobileNav] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);

  useEffect(() => {
    document.title = `${TITLES[route.page]} | Opsdesk prototype`;
  }, [route.page]);

  const toggleSidebar = () =>
    setCollapsed((value) => {
      try {
        window.localStorage.setItem(COLLAPSE_KEY, value ? "0" : "1");
      } catch {
        // Storage can be blocked; the sidebar still works for this session.
      }
      return !value;
    });

  const routeKey = `${route.page}/${route.param ?? ""}`;
  const fill = route.page === "agents" && !route.param;

  return (
    <div className={cn("grid h-dvh overflow-hidden bg-paper", collapsed ? "lg:grid-cols-[3.5rem_minmax(0,1fr)]" : "lg:grid-cols-[14rem_minmax(0,1fr)]")}>
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:start-3 focus:top-3 focus:z-(--z-tooltip) focus:rounded-md focus:bg-ink focus:px-3 focus:py-2 focus:text-label focus:text-paper">
        Skip to content
      </a>

      <aside className="min-h-0 border-e border-line max-lg:hidden">
        <Sidebar page={route.page} collapsed={collapsed} />
      </aside>

      <div className="flex min-h-0 min-w-0 flex-col">
        <Topbar onToggleSidebar={toggleSidebar} onOpenMobileNav={() => setMobileNav(true)} onReset={() => setConfirmReset(true)} />
        <main id="main" tabIndex={-1} className={cn("quiet-scroll min-h-0 flex-1 outline-none", fill ? "overflow-hidden" : "overflow-y-auto")}>
          {route.page === "overview" && <Overview />}
          {route.page === "agents" &&
            (route.param ? <AgentDetails key={routeKey} agentId={route.param} /> : <AgentsWorkspace key={route.query.get("filter") ?? "all"} initialFilter={route.query.get("filter")} />)}
          {route.page === "tasks" && <Tasks key={route.query.get("status") ?? "all"} initialStatus={route.query.get("status")} />}
          {route.page === "approvals" && <Approvals />}
          {route.page === "activity" && <Activity />}
          {route.page === "integrations" && <Integrations />}
          {route.page === "reports" && <Reports />}
          {route.page === "settings" && <Settings section={route.query.get("section")} onReset={() => setConfirmReset(true)} />}
        </main>
      </div>

      {mobileNav && <MobileNav page={route.page} onClose={() => setMobileNav(false)} />}
      <TaskDetailDrawer />
      {confirmReset && (
        <ConfirmDialog
          danger
          title="Reset the demo data?"
          body="This restores the original agents, tasks, approvals, integrations and settings. Any changes you made in this browser are lost."
          confirmLabel="Reset demo data"
          onClose={() => setConfirmReset(false)}
          onConfirm={() => {
            resetDemo();
            navigate("/overview");
          }}
        />
      )}
      <Toaster />
    </div>
  );
}
