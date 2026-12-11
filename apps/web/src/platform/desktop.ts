/**
 * The desktop app's side of `Shell`. Loaded only inside its window (`main.tsx`), so a browser never
 * downloads it. The Rust side (`apps/desktop/src-tauri`) only starts the plugins used here and brings the
 * window back; everything the app does on this computer is decided in this file.
 */
import { defaultWindowIcon, exit } from "@tauri-apps/api/app";
import { Menu } from "@tauri-apps/api/menu";
import { TrayIcon } from "@tauri-apps/api/tray";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { disable, enable, isEnabled } from "@tauri-apps/plugin-autostart";
import { getCurrent, onOpenUrl } from "@tauri-apps/plugin-deep-link";
import { isPermissionGranted, onAction, requestPermission, sendNotification } from "@tauri-apps/plugin-notification";
import { openUrl } from "@tauri-apps/plugin-opener";
import { navigate } from "../lib/route";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Notification } from "../types";
import { outside, placeOf } from "./links";
import { openNotification } from "./open";
import { installShell, type Shell } from "./shell";

const TRAY = "opsdesk";
/** How many shown notifications are remembered, to open the right thing when one is clicked. */
const REMEMBERED = 50;

/** What the tray says for a number of requests that wait for this person. */
export const trayWords = (waiting: number) =>
  waiting === 0 ? "Opsdesk" : `Opsdesk: ${waiting} ${waiting === 1 ? "request waits" : "requests wait"} for your decision`;

/**
 * How many requests wait for the signed-in person: the header's number. Nothing while another company's
 * data loads, and nothing for someone whose role does not decide.
 */
export function waitingNow(): number {
  const { memberships, companyId } = useSession.getState();
  const membership = memberships.find((m) => m.company.id === companyId);
  const { approvals, workspaceId } = useStore.getState();
  if (!membership || workspaceId !== companyId || !membership.permissions.includes("approvals.decide")) return 0;
  return approvals.filter((approval) => approval.status === "pending").length;
}

/** A failure here is a missing nicety (no badge on Windows, a tray that is not there yet): never the app's. */
const quietly = (work: Promise<unknown>) => void work.catch(() => {});

/** Brings the window back from the tray, from behind other windows or from minimized. */
async function show() {
  const main = getCurrentWindow();
  await main.unminimize();
  await main.show();
  await main.setFocus();
}

async function inFront(): Promise<boolean> {
  const main = getCurrentWindow();
  return (await main.isVisible()) && (await main.isFocused());
}

/**
 * Starts the desktop app's own behaviour and puts its shell in place. Answers with a function that ends it.
 *
 * Each part stands alone: one that fails on some computer (a permission the window was not given, a tray
 * the system does not have) is written to the console and leaves the others working.
 */
