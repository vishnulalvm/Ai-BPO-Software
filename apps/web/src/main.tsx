import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import { QueryClientProvider } from "@tanstack/react-query";
import { Component, StrictMode, type ErrorInfo, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "@xyflow/react/dist/style.css";
import App from "./App";
import { createQueryClient } from "./api/queryClient";
import { AuthGate } from "./auth/AuthGate";
import "./index.css";
import { inDesktopApp } from "./platform/shell";

try {
  // Earlier builds kept a copy of the demo data in this browser. Nothing reads it now.
  window.localStorage.removeItem("opsdesk-demo-v1");
} catch {
  // Storage is blocked: there is nothing to remove.
}

// In the desktop app's window: its tray, its notifications and its links. The screens do not wait for it.
if (inDesktopApp()) {
  void import("./platform/desktop").then((desktop) => desktop.startDesktop()).catch((error: unknown) => console.error(error));
}

const queryClient = createQueryClient();

/** Last-resort error screen for a fault in the app itself. Data comes from the server, so a reload starts clean. */
class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="flex min-h-dvh items-center justify-center bg-paper p-6">
        <div className="w-full max-w-md rounded-lg border border-line bg-surface p-6">
          <h1 className="text-heading">We couldn't show this screen</h1>
          <p className="mt-2 text-body text-ink-2">
            Something in the app failed. Reload to try again. If it keeps happening, send the line below to the person who looks after
            Opsdesk for you.
          </p>
          <p className="mono mt-3 rounded-md bg-paper px-3 py-2 text-caption text-ink-2">{this.state.error.message}</p>
          <div className="mt-5 flex gap-2">
            <button
              type="button"
              className="h-9 rounded-md bg-accent px-3.5 text-label text-white hover:bg-accent-strong"
              onClick={() => {
                window.location.hash = "";
                window.location.reload();
              }}
            >
              Reload
            </button>
          </div>
        </div>
      </div>
    );
  }
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

createRoot(root).render(
  <StrictMode>
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <AuthGate>
          <App />
        </AuthGate>
      </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
);
