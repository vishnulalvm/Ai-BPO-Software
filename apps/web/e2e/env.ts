import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

export const WEB_PORT = 4173;
// Not 8000: a developer's own `just api` keeps running, on its own database.
export const API_PORT = 8010;
export const API_URL = `http://localhost:${API_PORT}`;
// Not 7233: a developer's own `just temporal` keeps running, with its own tasks.
export const TEMPORAL_PORT = 7243;
// A stand-in for the AI provider (e2e/model.mjs). No test reaches a real one.
export const MODEL_PORT = 8012;
// A stand-in for Google (e2e/google.mjs): its sign-in and the Gmail API of one mailbox.
export const GOOGLE_PORT = 8014;
export const GOOGLE_URL = `http://localhost:${GOOGLE_PORT}`;
// A stand-in for Tally on the office computer (apps/connector/tests/fake_tally.py): the same one the
// connector's own tests use. Not 9000, where a real Tally answers.
export const TALLY_PORT = 8016;
export const TALLY_URL = `http://localhost:${TALLY_PORT}`;
// A stand-in for the mail server (apps/api/tests/mailbox.py): the worker hands it the emails over SMTP, and
// a test reads them at MAILBOX_URL. No test sends real email.
export const SMTP_PORT = 8018;
export const MAILBOX_PORT = 8020;
export const MAILBOX_URL = `http://127.0.0.1:${MAILBOX_PORT}/e2e/mail`;
// A stand-in for a service that offers its tools over MCP (apps/api/tests/mcp_server.py): a small ticket desk,
// the same one the API's own tests use.
export const MCP_PORT = 8022;
export const MCP_URL = `http://127.0.0.1:${MCP_PORT}/mcp`;
// Where the API under test keeps uploaded files, and the worker reads them. Not a developer's own `.files`.
export const FILES_DIR = join(tmpdir(), "opsdesk-e2e-files");

/**
 * The tests run against the real API and a database of their own (`opsdesk_e2e`, made by `just db-create`).
 * The API signs every request in as the demo company's owner, so no sign-in provider or secret is needed.
 */
export const apiEnv = {
  OPSDESK_ENV: "local",
  OPSDESK_LOG_LEVEL: "WARNING",
  OPSDESK_DATABASE_URL: process.env.OPSDESK_E2E_DATABASE_URL ?? "postgresql+asyncpg://opsdesk_app@localhost/opsdesk_e2e",
  OPSDESK_DATABASE_ADMIN_URL: process.env.OPSDESK_E2E_DATABASE_ADMIN_URL ?? "postgresql+asyncpg://localhost/opsdesk_e2e",
  OPSDESK_DEV_LOGIN_EMAIL: "meera@northstar.example",
  // Empty on purpose: a developer's own apps/api/.env may name them, and the demo company's owner keeps her name.
  OPSDESK_DEV_LOGIN_NAME: "",
  // Empty on purpose: a developer's own apps/api/.env may turn Clerk on, and the two cannot be combined.
  OPSDESK_AUTH_ISSUER: "",
  OPSDESK_CORS_ORIGINS: JSON.stringify([`http://localhost:${WEB_PORT}`]),
  // Opsdesk's "account" with Claude is the stand-in model: the worker calls it as it would call Anthropic.
  // The other two are empty on purpose: a developer's own apps/api/.env may hold real keys, and a test must
  // never spend them.
  OPSDESK_ANTHROPIC_API_KEY: "e2e-platform-key",
  OPSDESK_OPENAI_API_KEY: "",
  OPSDESK_GEMINI_API_KEY: "",
  OPSDESK_AI_BASE_URLS: JSON.stringify({ claude: `http://localhost:${MODEL_PORT}` }),
  OPSDESK_AI_MODELS: "{}",
  // A folder, also when a developer's own apps/api/.env names a bucket. No virus scanner either.
  // Opsdesk's "registration with Google" is with the stand-in, where a person is sent to connect an account
  // and from where they come back to the web app under test. Not real credentials.
  OPSDESK_APP_URL: `http://localhost:${WEB_PORT}`,
  OPSDESK_GOOGLE_CLIENT_ID: "e2e-google-client",
  OPSDESK_GOOGLE_CLIENT_SECRET: "e2e-google-secret",
  OPSDESK_INTEGRATION_BASE_URLS: JSON.stringify({ google: GOOGLE_URL }),
  OPSDESK_FILES_DIR: FILES_DIR,
  OPSDESK_FILES_BUCKET: "",
  OPSDESK_CLAMAV_ADDRESS: "",
  // Opsdesk's mail server is the stand-in, also when a developer's own apps/api/.env names a real one.
  OPSDESK_SMTP_HOST: "127.0.0.1",
  OPSDESK_SMTP_PORT: String(SMTP_PORT),
  OPSDESK_SMTP_SECURITY: "none",
  OPSDESK_SMTP_USERNAME: "",
  OPSDESK_SMTP_PASSWORD: "",
  OPSDESK_MAIL_FROM: "Opsdesk <notifications@opsdesk.test>",
};

/** The worker that runs the tasks: the same settings as the API, and where Temporal is. */
export const workerEnv = {
  ...apiEnv,
  // It says when it has started, and Playwright waits for that line.
  OPSDESK_LOG_LEVEL: "INFO",
  OPSDESK_TEMPORAL_ADDRESS: `localhost:${TEMPORAL_PORT}`,
  // Each working step takes this long, so a test can see a task under way and the run stays short.
  OPSDESK_ENGINE_STEP_SECONDS: "1",
  // It looks into connected accounts this often, so a test sees an email become a task without a long wait.
  OPSDESK_ENGINE_WATCH_SECONDS: "2",
  // It sends the emails that are owed every second, and does not hold one back because the person had
  // another a moment ago: a test reads its email without a long wait.
  OPSDESK_NOTIFY_SEND_SECONDS: "1",
  OPSDESK_NOTIFY_EMAIL_GAP_SECONDS: "1",
};

/**
 * `just e2e-desktop`: the web app as the desktop app (`apps/desktop`) builds it. Its pages do not come from
 * the API's site, so the build names the API (`VITE_API_URL`) and every request crosses to another site,
 * and the pages are served under the app's own content security policy. The same tests then show that
 * nothing in the web app needs more than that policy allows. The window itself (tray, notifications,
 * links) is not in these tests: it needs the built app.
 */
export const DESKTOP_BUILD = Boolean(process.env.OPSDESK_E2E_DESKTOP);

/** The policy in `apps/desktop/src-tauri/tauri.conf.json`, with the API added as `scripts/configure.mjs` does. */
export function desktopPolicy(): string {
  const file = fileURLToPath(new URL("../../desktop/src-tauri/tauri.conf.json", import.meta.url));
  const config = JSON.parse(readFileSync(file, "utf8")) as { app: { security: { csp: Record<string, string> } } };
  const policy = { ...config.app.security.csp };
  policy["connect-src"] = `${policy["connect-src"]} ${API_URL}`;
  return Object.entries(policy)
    .map(([directive, sources]) => `${directive} ${sources}`)
    .join("; ");
}

/** What the web app's build and its server are given. */
export const webEnv: Record<string, string> = DESKTOP_BUILD
  ? { OPSDESK_API_URL: API_URL, VITE_API_URL: API_URL, OPSDESK_PREVIEW_CSP: desktopPolicy() }
  : { OPSDESK_API_URL: API_URL };
