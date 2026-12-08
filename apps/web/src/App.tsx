import { useEffect } from "react";
import { WorkspaceGate } from "./api/WorkspaceGate";
import { HandoffModal } from "./components/HandoffModal";
import { Header } from "./components/Header";
import { TaskDetailDrawer } from "./components/TaskDetailDrawer";
import { Toaster } from "./components/ui/Toaster";
import { cn } from "./lib/format";
import { useRoute, type PageId, type Route } from "./lib/route";
import { AgentBuilder } from "./pages/AgentBuilder";
import { Agents } from "./pages/Agents";
import { Board } from "./pages/Board";
import { ChatPage } from "./pages/Chat";
import { Settings } from "./pages/Settings";
import { useStore } from "./store/useStore";

const TITLES: Record<PageId, string> = {
  chat: "Chat",
  board: "Board",
  agents: "Agents",
  settings: "Settings",
};

/** The screens, shown once the company's data has loaded. */
function Workspace({ route }: { route: Route }) {
  // Until the server keeps time itself (Phase 08), an open browser asks it to hand out repeating tasks that
  // are due. The server makes sure each run happens once, however many browsers ask.
  const runDueSchedules = useStore((s) => s.runDueSchedules);
  useEffect(() => {
    void runDueSchedules();
    const timer = window.setInterval(() => void runDueSchedules(), 30_000);
    return () => window.clearInterval(timer);
  }, [runDueSchedules]);

  return (
    <>
      {route.page === "chat" && <ChatPage chatId={route.param} />}
      {route.page === "board" && <Board key={route.query.get("filter") ?? "all"} initialFilter={route.query.get("filter")} />}
      {route.page === "agents" &&
        (route.param ? <AgentBuilder key={route.param} agentId={route.param === "new" ? undefined : route.param} /> : <Agents />)}
      {route.page === "settings" && <Settings section={route.query.get("section")} />}
      <TaskDetailDrawer />
      <HandoffModal />
    </>
  );
}

export default function App() {
  const route = useRoute();

  useEffect(() => {
    document.title = `${TITLES[route.page]} | Opsdesk`;
  }, [route.page]);

  const building = route.page === "agents" && Boolean(route.param);
  const fill = route.page === "chat" || route.page === "board" || building;

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-surface">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:start-3 focus:top-3 focus:z-(--z-tooltip) focus:rounded-md focus:bg-ink focus:px-3 focus:py-2 focus:text-label focus:text-paper"
      >
        Skip to content
      </a>

      <Header page={route.page} />
      <main
        id="main"
        tabIndex={-1}
        className={cn("quiet-scroll min-h-0 flex-1 outline-none", fill ? "overflow-hidden" : "overflow-y-auto")}
      >
        <WorkspaceGate>
          <Workspace route={route} />
        </WorkspaceGate>
      </main>

      <Toaster />
    </div>
  );
}
