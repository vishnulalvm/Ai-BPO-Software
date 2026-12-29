import { lazy, Suspense, useEffect, type ComponentType } from "react";
import { WorkspaceGate } from "./api/WorkspaceGate";
import { AgentChatDrawer, AssistantChatDrawer } from "./components/AgentChatDrawer";
import { EngineNotice } from "./components/EngineNotice";
import { UsageNotice } from "./components/UsageNotice";
import { HandoffModal } from "./components/HandoffModal";
import { Header } from "./components/Header";
import { ServerSignIn } from "./components/ServerSignIn";
import { TaskDetailDrawer } from "./components/TaskDetailDrawer";
import { Toaster } from "./components/ui/Toaster";
import { firstTime, rememberEntrances } from "./lib/entrance";
import { cn } from "./lib/format";
import { href, SERVER_SIGN_IN, TEAM, useRoute, type PageId, type Route } from "./lib/route";
import { AgentBuilder } from "./pages/AgentBuilder";
import { Agents } from "./pages/Agents";
import { Flows } from "./pages/Flows";
import { Hierarchy } from "./pages/Hierarchy";
import { Board } from "./pages/Board";
import { ChatPage } from "./pages/Chat";
import { Settings } from "./pages/Settings";
import { TeamPlanPage } from "./pages/TeamPlan";
import { useSession } from "./store/useSession";
import { useStore } from "./store/useStore";
import type { Attachment } from "./types";

const TITLES: Record<PageId, string> = {
  chat: "Chat",
  board: "Board",
  agents: "Agents",
  settings: "Settings",
};

/**
 * A link from an email names its company, and often a task: `#/board?company=…&task=…`. The company is
 * switched to before its data loads; the task opens once it has. Then both leave the address, so that closing
 * the task or reloading the page does not open it again.
 */
function useLinkedCompany(route: Route) {
  const linked = route.query.get("company");
  const member = useSession((s) => s.memberships.some((m) => m.company.id === linked));
  const current = useSession((s) => s.companyId);
  const switchCompany = useSession((s) => s.switchCompany);
  useEffect(() => {
    if (linked && member && linked !== current) switchCompany(linked);
  }, [linked, member, current, switchCompany]);
}

/** Runs inside the gate: the company on screen is loaded. */
function useLinkedTask(route: Route) {
  const company = route.query.get("company");
  const task = route.query.get("task");
  const loaded = useStore((s) => s.workspaceId);
  const member = useSession((s) => s.memberships.some((m) => m.company.id === company));
  const openTask = useStore((s) => s.openTask);
  const toast = useStore((s) => s.toast);
  useEffect(() => {
    if (!company && !task) return;
    // The link's company is being switched to: this runs again when it has loaded.
    if (company && company !== loaded && member) return;
    if (company && !member) toast("That link is for a company you are not a member of.", "failure");
    else if (task) openTask(task);
    const rest = new URLSearchParams(route.query);
    rest.delete("company");
    rest.delete("task");
    const path = [route.page, route.param].filter(Boolean).join("/");
    const query = rest.toString();
    window.location.replace(href(query ? `/${path}?${query}` : `/${path}`));
  }, [company, task, loaded, member, openTask, toast, route]);
}

/** Shown when the viewer's own code did not arrive: the app was updated, or the connection dropped. */
function ViewerMissing() {
  const toast = useStore((s) => s.toast);
  const closeFile = useStore((s) => s.closeFile);
  useEffect(() => {
    toast("We couldn't open the file. Reload the page and try again.", "failure");
    closeFile();
  }, [toast, closeFile]);
  return null;
}

// Loaded when the first file is opened: most visits open none.
const FileViewer = lazy<ComponentType<{ file: Attachment }>>(() =>
  import("./components/FileViewer").catch(() => ({ default: ViewerMissing })),
);

function OpenedFile() {
  const file = useStore((s) => s.viewing);
  if (!file) return null;
  return (
    <Suspense fallback={null}>
      <FileViewer key={file.id} file={file} />
    </Suspense>
  );
}

/** The screens, shown once the company's data has loaded. */
function Workspace({ route }: { route: Route }) {
  useLinkedTask(route);
  return (
    <>
      {route.page === "chat" && <ChatPage chatId={route.param} toDesigner={route.query.get("to") === "designer"} />}
      {route.page === "board" && (
        <Board
          key={`${route.query.get("filter") ?? "all"} ${route.query.get("flow") ?? ""}`}
          initialFilter={route.query.get("filter")}
          flow={route.query.get("flow")}
        />
      )}
      {route.page === "agents" && route.param === TEAM && <TeamPlanPage key={route.query.get("plan")} planId={route.query.get("plan")} />}
      {route.page === "agents" &&
        route.param !== TEAM &&
        (route.param ? (
          <AgentBuilder
            key={route.param}
            agentId={route.param === "new" ? undefined : route.param}
            settings={route.query.get("settings")}
          />
        ) : route.query.get("view") === "hierarchy" ? (
          <Hierarchy />
        ) : route.query.get("view") === "flows" ? (
          <Flows key={route.query.get("flow") ?? ""} flowId={route.query.get("flow")} />
        ) : (
          <Agents />
        ))}
      {route.page === "settings" &&
        (route.param === SERVER_SIGN_IN ? (
          <ServerSignIn answer={route.query.get("answer") ?? ""} />
        ) : (
          <Settings section={route.query.get("section")} />
        ))}
      <TaskDetailDrawer />
      {/* After the task: opened from one, the chat lies over it. */}
      <AgentChatDrawer />
      <AssistantChatDrawer />
      <HandoffModal />
      {/* Last: a file is opened from any of these, and lies over it. */}
      <OpenedFile />
    </>
  );
}

export default function App() {
  const route = useRoute();
  useLinkedCompany(route);
  useEffect(rememberEntrances, []);

  useEffect(() => {
    document.title = `${TITLES[route.page]} | Opsdesk`;
  }, [route.page]);

  const building = route.page === "agents" && Boolean(route.param) && route.param !== TEAM;
  const charting = route.page === "agents" && !route.param && route.query.get("view") === "hierarchy";
  const fill = route.page === "chat" || route.page === "board" || building || charting;

  return (
    <div className="relative flex h-dvh flex-col overflow-hidden bg-surface">
      {route.page === "chat" && (
        // The chat's soft light starts at the very top, behind the header, which is see-through there.
        <div
          aria-hidden="true"
          data-entering={firstTime("chat:light")}
          className="pointer-events-none absolute inset-x-0 top-0 h-[70vh] entering:animate-fade-in"
          style={{
            background: "radial-gradient(65% 60% at 55% 0%, rgb(47 107 237 / 0.09), rgb(161 73 214 / 0.05) 45%, transparent 75%)",
          }}
        />
      )}
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:start-3 focus:top-3 focus:z-(--z-tooltip) focus:rounded-md focus:bg-ink focus:px-3 focus:py-2 focus:text-label focus:text-paper"
      >
        Skip to content
      </a>

      <Header page={route.page} />
      <EngineNotice />
      <UsageNotice />
      <main
        id="main"
        tabIndex={-1}
        className={cn("quiet-scroll relative min-h-0 flex-1 outline-none", fill ? "overflow-hidden" : "overflow-y-auto")}
      >
        <WorkspaceGate>
          <Workspace route={route} />
        </WorkspaceGate>
      </main>

      <Toaster />
    </div>
  );
}
