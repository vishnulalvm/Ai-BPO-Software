import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toNotification, toWorkspace } from "../api/adapt";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, signInAs } from "../test/api";
import { bell, replies, told } from "../test/replies";
import type { Role } from "../lib/permissions";

/**
 * The computer the desktop app runs on, as far as the app sees it: a window, a tray, the notifications it
 * shows, the links it is given. Each Tauri module the shell uses is replaced by a view of this.
 */
const computer = vi.hoisted(() => {
  type Handler<T> = (event: T) => void;
  const start = () => ({
    window: { visible: true, focused: true, minimized: false, badge: undefined as number | undefined },
    closing: [] as Handler<{ preventDefault: () => void }>[],
    tray: null as null | {
      id: string;
      tooltip: string | null;
      title: string | null;
      showMenuOnLeftClick?: boolean;
      action: Handler<Record<string, unknown>>;
      menu: { items: { id?: string; text?: string; item?: string; action?: () => void }[] };
    },
    traysMade: 0,
    exited: null as number | null,
    allowed: false,
    answer: "granted" as "granted" | "denied",
    asked: 0,
    sent: [] as { id?: number; title: string; body?: string }[],
    clicked: [] as Handler<{ actionId: string; inputValue: null; notification: { id: number } | null }>[],
    startedWith: null as string[] | null,
    linked: [] as Handler<string[]>[],
    startsAtLogin: false,
    opened: [] as string[],
  });
  return { now: start(), start };
});

vi.mock("@tauri-apps/api/window", () => ({
  getCurrentWindow: () => ({
    onCloseRequested: async (handler: (typeof computer.now.closing)[number]) => {
      computer.now.closing.push(handler);
      return () => void computer.now.closing.splice(computer.now.closing.indexOf(handler), 1);
    },
    hide: async () => void (computer.now.window.visible = false),
    show: async () => void (computer.now.window.visible = true),
    unminimize: async () => void (computer.now.window.minimized = false),
    setFocus: async () => void (computer.now.window.focused = true),
    isVisible: async () => computer.now.window.visible,
    isFocused: async () => computer.now.window.focused,
    setBadgeCount: async (count?: number) => void (computer.now.window.badge = count),
  }),
}));
vi.mock("@tauri-apps/api/app", () => ({
  defaultWindowIcon: async () => null,
  exit: async (code: number) => void (computer.now.exited = code),
}));
vi.mock("@tauri-apps/api/menu", () => ({ Menu: { new: async (options: unknown) => options } }));
vi.mock("@tauri-apps/api/tray", () => ({
  TrayIcon: {
    removeById: async () => void (computer.now.tray = null),
    new: async (options: NonNullable<typeof computer.now.tray>) => {
      computer.now.traysMade += 1;
      computer.now.tray = { ...options, title: null };
      return {
        setTooltip: async (tooltip: string | null) => void (computer.now.tray!.tooltip = tooltip),
        setTitle: async (title: string | null) => void (computer.now.tray!.title = title),
      };
    },
  },
}));
vi.mock("@tauri-apps/plugin-notification", () => ({
  isPermissionGranted: async () => computer.now.allowed,
  requestPermission: async () => {
    computer.now.asked += 1;
    computer.now.allowed = computer.now.answer === "granted";
    return computer.now.answer;
  },
  sendNotification: (options: (typeof computer.now.sent)[number]) => void computer.now.sent.push(options),
  onAction: async (handler: (typeof computer.now.clicked)[number]) => {
    computer.now.clicked.push(handler);
    return { unregister: async () => void computer.now.clicked.splice(computer.now.clicked.indexOf(handler), 1) };
  },
}));
vi.mock("@tauri-apps/plugin-deep-link", () => ({
  getCurrent: async () => computer.now.startedWith,
  onOpenUrl: async (handler: (typeof computer.now.linked)[number]) => {
    computer.now.linked.push(handler);
    return () => void computer.now.linked.splice(computer.now.linked.indexOf(handler), 1);
  },
}));
vi.mock("@tauri-apps/plugin-autostart", () => ({
  isEnabled: async () => computer.now.startsAtLogin,
  enable: async () => void (computer.now.startsAtLogin = true),
  disable: async () => void (computer.now.startsAtLogin = false),
}));
vi.mock("@tauri-apps/plugin-opener", () => ({ openUrl: async (url: string) => void computer.now.opened.push(url) }));

