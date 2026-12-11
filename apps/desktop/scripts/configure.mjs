/**
 * Writes `src-tauri/tauri.build.json`, the part of the app's configuration that depends on where it is
 * built for: the API the window may talk to. The pages are inside the app, so the API is another site,
 * and the window's content security policy lets it reach that site and no other.
 *
 *   VITE_API_URL         the API's address, e.g. https://api.example.com (the web build reads the same name)
 *   OPSDESK_DESKTOP_ALSO  more sites the window sends to, separated by spaces: the bucket files are uploaded to
 *
 * Run by `pnpm --filter @opsdesk/desktop bundle` before the build.
 */
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

/** Reached without a secure connection only on this computer: a page in the app is not let to anything else. */
const LOCAL = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** The site of an address ("https://api.example.com"), or a sentence that says what is wrong with it. */
export function siteOf(address, name) {
  let url;
  try {
    url = new URL(address);
  } catch {
    throw new Error(`${name} is not an address: "${address}". Give it like https://api.example.com`);
  }
  if (url.protocol !== "https:" && !(url.protocol === "http:" && LOCAL.has(url.hostname))) {
    throw new Error(`${name} must begin with https:// (http:// only for this computer): "${address}"`);
  }
  if (url.username || url.password) throw new Error(`${name} must not hold a name or a password.`);
  return url.origin;
}

/** What is laid over `tauri.conf.json` for a build that talks to these sites. */
export function overrides(env) {
  const api = env.VITE_API_URL?.trim();
  if (!api) throw new Error("Set VITE_API_URL to the API's address, e.g. https://api.example.com");
  const also = (env.OPSDESK_DESKTOP_ALSO ?? "").split(/[\s,]+/).filter(Boolean);
  const sites = [...new Set([siteOf(api, "VITE_API_URL"), ...also.map((site) => siteOf(site, "OPSDESK_DESKTOP_ALSO"))])];
  return {
    app: {
      security: {
        csp: {
          // 'self' is the app's own pages; ipc is how they talk to the app. Then the API, and nothing else.
          "connect-src": ["'self'", "ipc:", "http://ipc.localhost", ...sites].join(" "),
        },
      },
    },
  };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  try {
    const file = fileURLToPath(new URL("../src-tauri/tauri.build.json", import.meta.url));
    const written = overrides(process.env);
    writeFileSync(file, `${JSON.stringify(written, null, 2)}\n`);
    console.log(`The app will talk to: ${written.app.security.csp["connect-src"].split(" ").slice(3).join(", ")}`);
  } catch (error) {
    console.error(error.message);
    process.exit(1);
  }
}
