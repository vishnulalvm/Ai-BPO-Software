import { defineConfig, devices } from "@playwright/test";
import { API_PORT, API_URL, WEB_PORT, apiEnv } from "./e2e/env";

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
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: [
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
      // Test the production build, not the dev server.
      command: `pnpm build && pnpm preview --port ${WEB_PORT} --strictPort`,
      env: { OPSDESK_API_URL: API_URL },
      url: `http://localhost:${WEB_PORT}`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
