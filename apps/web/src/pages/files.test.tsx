import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import { NewTaskModal } from "../components/NewTaskModal";
import { TaskDetailDrawer } from "../components/TaskDetailDrawer";
import type { Schemas } from "../lib/api";
import { fileSize, refusal } from "../lib/files";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs, type Call } from "../test/api";
import { renderWithQueries } from "../test/render";
import { onDesktop } from "../test/shell";
import { AGENT, CHAT, CHAT_DETAIL, SETTINGS, TASK, TASK_DETAIL, answered, file, replies, said } from "../test/replies";
import { showTab } from "../test/task";
import { ChatPage } from "./Chat";
import { Settings } from "./Settings";

const state = () => useStore.getState();

function load(role: Role = "owner", change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  change(data);
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

const picked = (name: string, bytes = 2048, type = "application/pdf") => new File([new Uint8Array(bytes)], name, { type });

/** The server's side of an upload: it reserves `f1`, `f2`, … and finds each file ready unless told otherwise. */
function uploads(checked: Record<string, Partial<Schemas["FileOut"]> | ReturnType<typeof problem>> = {}) {
  let made = 0;
  const names = new Map<string, string>();
  return {
    "POST /files": (call: Call) => {
      const { name, size } = call.body as { name: string; size: number };
      const id = `f${(made += 1)}`;
      names.set(id, name);
      return {
        status: 201,
        body: {
          file: file(id, name, { size, status: "uploading", kind: null, pages: null }),
          upload: { url: `http://localhost/api/v1/storage/token-${id}`, headers: { "Content-Type": "application/pdf" } },
        },
      };
    },
    ...Object.fromEntries(
      ["f1", "f2", "f3"].map((id) => [
        `POST /files/${id}/complete`,
        () => {
          const result = checked[names.get(id)!] ?? {};
          return "status" in result && typeof result.status === "number"
            ? result
            : { body: file(id, names.get(id)!, { size: 2048, pages: 1, ...result }) };
        },
      ]),
    ),
  };
}

const made = (calls: Call[]) => calls.map((call) => `${call.method} ${call.path}`);
const fileInput = () => document.querySelector<HTMLInputElement>('input[type="file"]')!;

beforeEach(() => {
  load();
  // jsdom has no layout: some screens ask whether the window is wide.
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("what a file's name and size already say", () => {
  it("lets through the kinds Opsdesk reads and says why not for the others", () => {
    expect(refusal({ name: "INV 204.PDF", size: 10 })).toBeNull();
    expect(refusal({ name: "photo.heic", size: 10 })).toBeNull();
    expect(refusal({ name: "setup.exe", size: 10 })).toBe(
      "“setup.exe” was not attached. Opsdesk cannot read .exe files. Attach a PDF, JPG, PNG, HEIC, WebP, XLSX, CSV, DOCX, TXT, MD or EML file.",
    );
    expect(refusal({ name: "invoice", size: 10 })).toContain("files without an ending such as .pdf");
    expect(refusal({ name: "empty.pdf", size: 0 })).toBe("“empty.pdf” is empty.");
    expect(refusal({ name: "ledger.xlsx", size: 25 * 1024 * 1024 + 1 })).toBe(
      "“ledger.xlsx” is 26.2 MB. The largest file you can attach is 25 MB.",
    );
    expect([871, 184_320, 3_400_000].map(fileSize)).toEqual(["871 bytes", "184 KB", "3.4 MB"]);
  });
});

describe("attaching files to a chat message", () => {
  const open = async (routes: Parameters<typeof mockApi>[0]) => {
    const calls = mockApi({ "GET /chats/chat-1": { body: CHAT_DETAIL }, ...routes });
    renderWithQueries(<ChatPage chatId="chat-1" />);
    await screen.findByText("I made a task for it.");
    return calls;
  };
  const sent: Schemas["ChatSentOut"] = {
    chat: CHAT,
    messages: [
      said("m10", "Post this", { files: [file("f1", "invoice.pdf", { size: 2048, pages: 1 })] }),
      answered("m11", "", { state: "writing", replyTo: "m10" }),
    ],
  };

  it("uploads a file as soon as it is picked, and sends the message with it", async () => {
    const user = userEvent.setup();
    let arrive: (answer: { status: number }) => void = () => undefined;
    const calls = await open({
      ...uploads(),
      "PUT /storage/token-f1": () => new Promise<{ status: number }>((resolve) => (arrive = resolve)),
      "POST /chats/chat-1/messages": { status: 201, body: sent },
    });

    await user.upload(fileInput(), picked("invoice.pdf"));

    // On its way: the message waits for it.
    expect(await screen.findByText("50%")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Message to your agents"), "Post this{Enter}");
    expect(await screen.findByText("Wait until your files are uploaded, then send.")).toBeInTheDocument();
    expect(made(calls)).not.toContain("POST /chats/chat-1/messages");

    arrive({ status: 204 });
    expect(await screen.findByText("2 KB")).toBeInTheDocument();
    expect(calls.find((call) => call.method === "PUT")).toMatchObject({ path: "/storage/token-f1", body: { bytes: 2048 } });
    expect(calls.find((call) => call.method === "PUT")!.headers.get("Content-Type")).toBe("application/pdf");

    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(state().chats[0]!.messages.map((m) => m.id)).toContain("m10"));
    expect(calls.at(-1)!.body).toEqual({ text: "Post this", agentIds: [AGENT.id], files: ["f1"], mode: "each", designer: false });
    // The file is the message's now: it is shown there, and nothing takes it back.
    expect(screen.getByRole("button", { name: /invoice\.pdf.*1\spage, 2 KB/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove invoice.pdf" })).not.toBeInTheDocument();
    expect(made(calls)).not.toContain("DELETE /files/f1");
  });

  it("says why a file was not attached, and does not send without it", async () => {
    const user = userEvent.setup({ applyAccept: false });
    const locked = "“statement.pdf” is protected with a password. Remove the password, then attach it again.";
    const calls = await open({
      ...uploads({ "statement.pdf": { status: "rejected", kind: null, pages: null, problem: locked } }),
      "POST /chats/chat-1/messages": { status: 201, body: sent },
    });

    await user.upload(fileInput(), [picked("statement.pdf"), picked("setup.exe")]);

    const alert = await screen.findByRole("alert");
    await within(alert).findByText(locked);
    expect(within(alert).getByText(/“setup\.exe” was not attached\. Opsdesk cannot read \.exe files\./)).toBeInTheDocument();
    // A file of a kind Opsdesk does not read is never sent anywhere.
    expect(calls.filter((call) => call.path === "/files")).toHaveLength(1);

    await user.type(screen.getByLabelText("Message to your agents"), "Post this{Enter}");
    expect(await screen.findByText("One file was not attached. Dismiss it or attach it again, then send.")).toBeInTheDocument();
    expect(made(calls)).not.toContain("POST /chats/chat-1/messages");

    await user.click(screen.getByRole("button", { name: "Dismiss statement.pdf" }));
    await user.click(screen.getByRole("button", { name: "Dismiss setup.exe" }));
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(made(calls)).toContain("POST /chats/chat-1/messages"));
    expect(calls.at(-1)!.body).toMatchObject({ text: "Post this", files: [] });
    // What the server refused it already threw away: there is nothing to take back.
    expect(made(calls)).not.toContain("DELETE /files/f1");
  });

  it("takes a file back from the server when the person removes it", async () => {
    const user = userEvent.setup();
    const calls = await open({ ...uploads(), "DELETE /files/f1": { status: 204 } });

    await user.upload(fileInput(), picked("invoice.pdf"));
    await screen.findByText("2 KB");
    await user.click(screen.getByRole("button", { name: "Remove invoice.pdf" }));

    await waitFor(() => expect(made(calls)).toContain("DELETE /files/f1"));
    expect(screen.queryByText("invoice.pdf")).not.toBeInTheDocument();
  });

  it("says when the server could not check a file, and when there are too many", async () => {
    const user = userEvent.setup();
    await open({
      ...uploads({ "invoice.pdf": problem(503, "unavailable", "“invoice.pdf” could not be checked right now. Try again in a minute.") }),
      "DELETE /files/f1": { status: 204 },
    });

    await user.upload(fileInput(), picked("invoice.pdf"));
    expect(await screen.findByText("“invoice.pdf” could not be checked right now. Try again in a minute.")).toBeInTheDocument();

    await user.upload(
      fileInput(),
      Array.from({ length: 11 }, (_, n) => picked(`page-${n}.txt`, 0, "text/plain")),
    );
    expect(await screen.findByText("You can attach up to 10 files here.")).toBeInTheDocument();
  });

  it("offers no upload to someone who may only look", async () => {
    load("viewer");
    await open({});

    expect(screen.queryByRole("button", { name: "Attach files" })).not.toBeInTheDocument();
  });
});

describe("attaching files to a new task", () => {
  it("creates the task with the files that are ready", async () => {
    const user = userEvent.setup();
    // The form goes away as it closes, as it does in the app.
    const onClose = vi.fn(() => view.unmount());
    const stored = { ...TASK_DETAIL, id: "task-2", ref: "ACC-7843", title: "Post the invoice", files: [file("f1", "invoice.pdf")] };
    const calls = mockApi({ ...uploads(), "POST /tasks": { status: 201, body: stored }, "DELETE /files/f1": { status: 204 } });
    const view = renderWithQueries(<NewTaskModal onClose={onClose} />);

    await user.type(screen.getByLabelText("What should the agent do?"), "Post the invoice");
    await user.upload(screen.getByLabelText("Files for the task"), picked("invoice.pdf"));
    await screen.findByText("2 KB");
    await user.click(screen.getByRole("button", { name: "Add task" }));

    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
    expect(calls.at(-1)!.body).toMatchObject({ title: "Post the invoice", files: ["f1"] });
    expect(state().tasks[0]!.attachments).toMatchObject([{ id: "f1", name: "invoice.pdf", status: "ready" }]);
    // The file is the task's now: closing the form does not take it back.
    expect(made(calls)).not.toContain("DELETE /files/f1");
  });

  it("takes the files back when the form is closed without a task", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ ...uploads(), "DELETE /files/f1": { status: 204 } });
    const { unmount } = renderWithQueries(<NewTaskModal onClose={() => undefined} />);

    await user.upload(screen.getByLabelText("Files for the task"), picked("invoice.pdf"));
    await screen.findByText("2 KB");
    unmount();

    await waitFor(() => expect(made(calls)).toContain("DELETE /files/f1"));
  });

  it("has no files for a task that repeats", async () => {
    const user = userEvent.setup();
    mockApi({});
    renderWithQueries(<NewTaskModal onClose={() => undefined} />);

    expect(screen.getByRole("button", { name: "Attach files" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^More options/ }));
    await user.click(screen.getByRole("radio", { name: "Daily" }));

    expect(screen.queryByRole("button", { name: "Attach files" })).not.toBeInTheDocument();
  });
});

describe("a task's files", () => {
  const INVOICE = file("f1", "invoice.pdf");
  const SHEET = file("f2", "ledger.xlsx", { kind: "sheet", pages: 3 });
  const GONE = file("f3", "last-year.pdf", { status: "removed" });
  const withFiles = (...files: Schemas["FileOut"][]) => ({ ...TASK_DETAIL, files });

  const openDrawer = (role: Role, routes: Parameters<typeof mockApi>[0], ...files: Schemas["FileOut"][]) => {
    load(role, (data) => {
      data.tasks = [{ ...TASK, files }];
    });
    const calls = mockApi({ "GET /tasks/task-1": { body: withFiles(...files) }, ...routes });
    state().openTask(TASK.id);
    renderWithQueries(<TaskDetailDrawer />);
    showTab("Files");
    return calls;
  };

  it("opens any file in the viewer, and downloads it from its card", async () => {
    const user = userEvent.setup();
    const open = vi.fn();
    const assign = vi.fn();
    vi.stubGlobal("open", open);
    vi.stubGlobal("location", { ...window.location, assign });
    const calls = openDrawer(
      "viewer",
      { "GET /files/f2/link": { body: { url: "https://files.example/f2", expiresAt: "2026-12-09T10:05:00Z" } } },
      INVOICE,
      SHEET,
      GONE,
    );

    await user.click(screen.getByRole("button", { name: /^invoice\.pdf.*2\spages, 184 KB/ }));
    expect(state().viewing).toMatchObject({ id: "f1", name: "invoice.pdf" });
    await user.click(screen.getByRole("button", { name: /^ledger\.xlsx.*3\ssheets/ }));
    expect(state().viewing).toMatchObject({ id: "f2", name: "ledger.xlsx" });
    // Nothing leaves the page, and the card itself asks the server for nothing.
    expect(open).not.toHaveBeenCalled();
    expect(made(calls).filter((call) => call.includes("/files/"))).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Download ledger.xlsx" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://files.example/f2"));
    expect(calls.at(-1)!.query.get("view")).toBe("false");

    // A file that is no longer kept is a name, not a button. A viewer changes nothing.
    expect(screen.getByText("No longer kept")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /last-year\.pdf/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Attach files" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove invoice.pdf" })).not.toBeInTheDocument();
  });

  it("says who created a file, when it was not a person", () => {
    openDrawer(
      "viewer",
      {},
      INVOICE,
      file("f4", "dues.xlsx", { kind: "sheet", pages: 1, made: true, agentId: AGENT.id }),
      file("f5", "summary.pdf", { made: true }),
      file("f6", "older.pdf", { made: true, agentId: "agent-removed" }),
    );

    const about = (name: RegExp) => screen.getByRole("button", { name }).textContent;
    expect(about(/^invoice\.pdf/)).not.toContain("Created by");
    expect(about(/^dues\.xlsx/)).toContain(`Created by ${AGENT.name} · 1\u00A0sheet`);
    expect(about(/^summary\.pdf/)).toContain("Created by Opsdesk · ");
    expect(about(/^older\.pdf/)).toContain("Created by a removed agent · ");
  });

  it("downloads through the person's browser from the desktop app, whose window shows Opsdesk only", async () => {
    const user = userEvent.setup();
    const computer = onDesktop();
    openDrawer(
      "viewer",
      {
        // The API's own address for a file kept in its folder begins with "/".
        "GET /files/f2/link": { body: { url: "/api/v1/files/bytes/token-2", expiresAt: "2026-12-09T10:05:00Z" } },
      },
      INVOICE,
      SHEET,
    );

    await user.click(screen.getByRole("button", { name: "Download ledger.xlsx" }));
    await waitFor(() => expect(computer.opened).toEqual([`${window.location.origin}/api/v1/files/bytes/token-2`]));

    // To look at a file, the window is enough.
    await user.click(screen.getByRole("button", { name: /^invoice\.pdf/ }));
    expect(state().viewing?.name).toBe("invoice.pdf");
    expect(computer.opened).toHaveLength(1);
  });

  it("says why when a file cannot be downloaded", async () => {
    const user = userEvent.setup();
    openDrawer("owner", { "GET /files/f1/link": problem(409, "conflict", "“invoice.pdf” is no longer kept.") }, INVOICE);

    await user.click(screen.getByRole("button", { name: "Download invoice.pdf" }));

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("“invoice.pdf” is no longer kept."));
    expect(screen.getByRole("button", { name: "Download invoice.pdf" })).toBeEnabled();
  });

  it("puts an uploaded file on the task once it is checked, and takes one off", async () => {
    const user = userEvent.setup();
    const calls = openDrawer(
      "operator",
      {
        ...uploads(),
        "POST /tasks/task-1/files": { body: withFiles(SHEET, file("f1", "po.pdf", { size: 2048, pages: 1 })) },
        "DELETE /tasks/task-1/files/f2": { body: withFiles(file("f1", "po.pdf", { size: 2048, pages: 1 })) },
      },
      SHEET,
    );

    await user.upload(screen.getByLabelText("Files for the task"), picked("po.pdf"));

    expect(await screen.findByRole("button", { name: /po\.pdf.*1\spage, 2 KB/ })).toBeInTheDocument();
    expect(calls.find((call) => call.path === "/tasks/task-1/files")!.body).toEqual({ fileIds: ["f1"] });
    await waitFor(() => expect(screen.queryByText("Checking…")).not.toBeInTheDocument());
    expect(made(calls)).not.toContain("DELETE /files/f1"); // it is the task's now

    await user.click(screen.getByRole("button", { name: "Remove ledger.xlsx" }));

    await waitFor(() => expect(state().tasks[0]!.attachments!.map((one) => one.name)).toEqual(["po.pdf"]));
    expect(made(calls)).toContain("DELETE /tasks/task-1/files/f2");
  });

  it("says why when the task does not take the file", async () => {
    const user = userEvent.setup();
    openDrawer("owner", {
      ...uploads(),
      "POST /tasks/task-1/files": problem(422, "invalid", "A task holds at most 20 files."),
      "DELETE /files/f1": { status: 204 },
    });

    expect(screen.getByText("No files yet. Attach an invoice, a statement or a sheet and the agent reads it.")).toBeInTheDocument();
    await user.upload(screen.getByLabelText("Files for the task"), picked("po.pdf"));

    expect(await screen.findByText("“po.pdf” was not attached. A task holds at most 20 files.")).toBeInTheDocument();
    expect(state().tasks[0]!.attachments).toBeUndefined();
  });

  it("takes no more files once the task is over, but lets one go", () => {
    load("owner", (data) => {
      data.tasks = [{ ...TASK, status: "completed", files: [INVOICE] }];
    });
    mockApi({ "GET /tasks/task-1": { body: { ...withFiles(INVOICE), status: "completed" } } });
    state().openTask(TASK.id);
    renderWithQueries(<TaskDetailDrawer />);
    showTab("Files");

    expect(screen.getByRole("button", { name: /^invoice\.pdf/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Attach files" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove invoice.pdf" })).toBeInTheDocument();
  });
});

