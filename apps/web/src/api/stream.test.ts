import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setApiCompany } from "../lib/api";
import { eventStream, mockApi, problem } from "../test/api";
import { followStream, readEvents, type StreamStatus } from "./stream";

const bytes = (...pieces: (string | Uint8Array)[]) =>
  new ReadableStream<Uint8Array>({
    start(to) {
      for (const piece of pieces) to.enqueue(typeof piece === "string" ? new TextEncoder().encode(piece) : piece);
      to.close();
    },
  });

async function all(body: ReadableStream<Uint8Array>) {
  const events = [];
  for await (const event of readEvents(body)) events.push(event);
  return events;
}

describe("readEvents", () => {
  it("reads events that arrive in pieces and skips the server's pings", async () => {
    const events = await all(
      bytes(
        ": ping\n\nevent: task.upd",
        'ated\nid: 7\ndata: {"a":1}\n\n: ping\n\n',
        "id: 8\r\ndata: one\r\ndata: two\r\n\r\n",
        "event: half\ndata: lost",
      ),
    );

    expect(events).toEqual([
      { event: "task.updated", id: "7", data: '{"a":1}' },
      { event: "message", id: "8", data: "one\ntwo" },
    ]);
  });

  it("puts a character back together when it arrives in two pieces", async () => {
    const rupee = new TextEncoder().encode("data: ₹500\n\n");

    expect(await all(bytes(rupee.slice(0, 7), rupee.slice(7)))).toEqual([{ event: "message", id: null, data: "₹500" }]);
  });

  it("takes a field with no value and ignores what it does not know", async () => {
    expect(await all(bytes("event\nretry: 500\ndata\n\n"))).toEqual([{ event: "message", id: null, data: "" }]);
  });
});

