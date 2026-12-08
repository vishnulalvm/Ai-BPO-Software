import { Suspense, lazy, type ReactNode } from "react";
import { AUTH_ENABLED } from "../lib/auth";
import { LoadingScreen } from "./screens";

const ClerkGate = lazy(() => import("./ClerkGate"));

/** Requires sign-in when it is configured. In demo mode the app renders straight away. */
export function AuthGate({ children }: { children: ReactNode }) {
  if (!AUTH_ENABLED) return children;
  return (
    <Suspense fallback={<LoadingScreen label="Loading…" />}>
      <ClerkGate>{children}</ClerkGate>
    </Suspense>
  );
}
