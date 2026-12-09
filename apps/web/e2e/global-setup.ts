import { execFileSync } from "node:child_process";
import { existsSync, readdirSync, rmSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { API_URL, FILES_DIR, apiEnv } from "./env";

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Asks until `done` says yes. Fails with `otherwise` when that takes longer than `seconds`. */
async function until<T>(read: () => Promise<T>, done: (value: T) => boolean, seconds: number, otherwise: string): Promise<T> {
  const end = Date.now() + seconds * 1000;
  for (;;) {
    const value = await read();
    if (done(value)) return value;
    if (Date.now() > end) throw new Error(otherwise);
    await sleep(250);
  }
}

/**
 * The tests change what is saved (they approve requests and add tasks), so every run starts from the
 * demo company as it is seeded. This runs after the API is up, also when a run reuses an API that an
 * earlier run left running.
 *
 * The worker then starts the demo company's queued tasks. The tests begin when those have stopped moving
 * (each waits for approval or is finished), so the numbers on screen change only through what a test does.
 */
export default async function globalSetup() {
  // The files of the run before belong to a company that is loaded anew below. The key the addresses are
  // signed with stays: an API left running by an earlier run still holds it.
  if (existsSync(FILES_DIR)) {
    for (const name of readdirSync(FILES_DIR)) if (name !== ".key") rmSync(join(FILES_DIR, name), { recursive: true, force: true });
  }
  execFileSync("uv", ["run", "python", "-m", "opsdesk_api.seed", "--reset"], {
    cwd: fileURLToPath(new URL("../../api", import.meta.url)),
    env: { ...process.env, ...apiEnv },
    stdio: ["ignore", "ignore", "inherit"],
  });

  const me = (await (await fetch(`${API_URL}/api/v1/me`)).json()) as { memberships: { company: { id: string } }[] };
  const headers = { "X-Company-ID": me.memberships[0]!.company.id };
  const get = async (path: string) => (await fetch(`${API_URL}/api/v1${path}`, { headers })).json();

  await until(
    () => get("/engine") as Promise<{ running: boolean }>,
    (engine) => engine.running,
    30,
    "The worker that runs the tasks did not report in. Playwright starts it (see playwright.config.ts): look for its error above.",
  );

  // What the engine can still change by itself: tasks in the queue, tasks under way, requests that wait.
  const picture = async () => {
    const [summary, requests] = await Promise.all([get("/tasks/summary"), get("/approvals?status=pending&limit=100")]);
    const queued = (summary.counts as { status: string }[]).some((count) => count.status === "queued");
    return { queued, text: JSON.stringify([summary.counts, (requests.items as unknown[]).length]) };
  };
  let last = "";
  let since = Date.now();
  await until(
    picture,
    ({ queued, text }) => {
      if (text !== last) [last, since] = [text, Date.now()];
      // A working step takes a second (see `workerEnv`): three quiet seconds mean nothing is under way.
      return !queued && Date.now() - since >= 3000;
    },
    60,
    "The demo company's queued tasks did not come to rest. Is the worker running them?",
  );
}