describe("followStream", () => {
  let hidden = false;
  const show = (visible: boolean) => {
    hidden = !visible;
    document.dispatchEvent(new Event("visibilitychange"));
  };

  /** Follows the stream and records what it reports. */
  function follow(after = 3) {
    const stop = new AbortController();
    const seen = { statuses: [] as StreamStatus[], events: [] as [string, unknown][], resets: 0 };
    const done = followStream({
      after,
      signal: stop.signal,
      onStatus: (status) => seen.statuses.push(status),
      onEvent: (type, data) => seen.events.push([type, data]),
      onReset: () => (seen.resets += 1),
    });
    return { ...seen, seen, done, stop: () => stop.abort() };
  }

  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0.5);
    hidden = false;
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
    setApiCompany("company-northstar");
  });

  afterEach(() => {
    vi.useRealTimers();
    Reflect.deleteProperty(document, "hidden");
  });

  it("is live once the server says the stream is up to date, and hands on what changed", async () => {
    const stream = eventStream();
    const calls = mockApi({ "GET /stream": stream.reply });

    const { seen, stop } = follow(3);
    await vi.waitFor(() => expect(seen.statuses).toEqual(["connecting", "live"]));
    stream.send("task.updated", { id: "task-1", actor: "user-2" });

    await vi.waitFor(() => expect(seen.events).toEqual([["task.updated", { id: "task-1", actor: "user-2" }]]));
    expect(calls[0]?.headers.get("Last-Event-ID")).toBe("3");
    expect(calls[0]?.headers.get("Accept")).toBe("text/event-stream");
    expect(calls[0]?.headers.get("X-Company-ID")).toBe("company-northstar");
    stop();
  });

  it("opens the next stream from the last event when the server ends one", async () => {
    const stream = eventStream();
    const calls = mockApi({ "GET /stream": stream.reply });
    const { seen, stop } = follow(0);
    await vi.waitFor(() => expect(stream.open).toBe(1));
    stream.send("task.updated", { id: "a" });
    stream.send("task.updated", { id: "b" });
    await vi.waitFor(() => expect(seen.events).toHaveLength(2));

    stream.end();

    await vi.waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]?.headers.get("Last-Event-ID")).toBe("2");
    // Ending a stream is routine, not a lost connection.
    expect(seen.statuses).not.toContain("retrying");
    stop();
  });

  it("says so when the connection drops, tries again and is live again", async () => {
    const stream = eventStream();
    const calls = mockApi({ "GET /stream": stream.reply });
    const { seen, stop } = follow();
    await vi.waitFor(() => expect(stream.open).toBe(1));

    stream.drop();

    await vi.waitFor(() => expect(seen.statuses.at(-1)).toBe("retrying"));
    expect(calls).toHaveLength(1);
    await vi.waitFor(() => expect(seen.statuses.at(-1)).toBe("live"), { timeout: 3000 });
    expect(calls).toHaveLength(2);
    stop();
  });

  it("waits longer after each failure, and starts over once it is live", async () => {
    let down = true;
    const stream = eventStream();
    const calls = mockApi({
      "GET /stream": (call) => (down ? problem(503, "unavailable", "The server is restarting.") : stream.reply(call)),
    });
    const { seen, stop } = follow();

    await vi.advanceTimersByTimeAsync(900); // the first try, then 1 s
    expect(calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(200);
    expect(calls).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1800); // then 2 s
    expect(calls).toHaveLength(2);
    down = false;
    await vi.advanceTimersByTimeAsync(200);

    expect(calls).toHaveLength(3);
    expect(seen.statuses.at(-1)).toBe("live");
    stop();
  });

  it("stops for good when the server refuses", async () => {
    const calls = mockApi({ "GET /stream": problem(403, "forbidden", "You are not a member of this company.") });

    const { seen, done } = follow();
    await done;
    await vi.advanceTimersByTimeAsync(60_000);

    expect(seen.statuses).toEqual(["connecting", "ended"]);
    expect(calls).toHaveLength(1);
  });

  it("asks for everything again when the server no longer has the events it missed", async () => {
    const stream = eventStream();
    mockApi({ "GET /stream": stream.reply });
    const { seen, stop } = follow();
    await vi.waitFor(() => expect(stream.open).toBe(1));

    stream.reset();

    await vi.waitFor(() => expect(seen.resets).toBe(1));
    stop();
  });

  it("holds no connection while the tab is hidden, and continues where it was when it shows again", async () => {
    const stream = eventStream();
    const calls = mockApi({ "GET /stream": stream.reply });
    const { seen, stop } = follow(0);
    await vi.waitFor(() => expect(stream.open).toBe(1));
    stream.send("task.updated", { id: "a" });
    await vi.waitFor(() => expect(seen.events).toHaveLength(1));

    show(false);
    await vi.advanceTimersByTimeAsync(60_000);

    expect(stream.open).toBe(0);
    expect(calls).toHaveLength(1);
    expect(seen.statuses).not.toContain("retrying");

    show(true);

    await vi.waitFor(() => expect(stream.open).toBe(1));
    expect(calls[1]?.headers.get("Last-Event-ID")).toBe("1");
    stop();
  });

  it("opens a new stream when the server has been silent for too long, pings included", async () => {
    const stream = eventStream();
    const calls = mockApi({ "GET /stream": stream.reply });
    const { seen, stop } = follow();
    await vi.waitFor(() => expect(stream.open).toBe(1));

    // Pings keep it open.
    for (let i = 0; i < 4; i += 1) {
      await vi.advanceTimersByTimeAsync(30_000);
      stream.ping();
    }
    await vi.advanceTimersByTimeAsync(30_000);
    expect(calls).toHaveLength(1);
    expect(seen.statuses.at(-1)).toBe("live");

    await vi.advanceTimersByTimeAsync(16_000);

    expect(seen.statuses).toContain("retrying");
    await vi.waitFor(() => expect(calls).toHaveLength(2), { timeout: 3000 });
    await vi.waitFor(() => expect(seen.statuses.at(-1)).toBe("live"));
    stop();
  });

  it("does not connect at all for a tab that opens hidden", async () => {
    hidden = true;
    const calls = mockApi({});

    const { seen, stop } = follow();
    await vi.advanceTimersByTimeAsync(5000);

    expect(calls).toHaveLength(0);
    expect(seen.statuses).toEqual([]);
    stop();
  });

  it("stays connected in the desktop app while its window is hidden: that is when its notifications matter", async () => {
    vi.stubGlobal("isTauri", true);
    hidden = true;
    const stream = eventStream();
    const calls = mockApi({ "GET /stream": stream.reply });

    const { seen, stop } = follow(0);
    await vi.waitFor(() => expect(stream.open).toBe(1));
    show(true);
    show(false);
    await vi.advanceTimersByTimeAsync(20_000);
    stream.send("notification.created", { id: "n-1" });

    await vi.waitFor(() => expect(seen.events).toEqual([["notification.created", { id: "n-1" }]]));
    expect(stream.open).toBe(1);
    expect(calls).toHaveLength(1);
    stop();
  });

  it("closes the stream and ends when it is told to stop", async () => {
    const stream = eventStream();
    const calls = mockApi({ "GET /stream": stream.reply });
    const { done, stop } = follow();
    await vi.waitFor(() => expect(stream.open).toBe(1));

    stop();
    await done;
    await vi.advanceTimersByTimeAsync(60_000);

    expect(stream.open).toBe(0);
    expect(calls).toHaveLength(1);
  });
});
