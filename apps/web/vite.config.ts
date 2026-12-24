/// <reference types="vitest/config" />
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import pdfjs from "pdfjs-dist/package.json" with { type: "json" };

/** What pdf.js fetches by name from a folder (`src/components/viewers/pdfjs.ts`): fonts and readers of images. */
const PDFJS_EXTRA = /^(Foxit|Liberation).*\.(pfb|ttf)$|_nowasm_fallback\.js$/;

export default defineConfig(({ mode }) => {
  // Read from the environment, or a .env file in this folder (Vite runs from here). Never sent to the browser:
  // only VITE_ names are.
  const { OPSDESK_API_URL = "http://localhost:8000", OPSDESK_PREVIEW_CSP } = loadEnv(mode, ".", "OPSDESK_");

  return {
    plugins: [react(), tailwindcss()],
    server: {
      // The API (`just api`) listens on 8000; same-origin /api avoids CORS in development. `vite preview` uses
      // the same proxy, and the end-to-end tests point it at their own API with OPSDESK_API_URL.
      proxy: { "/api": OPSDESK_API_URL },
    },
    build: {
      rolldownOptions: {
        output: {
          // These keep their names, in a folder of this version's own, so that a new one is never mixed with an old.
          assetFileNames: ({ names }) =>
            names.some((name) => PDFJS_EXTRA.test(name))
              ? `assets/pdfjs-${pdfjs.version}/[name][extname]`
              : "assets/[name]-[hash][extname]",
        },
      },
    },
    // `just e2e-desktop` serves the build under the desktop app's content security policy.
    preview: OPSDESK_PREVIEW_CSP ? { headers: { "Content-Security-Policy": OPSDESK_PREVIEW_CSP } } : {},
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}"],
      restoreMocks: true,
    },
  };
});
