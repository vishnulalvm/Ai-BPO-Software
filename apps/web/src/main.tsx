import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import { Component, StrictMode, type ErrorInfo, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "@xyflow/react/dist/style.css";
import App from "./App";
import { AuthGate } from "./auth/AuthGate";
import "./index.css";

/** Last-resort error screen. Offers the one fix that always works in a local-state prototype. */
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
          <h1 className="text-heading">The prototype hit an error</h1>
          <p className="mt-2 text-body text-ink-2">
            We couldn't draw this screen. Saved demo data in this browser may be out of date. Clear it and reload to start from a clean
            copy.
          </p>
          <p className="mono mt-3 rounded-md bg-paper px-3 py-2 text-caption text-ink-2">{this.state.error.message}</p>
          <div className="mt-5 flex gap-2">
            <button
              type="button"
              className="h-9 rounded-md bg-accent px-3.5 text-label text-white hover:bg-accent-strong"
              onClick={() => {
                try {
                  window.localStorage.removeItem("opsdesk-demo-v1");
                } catch {
                  // Ignore blocked storage and reload anyway.
                }
                window.location.hash = "";
                window.location.reload();
              }}
            >
              Clear demo data and reload
            </button>
            <button
              type="button"
              className="h-9 rounded-md border border-line-2 bg-surface px-3.5 text-label hover:bg-paper"
              onClick={() => window.location.reload()}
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
      <AuthGate>
        <App />
      </AuthGate>
    </ErrorBoundary>
  </StrictMode>,
);
