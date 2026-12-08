import "@testing-library/jest-dom/vitest";
import { afterEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import { setApiCompany } from "../lib/api";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  // Back to the start: nobody signed in, no company loaded.
  useSession.setState(useSession.getInitialState(), true);
  useStore.setState(useStore.getInitialState(), true);
  setApiCompany(null);
});
