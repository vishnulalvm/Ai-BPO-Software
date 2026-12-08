import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { apiEnv } from "./env";

/**
 * The tests change what is saved (they approve requests and add tasks), so every run starts from the
 * demo company as it is seeded. This runs after the API is up, also when a run reuses an API that an
 * earlier run left running.
 */
export default function globalSetup() {
  execFileSync("uv", ["run", "python", "-m", "opsdesk_api.seed", "--reset"], {
    cwd: fileURLToPath(new URL("../../api", import.meta.url)),
    env: { ...process.env, ...apiEnv },
    stdio: ["ignore", "ignore", "inherit"],
  });
}
