import { Suspense, lazy, type ReactNode } from "react";
import { AUTH_ENABLED } from "../lib/auth";
import { LoadingScreen, SessionGate } from "./screens";

const ClerkGate = lazy(() => import("./ClerkGate"));

/** Requires sign-in when it is configured. Without it the API decides who the person is (local development). */
export function AuthGate({ children }: { children: ReactNode }) {
  if (!AUTH_ENABLED) return <SessionGate>{children}</SessionGate>;
  return (
    <Suspense fallback={<LoadingScreen label="Loading…" />}>
      <ClerkGate>{children}</ClerkGate>
    </Suspense>
  );
}