describe("how long files are kept", () => {
  it("saves the period, and null for keeping them until someone removes them", async () => {
    const user = userEvent.setup();
    let version = 1;
    const calls = mockApi({
      "PATCH /settings": (call) => ({
        body: {
          ...SETTINGS,
          fileRetentionDays: (call.body as { fileRetentionDays: number | null }).fileRetentionDays,
          version: (version += 1),
        },
      }),
    });
    renderWithQueries(<Settings section="files" />);
    const select = screen.getByLabelText("Keep files for");

    expect(select).toHaveValue("none");
    expect(screen.getByText("Files stay until someone removes them from their task.")).toBeInTheDocument();
    await user.selectOptions(select, "1 year");

    await waitFor(() => expect(state().settings.version).toBe(2));
    expect(calls[0]!.body).toMatchObject({ version: 1, fileRetentionDays: 365 });
    expect(screen.getByText(/After this time a file is deleted\./)).toBeInTheDocument();

    await user.selectOptions(select, "Until someone removes them");

    await waitFor(() => expect(state().settings.version).toBe(3));
    expect(calls[1]!.body).toMatchObject({ version: 2, fileRetentionDays: null });
  });

  it("leaves the period alone when something else is saved, and shows one that is not in the list", async () => {
    load("owner", (data) => {
      data.settings.fileRetentionDays = 45;
    });
    const calls = mockApi({ "PATCH /settings": { body: { ...SETTINGS, fileRetentionDays: 45, version: 2 } } });

    await state().updateSettings({ billingMode: "byok" });

    expect(calls[0]!.body).not.toHaveProperty("fileRetentionDays");
    renderWithQueries(<Settings section="files" />);
    expect(screen.getByLabelText("Keep files for")).toHaveValue("45");
    expect(screen.getByRole("option", { name: "45 days" })).toBeInTheDocument();
  });
});
