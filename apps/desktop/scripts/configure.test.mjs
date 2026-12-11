import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { overrides, siteOf } from "./configure.mjs";

const read = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), "utf8"));
const config = read("../src-tauri/tauri.conf.json");
const capability = read("../src-tauri/capabilities/main.json");
const connect = (env) => overrides(env).app.security.csp["connect-src"];

test("the window may reach the API it was built for, and nothing else", () => {
  assert.equal(connect({ VITE_API_URL: "https://api.example.com/" }), "'self' ipc: http://ipc.localhost https://api.example.com");
  assert.equal(connect({ VITE_API_URL: " http://localhost:8000 " }), "'self' ipc: http://ipc.localhost http://localhost:8000");
});

test("more sites are added once each: the bucket that files are uploaded to", () => {
  const env = { VITE_API_URL: "https://api.example.com", OPSDESK_DESKTOP_ALSO: "https://files.example.com, https://api.example.com/x" };
  assert.equal(connect(env), "'self' ipc: http://ipc.localhost https://api.example.com https://files.example.com");
});

test("a build without the API's address, or with one a page in the app could not use, stops with the reason", () => {
  assert.throws(() => overrides({}), /Set VITE_API_URL/);
  assert.throws(() => overrides({ VITE_API_URL: "api.example.com" }), /is not an address/);
  assert.throws(() => overrides({ VITE_API_URL: "http://192.168.1.20:8000" }), /must begin with https:\/\//);
  assert.throws(() => overrides({ VITE_API_URL: "https://user:secret@api.example.com" }), /must not hold a name or a password/);
  assert.throws(() => siteOf("ftp://files.example.com", "OPSDESK_DESKTOP_ALSO"), /OPSDESK_DESKTOP_ALSO must begin/);
});

test("what is written lies over the app's own policy and changes only whom the window talks to", () => {
  const own = config.app.security.csp;
  assert.deepEqual(Object.keys(overrides({ VITE_API_URL: "https://api.example.com" }).app.security.csp), ["connect-src"]);
  // Without the script, the window reaches no site at all.
  assert.equal(own["connect-src"], "'self' ipc: http://ipc.localhost");
  assert.equal(own["script-src"], "'self'");
  assert.equal(own["default-src"], "'self'");
});

test("the window is the one the capability names, and it asks for nothing broad", () => {
  assert.deepEqual(
    config.app.windows.map((window) => window.label),
    capability.windows,
  );
  assert.deepEqual(config.app.security.capabilities, [capability.identifier]);
  for (const permission of capability.permissions) {
    assert.equal(typeof permission, "string");
    assert.doesNotMatch(permission, /^(fs|shell|http|dialog|process):/, permission);
    // A set like "core:default" grows when Tauri does. Each thing the window may do is named.
    assert.ok(!permission.endsWith(":default"), permission);
  }
  assert.deepEqual(config.plugins["deep-link"].desktop.schemes, ["opsdesk"]);
});

test("the app and the web app it shows are the same versions of Tauri", () => {
  const web = read("../../web/package.json").dependencies;
  const cargo = readFileSync(new URL("../src-tauri/Cargo.toml", import.meta.url), "utf8");
  const minor = (version) => /(\d+\.\d+)/.exec(version)[1];
  const crate = (name) => minor(new RegExp(`^${name} = (?:\\{ version = )?"([^"]+)"`, "m").exec(cargo)[1]);
  assert.equal(crate("tauri"), minor(web["@tauri-apps/api"]));
  for (const plugin of ["notification", "deep-link", "autostart", "opener"]) {
    assert.equal(crate(`tauri-plugin-${plugin}`), minor(web[`@tauri-apps/plugin-${plugin}`]), plugin);
  }
  assert.equal(read("../package.json").version, config.version);
  assert.match(cargo, new RegExp(`^version = "${config.version}"$`, "m"));
});
