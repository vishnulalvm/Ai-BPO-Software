import { defineConfig, devices } from "@playwright/test";

const WEB_PORT = 4173;
// Not 8000: a developer's own `just api` keeps running, on its own database.
const API_PORT = 8010;
const API_URL = `http://localhost:${API_PORT}`;

/**
 * The tests run against the real API and a database of their own (`opsdesk_e2e`, made by `just db-create`),
 * migrated and loaded with the demo company each time the API starts. The API signs every request in as
 * the demo company's owner, so no sign-in provider or secret is needed.
 */
const apiEnv = {
  OPSDESK_ENV: "local",
  OPSDESK_LOG_LEVEL: "WARNING",
  OPSDESK_DATABASE_URL: process.env.OPSDESK_E2E_DATABASE_URL ?? "postgresql+asyncpg://opsdesk_app@localhost/opsdesk_e2e",
  OPSDESK_DATABASE_ADMIN_URL: process.env.OPSDESK_E2E_DATABASE_ADMIN_URL ?? "postgresql+asyncpg://localhost/opsdesk_e2e",
  OPSDESK_DEV_LOGIN_EMAIL: "meera@northstar.example",
  // Empty on purpose: a developer's own apps/api/.env may turn Clerk on, and the two cannot be combined.
  OPSDESK_AUTH_ISSUER: "",
  OPSDESK_CORS_ORIGINS: JSON.stringify([`http://localhost:${WEB_PORT}`]),
};

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "on-first-retry",
  },
  // Chromium only: keeps local disk and RAM use low on the 8 GB dev machine.
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      command: [
        "uv run alembic upgrade head",
        "uv run python -m opsdesk_api.seed --reset",
        `uv run uvicorn --factory opsdesk_api.main:create_app --port ${API_PORT}`,
      ].join(" && "),
      cwd: "../api",
      env: apiEnv,
      url: `${API_URL}/api/v1/health/ready`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
    {
      // Test the production build, not the dev server.
      command: `pnpm build && pnpm preview --port ${WEB_PORT} --strictPort`,
      env: { OPSDESK_API_URL: API_URL },
      url: `http://localhost:${WEB_PORT}`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
