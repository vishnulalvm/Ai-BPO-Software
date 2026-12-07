import { useEffect, useState } from "react";
import { ConfirmDialog } from "./components/Common";
import { HandoffModal } from "./components/HandoffModal";
import { Header } from "./components/Header";
import { TaskDetailDrawer } from "./components/TaskDetailDrawer";
import { Toaster } from "./components/ui/Toaster";
import { cn } from "./lib/format";
import { navigate, useRoute, type PageId } from "./lib/route";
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

export default function App() {
  const route = useRoute();
  const resetDemo = useStore((s) => s.resetDemo);
  const [confirmReset, setConfirmReset] = useState(false);

  // The prototype's scheduler: hand out any repeating task whose time has come.
  const runDueSchedules = useStore((s) => s.runDueSchedules);
  useEffect(() => {
    runDueSchedules();
    const timer = window.setInterval(runDueSchedules, 30_000);
    return () => window.clearInterval(timer);
  }, [runDueSchedules]);

  // Agents working on handed-off tasks, one step every few seconds.
  const advanceRelays = useStore((s) => s.advanceRelays);
  useEffect(() => {
    const timer = window.setInterval(advanceRelays, 1500);
    return () => window.clearInterval(timer);
  }, [advanceRelays]);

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
        {route.page === "chat" && <ChatPage chatId={route.param} />}
        {route.page === "board" && <Board key={route.query.get("filter") ?? "all"} initialFilter={route.query.get("filter")} />}
        {route.page === "agents" &&
          (route.param ? <AgentBuilder key={route.param} agentId={route.param === "new" ? undefined : route.param} /> : <Agents />)}
        {route.page === "settings" && <Settings section={route.query.get("section")} onReset={() => setConfirmReset(true)} />}
      </main>

      <TaskDetailDrawer />
      <HandoffModal />
      {confirmReset && (
        <ConfirmDialog
          danger
          title="Reset the demo data?"
          body="This restores the original agents, tasks, approvals and settings. Any changes you made in this browser are lost."
          confirmLabel="Reset demo data"
          onClose={() => setConfirmReset(false)}
          onConfirm={() => {
            resetDemo();
            navigate("/board");
          }}
        />
      )}
      <Toaster />
    </div>
  );
}