export async function startDesktop(): Promise<() => void> {
  const main = getCurrentWindow();
  const ending: (() => void)[] = [];
  const part = async (name: string, start: () => Promise<void>) => {
    try {
      await start();
    } catch (error) {
      console.error(`Opsdesk on this computer, ${name}:`, error);
    }
  };

  // Closing the window leaves Opsdesk in the tray, where it goes on telling. "Quit Opsdesk" ends it.
  // Without a tray there would be no way back, so the window closes as usual when the tray failed.
  let inTray = false;
  await part("the tray", async () => {
    // A page that loaded again would otherwise leave its old icon behind.
    await TrayIcon.removeById(TRAY).catch(() => {});
    const menu = await Menu.new({
      items: [
        { id: "open", text: "Open Opsdesk", action: () => quietly(show()) },
        { item: "Separator" },
        { id: "quit", text: "Quit Opsdesk", action: () => quietly(exit(0)) },
      ],
    });
    const tray = await TrayIcon.new({
      id: TRAY,
      icon: (await defaultWindowIcon()) ?? undefined,
      tooltip: trayWords(0),
      menu,
      showMenuOnLeftClick: false,
      action: (event) => {
        if (event.type === "Click" && event.button === "Left" && event.buttonState === "Up") quietly(show());
      },
    });
    inTray = true;
    ending.push(() => quietly(TrayIcon.removeById(TRAY)));

    let told = -1;
    const count = () => {
      const waiting = waitingNow();
      if (waiting === told) return;
      told = waiting;
      quietly(tray.setTooltip(trayWords(waiting)));
      // Beside the icon in the macOS menu bar, and on the icon in the Dock. Windows has neither.
      quietly(tray.setTitle(waiting ? String(waiting) : null));
      quietly(main.setBadgeCount(waiting || undefined));
    };
    count();
    ending.push(useStore.subscribe(count), useSession.subscribe(count));
  });

  await part("closing the window", async () => {
    if (!inTray) return;
    ending.push(
      await main.onCloseRequested((event) => {
        event.preventDefault();
        quietly(main.hide());
      }),
    );
  });

  // A web view puts a page to sleep some minutes after its window is hidden, and a sleeping page hears no
  // news. macOS is told not to in the window's configuration (`backgroundThrottling`); Windows has no such
  // setting, but leaves a page awake while it holds a lock. This one is held until the app's side ends.
  if ("locks" in navigator) {
    quietly(navigator.locks.request("opsdesk-desktop-awake", () => new Promise<void>((release) => ending.push(release))));
  }

  // A click on a notification opens what it is about. The number is all a notification carries back.
  const shown = new Map<number, Notification>();
  let next = 1;
  await part("a click on a notification", async () => {
    const heard = await onAction((event) => {
      const notification = event.notification ? shown.get(event.notification.id) : undefined;
      quietly(show());
      if (notification) openNotification(notification);
    });
    ending.push(() => quietly(heard.unregister()));
  });

  let asked = false;
  async function allowed(): Promise<boolean> {
    if (await isPermissionGranted()) return true;
    if (asked) return false;
    asked = true; // once per run: a person who said no is not asked at every notification
    return (await requestPermission()) === "granted";
  }

  async function announce(notification: Notification) {
    // In front of the person, the toast says it already.
    if ((await inFront()) || !(await allowed())) return;
    const id = next++;
    shown.set(id, notification);
    if (shown.size > REMEMBERED) shown.delete(shown.keys().next().value as number);
    sendNotification({ id, title: notification.title, body: notification.body });
  }

  // opsdesk:// links: the one the app was started with, and those that arrive while it runs.
  await part("links", async () => {
    const follow = (links: string[] | null) => {
      const place = (links ?? []).map(placeOf).find((found) => found !== null);
      if (!place) return;
      quietly(show());
      navigate(place);
    };
    ending.push(await onOpenUrl(follow));
    follow(await getCurrent());
  });

  // A link to another site opens in the person's browser. The window shows Opsdesk and nothing else.
  const leave = (event: MouseEvent) => {
    const anchor = event.target instanceof Element ? event.target.closest("a") : null;
    const address = anchor && outside(anchor, window.location);
    if (!address) return;
    event.preventDefault();
    quietly(openUrl(address));
  };
  document.addEventListener("click", leave);
  ending.push(() => document.removeEventListener("click", leave));

  // One after the other: in the order they came, and the person is asked only once.
  let line: Promise<unknown> = Promise.resolve();

  const desktop: Shell = {
    desktop: true,
    announce: (notification) => {
      line = line.then(() => announce(notification)).catch(() => {});
    },
    open: (url) => openUrl(url),
    startAtLogin: {
      on: isEnabled,
      set: async (on) => {
        await (on ? enable() : disable());
        return isEnabled();
      },
    },
    notices: {
      on: isPermissionGranted,
      set: async () => {
        // Only the person can switch it off again, in the computer's own settings.
        if (!(await isPermissionGranted())) await requestPermission();
        return isPermissionGranted();
      },
    },
  };
  ending.push(installShell(desktop));

  return () => {
    for (const end of ending.reverse()) end();
  };
}
