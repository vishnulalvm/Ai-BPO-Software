/**
 * The company's event stream (`GET /api/v1/stream`, server-sent events), kept open for as long as the page
 * is visible (in the desktop app: for as long as it runs).
 *
 * Written here and not with the browser's `EventSource`, which cannot send the session token in a header.
 * The server ends a stream every few minutes on purpose; each new one carries a fresh token and the id of
 * the last event received, so nothing is missed in between.
 */
import { apiUrl, authHeaders } from "../lib/api";
import { inDesktopApp } from "../platform/shell";

export interface StreamEvent {
  event: string;
  id: string | null;
  data: string;
}

/**
 * Parses a `text/event-stream` body. Comment lines (the server's keep-alive pings) are skipped; `onBytes`
 * hears of them too, as of everything else that arrives.
 */
export async function* readEvents(body: ReadableStream<Uint8Array>, onBytes?: () => void): AsyncGenerator<StreamEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let event = "";
  let id: string | null = null;
  let data: string[] = [];
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      onBytes?.();
      buffer += decoder.decode(value, { stream: true });
      for (let end = buffer.indexOf("\n"); end >= 0; end = buffer.indexOf("\n")) {
        const line = buffer.slice(0, end).replace(/\r$/, "");
        buffer = buffer.slice(end + 1);
        if (line === "") {
          // A blank line ends an event.
          if (event || id !== null || data.length) yield { event: event || "message", id, data: data.join("\n") };
          event = "";
          id = null;
          data = [];
        } else if (!line.startsWith(":")) {
          const colon = line.indexOf(":");
          const field = colon < 0 ? line : line.slice(0, colon);
          const text = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
          if (field === "event") event = text;
          else if (field === "id") id = text;
          else if (field === "data") data.push(text);
        }
      }
    }
  } finally {
    reader.cancel().catch(() => undefined);
  }
}

/**
 * `connecting`: the first attempt, or one after the tab was hidden. `live`: up to date and listening.
 * `retrying`: the connection was lost and is being tried again. `ended`: the server refused (signed out,
 * or no longer a member of the company) and no further attempt is made.
 */
export type StreamStatus = "connecting" | "live" | "retrying" | "ended";

export interface FollowOptions {
  /** The stream position read before the company's data was loaded. */
  after: number;
  onEvent: (type: string, data: unknown) => void;
  /** The events after our position are gone from the server: everything must be loaded again. */
  onReset: () => void;
  onStatus: (status: StreamStatus) => void;
  /** Aborting it closes the stream for good. */
  signal: AbortSignal;
}

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(done, ms);
    function done() {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    }
    signal.addEventListener("abort", done);
  });

/**
 * Whether this page should hold no connection now. A hidden tab holds none: browsers allow only a few per
 * site. The desktop app's window is the only one it has, and it is hidden exactly when its notifications
 * matter: it stays connected.
 */
const away = () => document.hidden && !inDesktopApp();

/** Resolves when the page should be connected: the tab is visible, or this is the desktop app. */
const visible = (signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    if (!away() || signal.aborted) return resolve();
    function check() {
      if (away() && !signal.aborted) return;
      document.removeEventListener("visibilitychange", check);
      signal.removeEventListener("abort", check);
      resolve();
    }
    document.addEventListener("visibilitychange", check);
    signal.addEventListener("abort", check);
  });

/**
 * The server sends a ping every 15 seconds. A stream that has been silent for three of them is dead without
 * having said so (the laptop slept, the network changed), and is opened again.
 */
const SILENCE_MS = 45_000;

/** 1 s, 2 s, 4 s … up to 30 s, with some spread so that many browsers do not all return at the same moment. */
const backoff = (failures: number) => Math.min(1000 * 2 ** (failures - 1), 30_000) * (0.75 + Math.random() / 2);

/** Keeps the stream open until `signal` is aborted or the server refuses. Never throws. */
export async function followStream({ after, onEvent, onReset, onStatus, signal }: FollowOptions): Promise<void> {
  let last = String(after);
  let failures = 0;

  while (!signal.aborted) {
    await visible(signal);
    if (signal.aborted) return;

    // One controller per attempt: hiding the tab closes the connection, and showing it again opens a new one.
    const attempt = new AbortController();
    const stop = () => attempt.abort();
    const hide = () => away() && attempt.abort();
    signal.addEventListener("abort", stop);
    document.addEventListener("visibilitychange", hide);
    let silence: ReturnType<typeof setTimeout> | undefined;
    const heard = () => {
      clearTimeout(silence);
      silence = setTimeout(stop, SILENCE_MS);
    };
    try {
      onStatus(failures ? "retrying" : "connecting");
      const response = await fetch(apiUrl("/api/v1/stream"), {
        headers: { ...(await authHeaders()), Accept: "text/event-stream", "Last-Event-ID": last },
        cache: "no-store",
        signal: attempt.signal,
      });
      if (response.status === 401 || response.status === 403) {
        onStatus("ended");
        return;
      }
      if (!response.ok || !response.body) throw new Error(`The stream answered ${response.status}`);

      heard();
      for await (const { event, id, data } of readEvents(response.body, heard)) {
        if (id) last = id;
        if (event === "ready") {
          failures = 0;
          onStatus("live");
        } else if (event === "reset") {
          onReset();
        } else {
          onEvent(event, (JSON.parse(data) as { data?: unknown }).data);
        }
      }
      // The server ended the stream (it does every few minutes, and when it restarts). Open the next one.
      if (failures === 0) {
        await sleep(250 * (1 + Math.random()), signal);
        continue;
      }
    } catch {
      // The network dropped, the tab was hidden or the page is going away. The loop decides which.
    } finally {
      clearTimeout(silence);
      signal.removeEventListener("abort", stop);
      document.removeEventListener("visibilitychange", hide);
    }
    if (signal.aborted) return;
    if (away()) continue; // closed on purpose: no failure, and `visible` waits above
    failures += 1;
    onStatus("retrying");
    await sleep(backoff(failures), signal);
  }
}
