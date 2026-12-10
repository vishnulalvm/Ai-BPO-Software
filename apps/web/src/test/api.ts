import { vi } from "vitest";
import type { Membership, SessionUser } from "../store/useSession";
import { useSession } from "../store/useSession";
import type { Permission, Role } from "../lib/permissions";

export interface Call {
  method: string;
  /** The path after `/api/v1`, without the query string. */
  path: string;
  query: URLSearchParams;
  headers: Headers;
  body: unknown;
  /** Aborted when the caller gives the request up. */
  signal: AbortSignal | undefined;
}

interface Answer {
  status?: number;
  body?: unknown;
}

/** A fixed answer, or a function of the request. A promise holds the answer back until the test lets it go. */
type Reply = Answer | ((call: Call) => Answer | Response | Promise<Answer>);

/**
 * The company's event stream for a test. As the server does, a stream that is opened first gets the events
 * after the position the browser names, then says it is up to date; `send` delivers an event to every open
 * stream (and keeps it for streams that open later).
 */
export function eventStream() {
  const encoder = new TextEncoder();
  const open = new Set<ReadableStreamDefaultController<Uint8Array>>();
  const sent: { type: string; data: Record<string, unknown> }[] = [];
  const write = (to: ReadableStreamDefaultController<Uint8Array>, event: string, data: unknown, id = sent.length) =>
    to.enqueue(encoder.encode(`event: ${event}\nid: ${id}\ndata: ${JSON.stringify(data)}\n\n`));
  const event = (to: ReadableStreamDefaultController<Uint8Array>, id: number) => {
    const { type, data } = sent[id - 1]!;
    write(to, type, { type, at: "2026-12-08T06:30:00Z", data }, id);
  };
  const each = (act: (to: ReadableStreamDefaultController<Uint8Array>) => void) => {
    for (const to of open) act(to);
  };
  return {
    /** The reply for "GET /stream". */
    reply: (call: Call) =>
      new Response(
        new ReadableStream<Uint8Array>({
          start(to) {
            open.add(to);
            for (let id = Number(call.headers.get("Last-Event-ID") ?? sent.length) + 1; id <= sent.length; id += 1) event(to, id);
            write(to, "ready", {});
            call.signal?.addEventListener("abort", () => {
              if (open.delete(to)) to.error(new DOMException("The request was given up.", "AbortError"));
            });
          },
        }),
        { headers: { "Content-Type": "text/event-stream" } },
      ),
    /** How many streams are open now. */
    get open() {
      return open.size;
    },
    send(type: string, data: Record<string, unknown> = {}) {
      sent.push({ type, data });
      each((to) => event(to, sent.length));
    },
    /** A keep-alive line, which is not an event. */
    ping() {
      each((to) => to.enqueue(encoder.encode(": ping\n\n")));
    },
    /** The server tells every stream that its position is too old to continue from. */
    reset() {
      each((to) => write(to, "reset", {}));
    },
    /** The server ends every open stream, as it does every few minutes. */
    end() {
      each((to) => to.close());
      open.clear();
    },
    /** The connection drops. */
    drop() {
      each((to) => to.error(new TypeError("The connection was lost.")));
      open.clear();
    },
  };
}

/**
 * Replaces `fetch` with a table of replies keyed by "METHOD /path" (the path after `/api/v1`, no query string).
 * Returns the calls made, in order. A request with no reply fails the test with a clear message. The
 * exceptions: the event stream is quiet (open, up to date, no events) and the engine is running, unless the
 * test gives its own.
 */
const ENGINE_RUNNING: Answer = { body: { running: true } };

/**
 * Stands in for the request that sends a file's bytes (`sendBytes`): an upload is a call like any other, with
 * `{ bytes }` as its body. It is half sent at once, and done when its reply comes: 204 for an address under
 * `/storage/` unless the test gives another, or holds it back with a promise.
 */
