export const WEB_PORT = 4173;
// Not 8000: a developer's own `just api` keeps running, on its own database.
export const API_PORT = 8010;
export const API_URL = `http://localhost:${API_PORT}`;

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
  // Empty on purpose: a developer's own apps/api/.env may turn Clerk on, and the two cannot be combined.
  OPSDESK_AUTH_ISSUER: "",
  OPSDESK_CORS_ORIGINS: JSON.stringify([`http://localhost:${WEB_PORT}`]),
};