const { startDesktop, trayWords } = await import("./desktop");
const { shell } = await import("./shell");

const TOLD = [
  told("n-failed", {
    kind: "task_failed",
    tone: "failure",
    title: "Accounts Agent could not finish “Reconcile the bank”",
    taskId: "task-7",
  }),
  told("n-gmail", { kind: "integration_attention", title: "Gmail needs attention", taskId: null, approvalId: null }),
];
const [FAILED, GMAIL] = TOLD.map(toNotification) as [ReturnType<typeof toNotification>, ReturnType<typeof toNotification>];

/** The company loaded, with the seeded request waiting and two lines under the bell. */
function load(role: Role = "owner") {
  const own = signInAs(role);
  useStore.getState().hydrate(own.company.id, toWorkspace({ ...replies(), notifications: bell(TOLD) }, ASHA, own));
  return own;
}

/** Lets the shell's own work, which nobody waits for, come to rest. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

let end = () => {};
beforeEach(() => {
  computer.now = computer.start();
  window.location.hash = "";
});
afterEach(() => {
  end();
  end = () => {};
});

describe("the window", () => {
  it("is hidden when it is closed, and the app runs on", async () => {
    end = await startDesktop();
    let prevented = false;

    for (const closing of computer.now.closing) closing({ preventDefault: () => (prevented = true) });
    await settled();

    expect(prevented).toBe(true);
    expect(computer.now.window.visible).toBe(false);
    expect(computer.now.exited).toBeNull();
  });

  it("is kept awake while it is hidden, by a lock it holds until the desktop side ends", async () => {
    const held: string[] = [];
    const request = (name: string, work: () => Promise<void>) => {
      held.push(name);
      return work().then(() => void held.splice(held.indexOf(name), 1));
    };
    vi.stubGlobal("navigator", { ...navigator, locks: { request } });

    const stop = await startDesktop();
    expect(held).toEqual(["opsdesk-desktop-awake"]);

    stop();
    await settled();
    expect(held).toEqual([]);
  });
});

describe("a computer that refuses something", () => {
  it("keeps the rest working: without a tray the window closes as usual, and notifications and links still come", async () => {
    const said = vi.spyOn(console, "error").mockImplementation(() => {});
    const { TrayIcon } = await import("@tauri-apps/api/tray");
    vi.spyOn(TrayIcon, "new").mockRejectedValueOnce(new Error("tray.new not allowed"));
    Object.assign(computer.now, { allowed: true, startedWith: ["opsdesk://board"] });

    end = await startDesktop();
    await settled();
    computer.now.window.focused = false; // the link brought the window forward; the person then looks elsewhere
    shell().announce(FAILED);
    await settled();

    expect(said).toHaveBeenCalledWith("Opsdesk on this computer, the tray:", expect.any(Error));
    expect(computer.now.tray).toBeNull();
    // Nothing would bring a hidden window back, so closing is left to the system.
    expect(computer.now.closing).toEqual([]);
    expect(computer.now.sent.map((sent) => sent.title)).toEqual([FAILED.title]);
    expect(window.location.hash).toBe("#/board");
    expect(shell().desktop).toBe(true);
  });
});

describe("the tray", () => {
  it("says how many requests wait for the person, and follows the count", async () => {
    load();
    end = await startDesktop();
    await settled();

    expect(computer.now.tray).toMatchObject({ id: "opsdesk", tooltip: "Opsdesk: 1 request waits for your decision", title: "1" });
    expect(computer.now.window.badge).toBe(1);

    useStore.setState({ approvals: [] });
    await settled();

    expect(computer.now.tray).toMatchObject({ tooltip: "Opsdesk", title: null });
    expect(computer.now.window.badge).toBeUndefined();
    expect(trayWords(3)).toBe("Opsdesk: 3 requests wait for your decision");
  });

  it("counts nothing for someone who does not decide, or while another company loads", async () => {
    load("viewer");
    end = await startDesktop();
    await settled();
    expect(computer.now.tray?.tooltip).toBe("Opsdesk");

    load("owner");
    await settled();
    expect(computer.now.tray?.title).toBe("1");
    useStore.setState({ workspaceId: "company-other" });
    await settled();
    expect(computer.now.tray?.title).toBeNull();
  });

  it("brings the window back on a click, and its menu opens or ends Opsdesk", async () => {
    end = await startDesktop();
    const tray = computer.now.tray!;
    expect(tray.showMenuOnLeftClick).toBe(false);
    expect(tray.menu.items.map((item) => item.text ?? item.item)).toEqual(["Open Opsdesk", "Separator", "Quit Opsdesk"]);

    Object.assign(computer.now.window, { visible: false, focused: false, minimized: true });
    tray.action({ type: "Click", button: "Left", buttonState: "Down" });
    await settled();
    expect(computer.now.window.visible).toBe(false);
    tray.action({ type: "Click", button: "Left", buttonState: "Up" });
    await settled();
    expect(computer.now.window).toMatchObject({ visible: true, focused: true, minimized: false });

    computer.now.window.visible = false;
    tray.menu.items[0]?.action?.();
    await settled();
    expect(computer.now.window.visible).toBe(true);

    tray.menu.items[2]?.action?.();
    await settled();
    expect(computer.now.exited).toBe(0);
  });

  it("is one icon, also when the page loaded again and left its old one behind", async () => {
    computer.now.tray = { id: "opsdesk", tooltip: "Opsdesk", title: "4", action: () => {}, menu: { items: [] } };

    end = await startDesktop();

    expect(computer.now.traysMade).toBe(1);
    expect(computer.now.tray).toMatchObject({ title: null });
  });
});

describe("a notification on the computer", () => {
  it("is shown when the window is closed or behind others, and not when the person looks at it", async () => {
    computer.now.allowed = true;
    end = await startDesktop();

    shell().announce(FAILED);
    await settled();
    expect(computer.now.sent).toEqual([]);

    computer.now.window.focused = false;
    shell().announce(FAILED);
    computer.now.window.visible = false;
    shell().announce(GMAIL);
    await settled();

    expect(computer.now.sent.map((sent) => sent.title)).toEqual([FAILED.title, GMAIL.title]);
    expect(computer.now.sent[0]?.body).toBe(FAILED.body);
  });

  it("asks the person once whether it may, and stays quiet after a no", async () => {
    computer.now.answer = "denied";
    computer.now.window.focused = false;
    end = await startDesktop();

    shell().announce(FAILED);
    await settled();
    shell().announce(GMAIL);
    await settled();

    expect(computer.now.asked).toBe(1);
    expect(computer.now.sent).toEqual([]);
  });

  it("opens what it is about when it is clicked: the window comes back, with the task, and the line is read", async () => {
    load();
    const calls = mockApi({ "POST /notifications/read": { body: { unread: 0 } } });
    computer.now.allowed = true;
    Object.assign(computer.now.window, { visible: false, focused: false });
    end = await startDesktop();
    shell().announce(GMAIL);
    shell().announce(FAILED);
    await settled();

    const shown = computer.now.sent.find((sent) => sent.title === FAILED.title);
    for (const clicked of computer.now.clicked) clicked({ actionId: "tap", inputValue: null, notification: { id: shown!.id! } });
    await settled();

    expect(computer.now.window).toMatchObject({ visible: true, focused: true });
    expect(useStore.getState().drawerTaskId).toBe("task-7");
    expect(calls.find((call) => call.path === "/notifications/read")?.body).toEqual({ ids: ["n-failed"] });
  });

  it("leads to the settings page when it is not about a task, and only brings the window back when it is not known", async () => {
    load();
    mockApi({ "POST /notifications/read": { body: { unread: 0 } } });
    computer.now.allowed = true;
    computer.now.window.focused = false;
    end = await startDesktop();
    shell().announce(GMAIL);
    await settled();

    for (const clicked of computer.now.clicked)
      clicked({ actionId: "tap", inputValue: null, notification: { id: computer.now.sent[0]!.id! } });
    await settled();
    expect(window.location.hash).toBe("#/settings?section=integrations");

    window.location.hash = "#/chat";
    computer.now.window.visible = false;
    for (const clicked of computer.now.clicked) clicked({ actionId: "tap", inputValue: null, notification: null });
    await settled();
    expect(computer.now.window.visible).toBe(true);
    expect(window.location.hash).toBe("#/chat");
  });
});

describe("an opsdesk:// link", () => {
  it("opens its place in the app, when the app is started with it and when it comes later", async () => {
    computer.now.startedWith = ["opsdesk://task/t-9?company=c-1"];
    end = await startDesktop();
    expect(window.location.hash).toBe("#/board?company=c-1&task=t-9");

    computer.now.window.visible = false;
    for (const linked of computer.now.linked) linked(["opsdesk://settings?section=notifications"]);
    await settled();

    expect(window.location.hash).toBe("#/settings?section=notifications");
    expect(computer.now.window.visible).toBe(true);
  });

  it("is ignored when it is not one of ours", async () => {
    end = await startDesktop();
    window.location.hash = "#/board";
    computer.now.window.visible = false;

    for (const linked of computer.now.linked) linked(["opsdesk://billing", "https://example.com"]);
    await settled();

    expect(window.location.hash).toBe("#/board");
    expect(computer.now.window.visible).toBe(false);
  });
});

describe("what is not Opsdesk", () => {
  it("opens in the person's browser: a link to another site, and a file", async () => {
    end = await startDesktop();
    document.body.innerHTML = `<a id="out" href="https://example.com/prices"><b>Prices</b></a><a id="in" href="#/board">Board</a>`;

    const out = new MouseEvent("click", { bubbles: true, cancelable: true });
    document.querySelector("#out b")!.dispatchEvent(out);
    const inside = new MouseEvent("click", { bubbles: true, cancelable: true });
    document.querySelector("#in")!.dispatchEvent(inside);
    await shell().open("https://files.example.com/invoice.pdf");

    expect(out.defaultPrevented).toBe(true);
    expect(inside.defaultPrevented).toBe(false);
    expect(computer.now.opened).toEqual(["https://example.com/prices", "https://files.example.com/invoice.pdf"]);
    document.body.innerHTML = "";
  });
});

describe("on this computer", () => {
  it("starts Opsdesk when the person signs in, when they say so", async () => {
    end = await startDesktop();
    const { startAtLogin } = shell();

    expect(await startAtLogin!.on()).toBe(false);
    expect(await startAtLogin!.set(true)).toBe(true);
    expect(computer.now.startsAtLogin).toBe(true);
    expect(await startAtLogin!.set(false)).toBe(false);
  });

  it("asks for notifications when the person wants them, and says how it stands", async () => {
    computer.now.answer = "denied";
    end = await startDesktop();
    const { notices } = shell();

    expect(await notices!.on()).toBe(false);
    expect(await notices!.set(true)).toBe(false);
    computer.now.answer = "granted";
    expect(await notices!.set(true)).toBe(true);
    expect(computer.now.asked).toBe(2);
  });

  it("is a browser tab again when the desktop side ends", async () => {
    const stop = await startDesktop();
    expect(shell().desktop).toBe(true);

    stop();
    await settled();

    expect(shell()).toMatchObject({ desktop: false, startAtLogin: null, notices: null });
    expect(computer.now.tray).toBeNull();
    expect(computer.now.closing).toEqual([]);
    expect(computer.now.linked).toEqual([]);
  });
});
