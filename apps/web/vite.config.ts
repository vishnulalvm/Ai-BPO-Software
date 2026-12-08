/// <reference types="vitest/config" />
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig(({ mode }) => {
  // Read from the environment, or a .env file in this folder (Vite runs from here). Never sent to the browser:
  // only VITE_ names are.
  const { OPSDESK_API_URL = "http://localhost:8000" } = loadEnv(mode, ".", "OPSDESK_");

  return {
    plugins: [react(), tailwindcss()],
    server: {
      // The API (`just api`) listens on 8000; same-origin /api avoids CORS in development. `vite preview` uses
      // the same proxy, and the end-to-end tests point it at their own API with OPSDESK_API_URL.
      proxy: { "/api": OPSDESK_API_URL },
    },
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}"],
      restoreMocks: true,
    },
  };
});
