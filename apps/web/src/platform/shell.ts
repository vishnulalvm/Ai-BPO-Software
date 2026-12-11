import { isTauri } from "@tauri-apps/api/core";
import { useSyncExternalStore } from "react";
import type { Notification } from "../types";

/** A setting of the desktop app on this computer. */
export interface ComputerSwitch {
  on(): Promise<boolean>;
  /** Answers with how it stands afterwards. */
  set(on: boolean): Promise<boolean>;
}

/**
 * What the app asks of the thing it runs in: a browser tab, or the window of the desktop app
 * (`apps/desktop`). The screens are the same in both. The desktop app's side is `desktop.ts`, loaded
 * only there.
 */
export interface Shell {
  /** The desktop app. Its window can be closed while the app runs on, so it stays connected when hidden. */
  readonly desktop: boolean;
  /** Says a notification outside the window as well. A browser tab has the toast and the bell. */
  announce(notification: Notification): void;
  /** Opens an address that is not the app's own: a file, a link in an answer. */
  open(url: string): Promise<void>;
  /** "Open Opsdesk when I sign in to this computer". Null where there is no such thing. */
  readonly startAtLogin: ComputerSwitch | null;
  /** Whether this computer lets Opsdesk show notifications; `set(true)` asks the person. */
  readonly notices: ComputerSwitch | null;
}

const browser: Shell = {
  desktop: false,
  announce: () => {},
  open: async (url) => {
    window.open(url, "_blank", "noopener");
  },
  startAtLogin: null,
  notices: null,
};

let current: Shell = browser;
const watching = new Set<() => void>();

function put(next: Shell) {
  current = next;
  for (const changed of watching) changed();
}

function watch(changed: () => void) {
  watching.add(changed);
  return () => void watching.delete(changed);
}

/** The shell the app runs in. Read it when it is needed: the desktop app's is put in shortly after the start. */
export const shell = (): Shell => current;

/** The same for a screen, which is drawn again when the desktop app's shell is in place. */
export const useShell = (): Shell => useSyncExternalStore(watch, shell);

/** Puts another shell in place. Answers with a function that puts the one before back. */
export function installShell(next: Shell): () => void {
  const before = current;
  put(next);
  return () => put(before);
}

/** True in the desktop app's window, from the first line on (before its shell is loaded). */
export const inDesktopApp = () => isTauri();
