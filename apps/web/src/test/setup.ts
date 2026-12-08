import "@testing-library/jest-dom/vitest";
import { afterEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import { setApiCompany } from "../lib/api";
import { useSession } from "../store/useSession";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  // Back to demo mode: no user, every control available.
  useSession.setState(useSession.getInitialState(), true);
  setApiCompany(null);
});
