import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import App from "../App";
import { toNotification, toWorkspace } from "../api/adapt";
import { followCompany } from "../api/live";
import { Header } from "../components/Header";
import { TaskDetailDrawer } from "../components/TaskDetailDrawer";
import type { Schemas } from "../lib/api";
import { hourLabel, pageFor, unreadWords } from "../lib/notifications";
import type { Role } from "../lib/permissions";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { ASHA, eventStream, membership, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { onDesktop } from "../test/shell";
import { APPROVAL, PREFERENCES, SETTINGS, TASK, TASK_DETAIL, bell, replies, told, workspaceRoutes } from "../test/replies";
import { Settings } from "./Settings";

type Told = Schemas["NotificationOut"];

const state = () => useStore.getState();
const titles = () => state().notifications.map((n) => n.title);

const REQUEST = told("n-request", { createdAt: "2026-12-08T06:00:00Z" });
const FAILED = told("n-failed", {
  kind: "task_failed",
  tone: "failure",
  title: "Accounts Agent could not finish “Reconcile the bank”",
  body: "Tally did not answer.",
  taskId: "task-old",
  approvalId: null,
  createdAt: "2026-12-08T05:00:00Z",
});
const GMAIL_STOPPED = told("n-gmail", {
  kind: "integration_attention",
  title: "Gmail needs attention",
  body: "Gmail needs to be connected again.",
  taskId: null,
  approvalId: null,
  integrationId: "int-gmail",
  createdAt: "2026-12-08T04:00:00Z",
  readAt: "2026-12-08T04:30:00Z",
});

/** The company loaded, with these under the bell. */
function load(items: Told[] = [REQUEST, FAILED, GMAIL_STOPPED], role: Role = "owner", older: string | null = null) {
  const own = signInAs(role);
  state().hydrate(own.company.id, toWorkspace({ ...replies(), notifications: bell(items, older) }, ASHA, own));
  return own;
}

const theBell = () => screen.getByRole("button", { name: /^Notifications,/ });
const panel = () => screen.getByRole("dialog", { name: "Notifications" });
const lines = () =>
  within(panel())
    .getAllByRole("listitem")
    .map((line) => line.textContent);

beforeEach(() => {
  window.location.hash = "";
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("the words", () => {
  it("names the bell by what is not read, an hour as a clock does, and the page a line leads to", () => {
    expect(unreadWords(0)).toBe("all read");
    expect(unreadWords(3)).toBe("3 not read");
    expect(unreadWords(250)).toBe("99+ not read");
    expect([0, 9, 12, 18].map(hourLabel)).toEqual(["12:00 AM", "9:00 AM", "12:00 PM", "6:00 PM"]);
    expect(pageFor({ kind: "integration_attention" })).toBe("/settings?section=integrations");
    expect(pageFor({ kind: "usage" })).toBe("/settings?section=billing");
    expect(pageFor({ kind: "step" })).toBeNull();
  });
});

describe("the bell", () => {
  it("counts what is not read and lists what the person was told, the newest first", async () => {
    load();
    renderWithQueries(<Header page="board" />);

    expect(theBell()).toHaveAccessibleName("Notifications, 2 not read");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await userEvent.click(theBell());

    expect(lines()).toEqual([
      expect.stringMatching(/^Accounts Agent asks for approval: “Pay Sharma Traders”Pay Sharma Traders\. The amount.*Not read$/),
      expect.stringMatching(/^Accounts Agent could not finish “Reconcile the bank”Tally did not answer\..*Not read$/),
      expect.stringMatching(/^Gmail needs attentionGmail needs to be connected again\.(?!.*Not read)/),
    ]);
    expect(within(panel()).getByRole("link", { name: "Choose what you are told" })).toHaveAttribute(
      "href",
      "#/settings?section=notifications",
    );

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("says so when there is nothing, and has nothing to mark", async () => {
    load([]);
    renderWithQueries(<Header page="board" />);

    expect(theBell()).toHaveAccessibleName("Notifications, all read");
    await userEvent.click(theBell());

    expect(within(panel()).getByText("Nothing yet")).toBeInTheDocument();
    expect(within(panel()).getByRole("button", { name: "Mark all as read" })).toBeDisabled();
  });

  it("opens the task a line is about and marks the line as read", async () => {
    load();
    const calls = mockApi({ "POST /notifications/read": { body: { unread: 1 } } });
    renderWithQueries(
      <>
        <Header page="chat" />
        <TaskDetailDrawer />
      </>,
    );

    await userEvent.click(theBell());
    await userEvent.click(within(panel()).getByRole("button", { name: /asks for approval/ }));

    expect(screen.queryByRole("dialog", { name: "Notifications" })).not.toBeInTheDocument();
    expect(state().drawerTaskId).toBe(TASK.id);
    expect(await screen.findByRole("dialog", { name: new RegExp(TASK.title) })).toBeInTheDocument();
    await waitFor(() => expect(theBell()).toHaveAccessibleName("Notifications, 1 not read"));
    expect(calls.find((call) => call.path === "/notifications/read")?.body).toEqual({ ids: ["n-request"] });
    expect(state().notifications.find((n) => n.id === "n-request")?.readAt).toBeTruthy();
  });

  it("fetches a task that finished long ago, and says so when it is not there", async () => {
    load();
    const old = { ...TASK_DETAIL, id: "task-old", ref: "ACC-12", title: "Reconcile the bank", status: "failed" as const };
    let there = true;
    mockApi({
      "POST /notifications/read": { body: { unread: 1 } },
      "GET /tasks/task-old": () => (there ? { body: old } : problem(404, "not-found", "We couldn't find that.")),
      "GET /approvals": { body: { items: [], nextCursor: null } },
    });
    const { unmount } = renderWithQueries(
      <>
        <Header page="chat" />
        <TaskDetailDrawer />
      </>,
    );

    await userEvent.click(theBell());
    await userEvent.click(within(panel()).getByRole("button", { name: /could not finish/ }));

    expect(await screen.findByRole("dialog", { name: /Reconcile the bank/ })).toBeInTheDocument();
    unmount();

    // The same line in a company where the task is gone.
    load();
    there = false;
    renderWithQueries(
      <>
        <Header page="chat" />
        <TaskDetailDrawer />
      </>,
    );
    await userEvent.click(theBell());
    await userEvent.click(within(panel()).getByRole("button", { name: /could not finish/ }));

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("We couldn't find that task. It may belong to another company."));
    expect(state().drawerTaskId).toBeNull();
  });

  it("leads to the settings page for news that is not about a task", async () => {
    load();
    mockApi({ "POST /notifications/read": { body: { unread: 2 } } });
    renderWithQueries(<Header page="board" />);

    await userEvent.click(theBell());
    await userEvent.click(within(panel()).getByRole("button", { name: /Gmail needs attention/ }));

    expect(window.location.hash).toBe("#/settings?section=integrations");
  });

  it("marks everything as read at once, and puts it back when the server refuses", async () => {
    load();
    let refuse = false;
    const calls = mockApi({
      "POST /notifications/read": () =>
        refuse ? problem(503, "unavailable", "Opsdesk is busy. Try again in a moment.") : { body: { unread: 0 } },
      "GET /notifications": { body: bell([REQUEST, FAILED, GMAIL_STOPPED]) },
    });
    renderWithQueries(<Header page="board" />);
    await userEvent.click(theBell());

    await userEvent.click(within(panel()).getByRole("button", { name: "Mark all as read" }));

    await waitFor(() => expect(calls.some((call) => call.path === "/notifications/read")).toBe(true));
    expect(calls.find((call) => call.path === "/notifications/read")?.body).toEqual({ ids: null });
    expect(theBell()).toHaveAccessibleName("Notifications, all read");
    expect(state().notifications.every((n) => n.readAt)).toBe(true);

    act(() => load());
    refuse = true;
    await userEvent.click(within(panel()).getByRole("button", { name: "Mark all as read" }));

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("Opsdesk is busy. Try again in a moment."));
    await waitFor(() => expect(theBell()).toHaveAccessibleName("Notifications, 2 not read"));
  });

  it("shows older ones when asked, and keeps them when the newest are read again", async () => {
    load([REQUEST, FAILED], "owner", "page-2");
    const calls = mockApi({
      "GET /notifications": (call) => ({
        body: call.query.get("cursor") === "page-2" ? { ...bell([GMAIL_STOPPED]), unread: 2 } : bell([]),
      }),
    });
    renderWithQueries(<Header page="board" />);
    await userEvent.click(theBell());
    expect(lines()).toHaveLength(3); // two, and the button

    await userEvent.click(within(panel()).getByRole("button", { name: "Show older" }));

    await waitFor(() => expect(titles()).toEqual([REQUEST.title, FAILED.title, GMAIL_STOPPED.title]));
    expect(within(panel()).queryByRole("button", { name: "Show older" })).not.toBeInTheDocument();
    expect(calls.at(-1)?.query.get("limit")).toBe("30");

    // Something new arrives: the newest page is read again, and what was loaded below it stays.
    const fresh = told("n-new", { title: "Still waiting for approval: “Pay Sharma Traders”", createdAt: "2026-12-08T07:00:00Z" });
    act(() => state().receiveNotifications({ items: [fresh, REQUEST, FAILED].map(toNotification), older: "page-2", unread: 3 }));

    expect(titles()).toEqual([fresh.title, REQUEST.title, FAILED.title, GMAIL_STOPPED.title]);
    expect(state().olderNotifications).toBeNull();
  });

  it("is not shown while another company's data loads", () => {
    load();
    useSession.setState({
      memberships: [membership("owner"), membership("owner", "Acme Foods", "company-acme")],
      companyId: "company-acme",
    });

    renderWithQueries(<Header page="board" />);

    expect(screen.queryByRole("button", { name: /^Notifications,/ })).not.toBeInTheDocument();
  });
});

describe("what arrives while the page is open", () => {
  let stop = () => {};
  afterEach(() => stop());

  it("comes under the bell and is said once", async () => {
    load([FAILED]);
    const stream = eventStream();
    let list = bell([FAILED]);
    const calls = mockApi({ "GET /stream": stream.reply, "GET /notifications": () => ({ body: list }) });
    stop = followCompany(0);
    await waitFor(() => expect(state().live).toBe("live"));

    list = bell([REQUEST, FAILED]);
    stream.send("notification.created", { id: REQUEST.id });

    await waitFor(() => expect(titles()).toEqual([REQUEST.title, FAILED.title]));
    expect(state().unread).toBe(2);
    expect(state().toasts.map((toast) => [toast.message, toast.tone])).toEqual([[REQUEST.title, "warning"]]);

    // The event comes again (the stream was opened again): it is under the bell already.
    stream.send("notification.created", { id: REQUEST.id });
    await waitFor(() => expect(calls.filter((call) => call.path === "/notifications")).toHaveLength(2));
    expect(state().toasts).toHaveLength(1);
  });

  it("is also said outside the window by the desktop app, once", async () => {
    const computer = onDesktop();
    load([FAILED]);
    const stream = eventStream();
    let list = bell([FAILED]);
    const calls = mockApi({ "GET /stream": stream.reply, "GET /notifications": () => ({ body: list }) });
    stop = followCompany(0);
    await waitFor(() => expect(state().live).toBe("live"));

    list = bell([REQUEST, FAILED]);
    stream.send("notification.created", { id: REQUEST.id });
    await waitFor(() => expect(computer.announced).toHaveLength(1));
    stream.send("notification.created", { id: REQUEST.id });
    await waitFor(() => expect(calls.filter((call) => call.path === "/notifications")).toHaveLength(2));

    expect(computer.announced).toEqual([toNotification(REQUEST)]);
  });

  it("is read here when it was read in another window, or settled by somebody's decision", async () => {
    load([REQUEST, FAILED]);
    const stream = eventStream();
    const read = "2026-12-08T06:10:00Z";
    mockApi({ "GET /stream": stream.reply, "GET /notifications": { body: bell([{ ...REQUEST, readAt: read }, FAILED]) } });
    stop = followCompany(0);

    stream.send("notification.read", { id: null });

    await waitFor(() => expect(state().unread).toBe(1));
    expect(state().notifications[0]?.readAt).toBe(read);
    expect(state().toasts).toEqual([]);
  });
});

describe("Settings, Notifications", () => {
  type Preferences = Schemas["PreferencesOut"];
  const ADMIN: Preferences = {
    ...PREFERENCES,
    choices: [
      { group: "approvals", app: true, email: true },
      { group: "failures", app: true, email: false },
      { group: "integration_alerts", app: true, email: false },
      { group: "usage", app: true, email: true },
      { group: "daily_digest", app: null, email: false },
    ],
  };

  /** The server keeps what is chosen and answers with all of it, as the API does. */
  function open(role: Role, preferences: Preferences = ADMIN) {
    load([], role);
    let kept = structuredClone(preferences);
    const calls = mockApi({
      "GET /notifications/preferences": () => ({ body: kept }),
      "PUT /notifications/preferences": ({ body }) => {
        const { group, channel, on } = body as Schemas["ChoiceIn"];
        kept = { ...kept, choices: kept.choices.map((choice) => (choice.group === group ? { ...choice, [channel]: on } : choice)) };
        return { body: kept };
      },
      "PATCH /settings": ({ body }) => {
        const { notifications } = body as Schemas["SettingsUpdate"];
        return { body: { ...SETTINGS, version: 2, notifications: { ...SETTINGS.notifications, ...notifications } } };
      },
    });
    renderWithQueries(<Settings section="notifications" />);
    return calls;
  }

  const row = (name: RegExp) => screen.getByRole("row", { name });
  const toggle = (name: string) => screen.getByRole("switch", { name });

  it("shows what the person gets in Opsdesk and by email, and saves a change at once", async () => {
    const calls = open("owner");

    expect(await screen.findByRole("table", { name: "What you are told, in Opsdesk and by email" })).toBeInTheDocument();
    expect(screen.getAllByRole("rowheader").map((cell) => cell.textContent?.split(/(?<=[a-z])(?=[A-Z])/)[0])).toEqual([
      "Approval requests",
      "Stopped tasks",
      "Integration alerts",
      "Usage",
      "Daily summary",
    ]);
    expect(toggle("Stopped tasks, in Opsdesk")).toBeChecked();
    expect(toggle("Stopped tasks, by email")).not.toBeChecked();
    // The day's summary is an email: there is nothing to switch on in Opsdesk.
    expect(within(row(/Daily summary/)).getAllByRole("switch")).toHaveLength(1);
    expect(row(/Daily summary/)).toHaveTextContent("An email after 6:00 PM.");
    expect(row(/Daily summary/)).toHaveTextContent("Email only");
    expect(screen.getByText(/the address you sign in with/)).toHaveTextContent("Email goes to asha@northstar.example");
    expect(screen.queryByText(/cannot send email yet/)).not.toBeInTheDocument();

    await userEvent.click(toggle("Stopped tasks, by email"));
    await userEvent.click(toggle("Approval requests, in Opsdesk"));

    await waitFor(() => expect(calls.filter((call) => call.method === "PUT")).toHaveLength(2));
    expect(calls.filter((call) => call.method === "PUT").map((call) => call.body)).toEqual([
      { group: "failures", channel: "email", on: true },
      { group: "approvals", channel: "app", on: false },
    ]);
    expect(toggle("Stopped tasks, by email")).toBeChecked();
    expect(toggle("Approval requests, in Opsdesk")).not.toBeChecked();
  });

  it("puts a switch back and says why when the change is refused", async () => {
    open("owner");
    await screen.findByRole("table");
    mockApi({ "PUT /notifications/preferences": problem(422, "invalid", "Your role does not get this kind of notification.") });

    await userEvent.click(toggle("Usage, by email"));

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("Your role does not get this kind of notification."));
    expect(toggle("Usage, by email")).toBeChecked();
  });

  it("offers a person only what their role gets, and the company's defaults only to those who may set them", async () => {
    open("operator", { ...PREFERENCES, choices: PREFERENCES.choices.slice(1), emailReady: false });

    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(screen.getAllByRole("rowheader")).toHaveLength(2);
    expect(screen.getByText(/Opsdesk cannot send email yet, so nothing goes out by email/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "For people who have not chosen" })).not.toBeInTheDocument();
    // A person's own choices are theirs to change, whatever their role.
    expect(toggle("Stopped tasks, by email")).toBeEnabled();
    expect(screen.queryByText(/Only admins and owners can change them/)).not.toBeInTheDocument();
  });

  it("lets an admin set what people get by email until they choose", async () => {
    const calls = open("admin");

    expect(await screen.findByRole("heading", { name: "For people who have not chosen" })).toBeInTheDocument();
    const usage = toggle("Usage by email, for people who have not chosen");
    expect(usage).toBeChecked();
    expect(toggle("Daily summary by email, for people who have not chosen")).not.toBeChecked();

    await userEvent.click(usage);

    await waitFor(() => expect(calls.some((call) => call.method === "PATCH")).toBe(true));
    expect(calls.find((call) => call.method === "PATCH")?.body).toMatchObject({
      version: 1,
      notifications: { approvals: true, failures: true, dailyDigest: false, integrationAlerts: true, usage: false },
    });
    await waitFor(() => expect(toggle("Usage by email, for people who have not chosen")).not.toBeChecked());
    // The defaults changed: the person's own choices are read again, because they may follow them.
    await waitFor(() =>
      expect(calls.filter((call) => call.path === "/notifications/preferences" && call.method === "GET")).toHaveLength(2),
    );
  });

  it("has nothing about this computer in a browser", async () => {
    open("owner");

    await screen.findByRole("table", { name: "What you are told, in Opsdesk and by email" });
    expect(screen.queryByRole("heading", { name: "On this computer" })).not.toBeInTheDocument();
  });

  it("lets the desktop app start with the computer, and says whether it may show notifications", async () => {
    const user = userEvent.setup();
    const computer = onDesktop({ noticesAllowed: true });
    open("viewer");

    expect(await screen.findByRole("heading", { name: "On this computer" })).toBeInTheDocument();
    const starts = await screen.findByRole("switch", { name: "Open Opsdesk when I sign in to this computer" });
    await waitFor(() => expect(starts).toBeEnabled());
    expect(starts).not.toBeChecked();
    expect(await screen.findByText("Allowed")).toBeInTheDocument();

    await user.click(starts);

    await waitFor(() => expect(starts).toBeChecked());
    expect(computer.startsAtLogin).toBe(true);
    await user.click(starts);
    await waitFor(() => expect(starts).not.toBeChecked());
    expect(computer.startsAtLogin).toBe(false);
  });

  it("asks the computer for notifications when they are not allowed, and says where to allow them after a no", async () => {
    const user = userEvent.setup();
    const computer = onDesktop({ allows: false });
    open("owner");

    const allow = await screen.findByRole("button", { name: "Allow notifications" });
    await user.click(allow);
    expect(screen.getByText(/allow them for Opsdesk in this computer's notification settings/)).toBeInTheDocument();
    expect(screen.queryByText("Allowed")).not.toBeInTheDocument();

    computer.noticesAllowed = true; // the person switched them on in the computer's settings
    await user.click(allow);

    expect(await screen.findByText("Allowed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Allow notifications" })).not.toBeInTheDocument();
  });

  it("leaves the switch as it was and says so when the computer refuses", async () => {
    const user = userEvent.setup();
    onDesktop({ broken: true });
    open("owner");
    const starts = await screen.findByRole("switch", { name: "Open Opsdesk when I sign in to this computer" });
    await waitFor(() => expect(starts).toBeEnabled());

    await user.click(starts);

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("We couldn't change that on this computer. Try again."));
    expect(starts).not.toBeChecked();
  });

  it("says so when the choices cannot be loaded, and tries again", async () => {
    load([], "manager");
    let down = true;
    mockApi({
      "GET /notifications/preferences": () =>
        down ? problem(503, "unavailable", "Opsdesk is busy. Try again in a moment.") : { body: PREFERENCES },
    });
    renderWithQueries(<Settings section="notifications" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("We couldn't load your choices. Opsdesk is busy. Try again in a moment.");

    down = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("table")).toBeInTheDocument();
  });
});

describe("a link from an email", () => {
  const ACME = membership("manager", "Acme Foods", "company-acme");

  it("opens the task it names and leaves the address clean", async () => {
    signInAs("owner");
    mockApi({ ...workspaceRoutes(), "GET /tasks/task-1": { body: TASK_DETAIL } });
    window.location.hash = `#/board?company=company-northstar&task=${TASK.id}`;

    renderWithQueries(<App />);

    expect(await screen.findByRole("dialog", { name: new RegExp(TASK.title) })).toBeInTheDocument();
    expect(within(screen.getByRole("dialog")).getByText(APPROVAL.reason)).toBeInTheDocument();
    await waitFor(() => expect(window.location.hash).toBe("#/board"));
  });

  it("switches to the company it names first", async () => {
    const own = signInAs("owner");
    useSession.setState({ memberships: [own, ACME], companyId: own.company.id });
    const calls = mockApi({ ...workspaceRoutes(), "GET /tasks/task-1": { body: TASK_DETAIL } });
    window.location.hash = `#/board?filter=approval&company=company-acme&task=${TASK.id}`;

    renderWithQueries(<App />);

    expect(await screen.findByRole("dialog", { name: new RegExp(TASK.title) })).toBeInTheDocument();
    expect(useSession.getState().companyId).toBe("company-acme");
    expect(state().workspaceId).toBe("company-acme");
    await waitFor(() => expect(window.location.hash).toBe("#/board?filter=approval"));
    expect(
      calls
        .filter((call) => call.path === "/tasks/summary")
        .at(-1)
        ?.headers.get("X-Company-ID"),
    ).toBe("company-acme");
  });

  it("says so when the person is not a member of that company, and opens nothing", async () => {
    signInAs("owner");
    mockApi(workspaceRoutes());
    window.location.hash = "#/settings?company=company-elsewhere&section=integrations";

    renderWithQueries(<App />);

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("That link is for a company you are not a member of."));
    expect(state().drawerTaskId).toBeNull();
    await waitFor(() => expect(window.location.hash).toBe("#/settings?section=integrations"));
  });
});