function fakeUploads(calls: Call[], routes: Record<string, Reply>) {
  return class {
    upload: { onprogress: ((event: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null };
    status = 0;
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    private method = "";
    private url = "";
    private headers = new Headers();
    private stopped = false;

    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }

    setRequestHeader(name: string, value: string) {
      this.headers.set(name, value);
    }

    abort() {
      this.stopped = true;
      this.onabort?.();
    }

    send(body: Blob) {
      const url = new URL(this.url, "http://localhost");
      const call: Call = {
        method: this.method,
        path: url.pathname.replace("/api/v1", ""),
        query: url.searchParams,
        headers: this.headers,
        body: { bytes: body.size },
        signal: undefined,
      };
      calls.push(call);
      const route = routes[`${call.method} ${call.path}`] ?? (call.path.startsWith("/storage/") ? { status: 204 } : undefined);
      this.upload.onprogress?.({ lengthComputable: true, loaded: body.size / 2, total: body.size });
      void (async () => {
        const reply = typeof route === "function" ? await route(call) : route;
        if (this.stopped) return;
        if (!reply || reply instanceof Response) return this.onerror?.();
        this.status = reply.status ?? 204;
        this.onload?.();
      })();
    }
  };
}

export function mockApi(routes: Record<string, Reply>): Call[] {
  const calls: Call[] = [];
  const quiet = eventStream();
  vi.stubGlobal("XMLHttpRequest", fakeUploads(calls, routes));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const request = input instanceof Request ? input : new Request(input, { ...init, signal: undefined });
      const url = new URL(request.url);
      const text = await request.text();
      const call: Call = {
        method: request.method,
        path: url.pathname.replace("/api/v1", ""),
        query: url.searchParams,
        headers: request.headers,
        body: text ? JSON.parse(text) : undefined,
        signal: (input instanceof Request ? input.signal : init?.signal) ?? undefined,
      };
      calls.push(call);
      const key = `${call.method} ${call.path}`;
      const route = routes[key] ?? (key === "GET /stream" ? quiet.reply : key === "GET /engine" ? ENGINE_RUNNING : undefined);
      if (!route) throw new Error(`No mocked reply for ${call.method} ${call.path}`);
      const reply = typeof route === "function" ? await route(call) : route;
      if (reply instanceof Response) return reply;
      const { status = 200, body } = reply;
      return new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: { "Content-Type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    }),
  );
  return calls;
}

export function problem(status: number, code: string, detail: string) {
  return { status, body: { type: `/problems/${code}`, title: code, status, detail } };
}

const PERMISSIONS: Record<Role, Permission[]> = {
  viewer: [],
  operator: ["tasks.create", "tasks.manage", "chat.use", "files.add", "schedules.manage"],
  manager: ["tasks.create", "tasks.manage", "chat.use", "files.add", "schedules.manage", "approvals.decide"],
  admin: [
    "tasks.create",
    "tasks.manage",
    "chat.use",
    "files.add",
    "schedules.manage",
    "approvals.decide",
    "agents.edit",
    "integrations.manage",
    "settings.edit",
    "members.manage",
    "audit.read",
  ],
  owner: [
    "tasks.create",
    "tasks.manage",
    "chat.use",
    "files.add",
    "schedules.manage",
    "approvals.decide",
    "agents.edit",
    "integrations.manage",
    "settings.edit",
    "members.manage",
    "audit.read",
    "billing.manage",
    "company.delete",
  ],
};

export const ASHA: SessionUser = { id: "user-asha", email: "asha@northstar.example", name: "Asha Menon" };

export function membership(role: Role, name = "Northstar Distribution", id = "company-northstar"): Membership {
  return {
    company: {
      id,
      slug: name.toLowerCase().replaceAll(" ", "-"),
      name,
      industry: "",
      location: "",
      timezone: "Asia/Kolkata",
      currency: "INR",
      locale: "en-IN",
    },
    role,
    title: "",
    permissions: PERMISSIONS[role],
  };
}

/** Puts the session store in the state it has after sign-in, as `role` in one company. */
export function signInAs(role: Role, user: SessionUser = ASHA) {
  const own = membership(role);
  useSession.setState({ status: "ready", error: null, user, memberships: [own], companyId: own.company.id });
  return own;
}
