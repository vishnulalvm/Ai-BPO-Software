/**
 * Live updates: what changes elsewhere (another person, another window, the server) shows up without a reload.
 *
 * The event stream says what changed, by id. Each kind of event has one answer here: read that thing again
 * through its normal endpoint and hand it to the store. So an event can arrive twice, late or in a burst and
 * the result is the same, and nothing is shown that the person could not read anyway.
 */
import { ApiError, type Schemas } from "../lib/api";
import { shell } from "../platform/shell";
import { useSession } from "../store/useSession";
import { saving, savesSettled, useStore } from "../store/useStore";
import {
  toActivity,
  toAgents,
  toApproval,
  toChat,
  toChatMessages,
  toCompany,
  toFlow,
  toIntegration,
  toNotification,
  toOffice,
  toProvider,
  toSchedule,
  toSettings,
  toTaskDetail,
  toUsage,
} from "./adapt";
import { followStream, type StreamStatus } from "./stream";
import {
  fetchAgents,
  fetchApproval,
  fetchChat,
  fetchCompany,
  fetchDevices,
  fetchFlows,
  fetchIntegrations,
  fetchNotifications,
  fetchProviders,
  fetchSchedules,
  fetchSettings,
  fetchTask,
  fetchTaskCounts,
  fetchUsage,
} from "./workspace";

/**
 * What an event carries: the id of what changed. Three kinds carry the change itself, because reading it again
 * would be too slow or too much: the activity feed's new line, a piece of an answer that is being written in a
 * chat (`message`, `at`, `text`), and what an agent does at a task's step this moment (`step`, `text`).
 */
interface EventData {
  id?: string | null;
  activity?: Schemas["ActivityEventOut"];
  message?: string;
  step?: string;
  at?: number;
  text?: string;
}

/** Several events about one thing within this time lead to one read. */
const GATHER_MS = 40;

const store = () => useStore.getState();

/** Says, later, whether the screen still shows the company it shows now. A read can outlive a switch of company. */
function sameCompany(): () => boolean {
  const loaded = store().workspaceId;
  return () => store().workspaceId === loaded;
}

/**
 * Reads a thing again and shows it, unless this browser is saving a change to it: then it waits for the save
 * (whose reply is at least as new) and reads once more. `keys` name the saves to wait for.
 */
async function fresh<T>(keys: string[], read: () => Promise<T>, show: (value: T) => void): Promise<void> {
  const still = sameCompany();
  for (;;) {
    await savesSettled(...keys);
    const value = await read();
    if (!still()) return;
    if (!saving(...keys)) return show(value);
  }
}

const refreshTask = (id: string) => async () => {
  const before = store().tasks.find((task) => task.id === id);
  await fresh(
    [`task:${id}`],
    () => fetchTask(id),
    (task) => store().receiveTasks([toTaskDetail(task)]),
  );
  const after = store().tasks.find((task) => task.id === id);
  // An agent's counters ("completed today") are the server's: read them again when a task was finished elsewhere.
  if (after?.status === "completed" && before?.status !== "completed") {
    await refreshAgents();
    if (after.flow) await refreshFlows(); // so is how many a flow finished this week
  }
};

/** Totals that include the finished tasks this browser has not loaded. */
const refreshTaskCounts = () => fresh([], fetchTaskCounts, (counts) => store().receiveTaskCounts(counts));

const refreshApproval = (id: string) => async () => {
  const still = sameCompany();
  for (;;) {
    const approval = await fetchApproval(id);
    if (!still()) return;
    // Deciding and cancelling change the request together with its task, under the task's name.
    const key = `task:${approval.taskId}`;
    if (!saving(key)) return store().receiveApprovals([toApproval(approval)]);
    await savesSettled(key);
  }
};

const refreshAgents = () =>
  fresh(["agent:", "agents:order"], fetchAgents, ({ agents, workflows }) => store().receiveAgents(toAgents(agents, workflows)));

const refreshSchedules = () => fresh(["schedule:"], fetchSchedules, (schedules) => store().receiveSchedules(schedules.map(toSchedule)));

const refreshFlows = () => fresh(["flow:"], fetchFlows, (flows) => store().receiveFlows(flows.map(toFlow)));

const refreshSettings = () => fresh(["settings"], fetchSettings, (settings) => store().receiveSettings(toSettings(settings)));

/** Whether a provider can be used follows from the settings and from the saved keys: both tell with a settings event. */
const refreshProviders = () => fresh(["providers"], fetchProviders, (providers) => store().receiveProviders(providers.map(toProvider)));

/** The company passed a mark of its month, or Opsdesk changed its plan: both decide whether agents work. */
const refreshUsage = () =>
  fresh(
    [],
    () => fetchUsage(),
    (usage) => store().receiveUsage(toUsage(usage)),
  );

/**
 * The person was told something, or something they were told is read (here, in another window, or because
 * what it was about is settled). What is new since the last look is also said in a toast, once: an event that
 * comes a second time finds it under the bell already.
 */
const refreshNotifications = () =>
  fresh(
    ["notifications"],
    () => fetchNotifications(),
    (page) => {
      const known = new Set(store().notifications.map((notification) => notification.id));
      const newest = store().notifications[0]?.createdAt ?? "";
      const items = page.items.map(toNotification);
      store().receiveNotifications({ items, older: page.nextCursor, unread: page.unread });
      const arrived = items.filter((n) => !n.readAt && !known.has(n.id) && n.createdAt > newest);
      for (const notification of arrived.slice(0, 2).reverse()) {
        store().toast(notification.title, notification.tone);
        // The desktop app also says it outside its window, when that is closed or behind others.
        shell().announce(notification);
      }
    },
  );

