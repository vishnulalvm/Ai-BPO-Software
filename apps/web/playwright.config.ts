import { defineConfig, devices } from "@playwright/test";
import {
  API_PORT,
  API_URL,
  GOOGLE_PORT,
  MAILBOX_PORT,
  MCP_PORT,
  MODEL_PORT,
  SMTP_PORT,
  TALLY_PORT,
  TEMPORAL_PORT,
  WEB_PORT,
  apiEnv,
  webEnv,
  workerEnv,
} from "./e2e/env";

const CHROMIUM = { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } };

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "on-first-retry",
  },
  // Chromium only: keeps local disk and RAM use low on the 8 GB dev machine.
  projects: [
    {
      name: "chromium",
      use: CHROMIUM,
      testIgnore: /(engine|team|settings|flows|hierarchy|notifications|providers|connections|office|usage)\.spec\.ts/,
    },
    // Tasks that agents run make and close approval requests by themselves. They run after the tests that
    // count requests on screen, not next to them.
    // team.spec.ts and settings.spec.ts add agents to the company and let them work: with these, not next to the
    // tests that list agents.
    { name: "engine", use: CHROMIUM, testMatch: /(engine|team|settings)\.spec\.ts/, dependencies: ["chromium"] },
    // While there is a flow, "Add a task" asks for a flow or an agent: not next to the tests that fill in that form.
    { name: "flows", use: CHROMIUM, testMatch: /flows\.spec\.ts/, dependencies: ["engine"] },
    // Arranges every agent of the company and is refused when one changes meanwhile: after the tests that add agents.
    { name: "hierarchy", use: CHROMIUM, testMatch: /hierarchy\.spec\.ts/, dependencies: ["flows"] },
    // Changes how the whole company pays its AI providers, which every agent's work depends on: last, and alone.
    // Lets an agent ask for approval and reads the email about it: with the tests that let agents work, after them.
    { name: "notifications", use: CHROMIUM, testMatch: /notifications\.spec\.ts/, dependencies: ["hierarchy"] },
    { name: "providers", use: CHROMIUM, testMatch: /providers\.spec\.ts/, dependencies: ["notifications"] },
    // Connects the company's Gmail, after which mail starts work by itself: after everything else.
    { name: "connections", use: CHROMIUM, testMatch: /connections\.spec\.ts/, dependencies: ["providers"] },
    // Pairs an office computer, after which Tally and the local folders read connected: last of all.
    { name: "office", use: CHROMIUM, testMatch: /office\.spec\.ts/, dependencies: ["connections"] },
    // Puts the company on a plan that stops its agents, which would fail every other test's tasks: after them all.
    { name: "usage", use: CHROMIUM, testMatch: /usage\.spec\.ts/, dependencies: ["office"] },
  ],
  // Started in this order, each when the one before it is ready.
  webServer: [
    {
      // Temporal, which keeps the runs of the tasks. In memory: every start is a clean one. Needs the
      // Temporal CLI (brew install temporal).
      command: `temporal server start-dev --port ${TEMPORAL_PORT} --headless --log-level error`,
      port: TEMPORAL_PORT,
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
    {
      // Stands in for the AI provider. The worker reaches it through the official SDK.
      command: `node e2e/model.mjs ${MODEL_PORT}`,
      port: MODEL_PORT,
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
    },
    {
      // Stands in for Google: the consent page a person is sent to, its tokens and a mailbox.
      command: `node e2e/google.mjs ${GOOGLE_PORT}`,
      port: GOOGLE_PORT,
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
    },
    {
      // Stands in for Tally on the office computer. The connector that a test starts talks to it in Tally's XML.
      command: `uv run python tests/fake_tally.py ${TALLY_PORT}`,
      cwd: "../connector",
      port: TALLY_PORT,
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
    },
    {
      // Stands in for the mail server. The worker hands it the emails; a test reads them on the second port.
      command: `uv run python tests/mailbox.py ${SMTP_PORT} ${MAILBOX_PORT}`,
      cwd: "../api",
      port: MAILBOX_PORT,
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
    },
    {
      // Stands in for a service that offers its tools over MCP. The API and the worker reach it as they reach a real one.
      command: `uv run python tests/mcp_server.py ${MCP_PORT}`,
      cwd: "../api",
      port: MCP_PORT,
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
    },
    {
      // The demo company is loaded by e2e/global-setup.ts, before every run.
      command: ["uv run alembic upgrade head", `uv run uvicorn --factory opsdesk_api.main:create_app --port ${API_PORT}`].join(" && "),
      cwd: "../api",
      env: apiEnv,
      url: `${API_URL}/api/v1/health/ready`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
    {
      // The worker that runs the tasks. A second one next to a worker left by an earlier run does no harm.
      command: "uv run python -m opsdesk_api.engine",
      cwd: "../api",
      env: workerEnv,
      wait: { stderr: /engine_started/ },
      stderr: "pipe",
      timeout: 60_000,
    },
    {
      // Test the production build, not the dev server.
      command: `pnpm build && pnpm preview --port ${WEB_PORT} --strictPort`,
      env: webEnv,
      url: `http://localhost:${WEB_PORT}`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