const refreshIntegrations = () =>
  fresh([], fetchIntegrations, (integrations) => store().receiveIntegrations(integrations.map(toIntegration)));

const refreshOffice = () => fresh(["office"], fetchDevices, (devices) => store().receiveOffice(toOffice(devices)));

const refreshCompany = () =>
  fresh(["company", "department:"], fetchCompany, (company) => {
    const { user, memberships, companyId } = useSession.getState();
    const membership = memberships.find((m) => m.company.id === companyId);
    if (user && membership) store().receiveCompany(toCompany(company, user, membership));
  });

const refreshChat = (id: string) => async () => {
  const still = sameCompany();
  try {
    await fresh(
      [`chat:${id}`],
      () => fetchChat(id),
      (chat) => store().receiveChat({ ...toChat(chat), messages: toChatMessages(chat.messages) }),
    );
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 404)) throw error;
    if (still()) store().forgetChat(id); // deleted in the meantime
  }
};

/** The team changed. When it is about this person (a new role, or removed), their own account is read again. */
const refreshTeam = (userId: string | undefined) => async () => {
  store().teamChanged();
  if (userId && userId === useSession.getState().user?.id) {
    await useSession.getState().refresh();
    await refreshCompany();
  }
};

/** Keeps one company's screen up to date until `stop` is called. */
export function followCompany(position: number): () => void {
  const controller = new AbortController();
  /** `waiting`: a read is scheduled. `reading`: on its way. `again`: on its way, and another event came. */
  const reads = new Map<string, "waiting" | "reading" | "again">();
  /** A read failed, so something on screen may be old. Everything is loaded again when the stream is next up to date. */
  let behind = false;

  const refresh = (key: string, read: () => Promise<void>, delay = GATHER_MS) => {
    const state = reads.get(key);
    if (state === "reading") reads.set(key, "again");
    if (state) return;
    reads.set(key, "waiting");
    setTimeout(() => {
      if (controller.signal.aborted) return;
      reads.set(key, "reading");
      read()
        .catch(() => {
          behind = true;
        })
        .finally(() => {
          const again = reads.get(key) === "again";
          reads.delete(key);
          if (again) refresh(key, read, 0);
        });
    }, delay);
  };

  const onEvent = (type: string, data: unknown) => {
    const { id, activity, message, step, at, text } = (data ?? {}) as EventData;
    const [family] = type.split(".");
    if (type === "task.doing") {
      if (id && step && typeof text === "string") store().receiveDoing(id, step, text);
    } else if (family === "task" && id) {
      refresh(`task:${id}`, refreshTask(id));
      refresh("task-counts", refreshTaskCounts);
    } else if (family === "approval" && id) refresh(`approval:${id}`, refreshApproval(id));
    else if (family === "agent" || family === "agents") refresh("agents", refreshAgents);
    else if (family === "hierarchy") {
      refresh("agents", refreshAgents);
      refresh("settings", refreshSettings);
    } else if (family === "flow") refresh("flows", refreshFlows);
    else if (family === "schedule") refresh("schedules", refreshSchedules);
    else if (family === "company" || family === "department") refresh("company", refreshCompany);
    else if (family === "settings") {
      refresh("settings", refreshSettings);
      refresh("providers", refreshProviders);
    } else if (family === "integration") refresh("integrations", refreshIntegrations);
    else if (family === "device") refresh("office", refreshOffice);
    else if (family === "usage") refresh("usage", refreshUsage);
    else if (family === "notification") refresh("notifications", refreshNotifications);
    else if (family === "knowledge") store().knowledgeChanged();
    else if (family === "improvement") store().improvementChanged();
    else if (family === "skill" || family === "server") {
      // An agent's own list of what it has changes with them: a removed one is gone from it.
      if (family === "skill") store().skillChanged();
      else store().serverChanged();
      refresh("agents", refreshAgents);
    } else if (family === "team") store().teamPlanChanged();
    else if (family === "member" || family === "invitation") refresh(`team:${id ?? ""}`, refreshTeam(id ?? undefined));
    else if (type === "chat.deleted" && id) store().forgetChat(id);
    else if (type === "chat.delta") {
      // The next piece of an answer. When pieces were missed, the chat is read again: it holds the text so far.
      const fits = id && message && typeof at === "number" && typeof text === "string";
      if (fits && !store().receiveChatDelta(id, message, at, text)) refresh(`chat:${id}`, refreshChat(id));
    } else if (family === "chat" && id) refresh(`chat:${id}`, refreshChat(id));
    else if (type === "activity.created" && activity) store().receiveActivity(toActivity(activity));
    // "audit": the log was exported. Nothing on screen follows it: the log is read again whenever it is opened.
    // Anything else is from a newer server than this page. A reload of the page will know it.
  };

  const onStatus = (status: StreamStatus) => {
    if (controller.signal.aborted) return;
    store().setLive(status);
    if (status === "live" && behind) {
      behind = false;
      store().reload();
    }
    // The server refused the stream: signed out, or no longer in this company. The account knows which.
    if (status === "ended") void useSession.getState().refresh();
  };

  void followStream({ after: position, onEvent, onReset: () => store().reload(), onStatus, signal: controller.signal });

  return () => {
    controller.abort();
    store().setLive("off");
  };
}
