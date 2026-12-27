# Phase 19: Desktop app (Tauri) — optional

> Status: **In progress** (started 11 December 2026) · Depends on: 05 (better after 16) · Estimated effort: 1 week

## 1. Goal

Ship Opsdesk as a native desktop app for Windows and macOS for operations teams who keep it open all day, reusing the web frontend unchanged.

## 2. Requirements

**Functional**
- Same UI as web (hash routing already compatible).
- Native notifications for approvals and failures.
- System tray with pending-approval count; launch on login (optional).
- Native folder picker for local folder integration setup; deep links (`opsdesk://task/<id>`).
- Auto-update.

**Non-functional**
- Small installer (Tauri apps are typically < 15 MB).
- Secure: strict CSP, minimal Tauri capabilities, no Node runtime in the webview.
- Code-signed and notarised.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Shell | **Tauri v2** (Rust core, system webview) |
| Plugins | `notification`, `store` (preferences), `updater`, `deep-link`, `dialog`, `autostart`, `single-instance` |
| Auth | OIDC with system browser + deep-link callback (PKCE), per IdP's native app guidance |
| Signing | Apple Developer ID + notarisation; Windows code-signing certificate |
| Build | GitHub Actions matrix (macOS, Windows) with `tauri-action` |

## 4. Architecture

```
apps/desktop (Tauri)
  ├─ src-tauri/ (Rust: tray, deep links, capabilities config)
  └─ loads apps/web build (dist) as frontend
apps/web detects Tauri (window.__TAURI__) → uses native notification + store adapters
```

Platform adapter interface in web: `notify()`, `preferences`, `pickFolder()`, implemented for browser and Tauri.

## 5. Implementation steps

1. `pnpm create tauri-app` in `apps/desktop`, point to `apps/web` build.
2. Platform adapter layer in web; Tauri implementation.
3. Login via system browser + deep link.
4. Tray + badge count from SSE events.
5. Updater with signed release feed; CI release pipeline.
6. Signing/notarisation.

## 6. Testing and definition of done

- Installs and runs on macOS (Apple Silicon) and Windows 11.
- Notification appears when an approval is requested; clicking opens the task.
- Auto-update from version N to N+1 verified.

## 7. Dependencies and prerequisites

- Rust toolchain (`rustup`), Xcode CLT; Windows VM for testing; signing certificates.
- Note: Rust builds are memory-hungry; on 8 GB close other apps or build in CI.

## 8. Scalability and extensions

- Could merge with the local connector (Phase 13) for single-machine customers.
- Offline read-only cache of recent tasks.
- Mobile (Tauri v2 mobile or React Native) reusing the API client.

## Decision changes (11 December 2026)

The owner started this phase before Phases 17 and 18, and decided three things at the start.

| Planned above | Decided | Why |
| --- | --- | --- |
| Rust toolchain on the development computer | No Rust is installed there. The app is built in GitHub Actions only | The owner's decision. The computer has 8 GB, and a Rust build is heavy on it. Nothing is on GitHub yet, so the app has not been built or run in this phase |
| No Rust on the development computer (the row above) | Changed on 26 December 2026: Rust is installed there with `rustup`, and the Mac app is built there. The Windows app is still built in GitHub Actions only | The owner asked for the app on their own Mac. With the libraries compiled, a build takes about a minute |
| Sign-in through the system browser and a deep-link callback | The desktop app signs in the way the web app does today: the development sign-in, against an API without Clerk. Sign-in through the browser comes with the Clerk keys (Phase 04) | The owner's decision. There is no Clerk application to try it against |
| Auto-update, a signed release feed, code signing and notarisation | Left out. The workflow builds installers that are not signed | The owner's decision. There is no Apple Developer ID, no Windows certificate and no release to update from. They come with Phase 18 |
| The tray, the links and the closing of the window written in Rust | Written in TypeScript (`apps/web/src/platform/desktop.ts`) with Tauri's JavaScript packages. The Rust program is about 40 lines: it starts the plugins and brings the window back | Nothing here can compile Rust. TypeScript is checked against Tauri's own types and tested with the web app's tests |
| A platform adapter with `notify()`, `preferences` and `pickFolder()` | `Shell` (`platform/shell.ts`): `announce`, `open`, `startAtLogin`, `notices`. No stored preferences, no folder picker | The app's settings are the web app's. "Start at login" is kept by the system. Shared folders are set on the office computer's Connector since Phase 13, and Opsdesk never learns a path |
| `window.__TAURI__` | `isTauri()` from `@tauri-apps/api`; `withGlobalTauri` stays off | The window gets no global it does not need |
| Plugins `store`, `updater`, `dialog` | Not used. `opener` added | A file and a link to another site open in the person's browser: the window shows Opsdesk only |
| `pnpm create tauri-app` | The project is written by hand; `tauri icon` drew the icons from the web app's mark | The template wants Rust to run. Mobile targets and a second library crate are not needed |
| The web build unchanged | The build names the API (`VITE_API_URL`), and `scripts/configure.mjs` writes the content security policy that lets the window reach that site and no other | The desktop app's pages come from the app, not from the API's site. One API per build |
| Native notifications for approvals and failures | For everything the person is told under the bell, when the window is closed or behind others | One set of choices (Settings → Notifications, "In Opsdesk"). In front of the person the toast says it already |
| Deep links `opsdesk://task/<id>` | That, and the web app's own address after `#/` (`opsdesk://board?company=…&task=…`, `opsdesk://settings?section=…`) | An email's link and the app's link name a place the same way |


## 9. Outcome (as delivered)

The code is written. The phase stays In progress until the steps below are done.

**First build, 26 December 2026**, on the development computer (macOS 27, Apple Silicon, Rust 1.101): `VITE_API_URL=http://localhost:8000 pnpm --filter @opsdesk/desktop bundle --bundles app,dmg --ci`. One thing had to be fixed: `serde_json` was missing in `Cargo.toml`. Checked in the built app, against an API on the same computer with the demo company: the window loads the whole company, the live connection opens, plain `http://localhost` is not refused, and `opsdesk://task/<id>` opens the task in the app that runs already. Not checked: everything else in step 5, installing from the disk image, and Windows. The workflow has not been run. What this document says below about an app that was never built was written on 11 December.

### Before this phase is Done

The first two steps are the owner's.

1. Put the repository on GitHub. Done on 12 December 2026: `main` holds everything.
2. Decide the app's identifier. It is `com.opsdesk.desktop` in `apps/desktop/src-tauri/tauri.conf.json`. The systems keep the app's settings, its permission for notifications and its start at login under it, so it should not change after people have installed the app.
3. Run the "Desktop app" workflow with the API's address. This is the first time the Rust program is compiled for Windows: fix what the compiler says. `Cargo.lock` is in `apps/desktop/src-tauri/` since the first build on the Mac.
4. Add `"tauri://localhost"` and `"http://tauri.localhost"` to that API's `OPSDESK_CORS_ORIGINS`.
5. Install the app on macOS (Apple Silicon) and on Windows 11, and check on each:
   - the screens load and follow changes made elsewhere;
   - closing the window leaves the icon in the tray, with the number of requests that wait; a click brings the window back, and "Quit Opsdesk" ends the app;
   - with the window closed, an agent that asks for approval makes a notification appear, and a click on it opens the task;
   - `opsdesk://task/<id>` opens the app at that task, also when the app runs already, and a second start brings the first window forward;
   - "Open Opsdesk when I sign in to this computer" does that;
   - a file opens in the browser, and the audit log's export is saved.
6. A capability that is missing makes one of these do nothing. `apps/desktop/src-tauri/capabilities/main.json` lists what the window may ask.

With Rust installed (`rustup`), `just desktop` opens the app on the dev server, which is enough for most of step 5 on one system.

### What exists

- **`apps/desktop`:** a Tauri 2 project. `src-tauri/src/main.rs` starts five plugins (single instance, deep link, notification, autostart, opener) and brings the window back when the app is started a second time or its Dock icon is clicked. `tauri.conf.json` has the window, the icons, the `opsdesk` scheme and the content security policy. `capabilities/main.json` names each of the 28 things the window may ask of the computer: no files, no shell, no set that grows by itself.
- **The window's side** (`apps/web/src/platform/desktop.ts`, loaded only inside the app, as a file of its own):
  - Closing the window hides it. The app runs on in the tray.
  - A tray icon with "Open Opsdesk" and "Quit Opsdesk". Its tooltip says "Opsdesk: 2 requests wait for your decision" (the header's number); on macOS the number is beside the icon and on the Dock icon.
  - What arrives under the bell is shown as a notification of the computer when the window is closed or behind other windows, in the order it came. A click brings the window back, opens the task or the settings page, and marks the line as read. The person is asked once whether Opsdesk may show notifications.
  - `opsdesk://` links open their place in the app: the one the app was started with, and those that come while it runs. A link that is not one of ours does nothing.
  - A link to another site and a file open in the person's browser.
- **The web app** asks a `Shell` (`platform/shell.ts`) for what differs between a browser tab and the app's window. In the app, the live connection stays open while the window is hidden. Settings → Notifications has "On this computer" there: start Opsdesk at sign-in, and whether the computer lets Opsdesk show notifications.
- **The API's address** is named by the build (`VITE_API_URL`). An address the API gives for a file's bytes is completed against it. `apps/desktop/scripts/configure.mjs` refuses a build without it, or with an address a page in the app could not use (`http://` anywhere but this computer).
- **`.github/workflows/desktop.yml`:** by hand or on a tag `desktop-v…`, builds a disk image for macOS (Apple Silicon) and an installer for Windows, after the tests of the desktop side. Not signed.
- **`just e2e-desktop`:** the end-to-end tests against the web app as the desktop app builds it: every request crosses to another site, and the pages are served under the app's content security policy.
- **Tests:** 31 new Vitest tests (362 in all), 6 tests of the build's configuration (`node --test`, part of `just test`), and 3 pytest tests that the API lets the app's two addresses in when they are listed (1,154 in all). Every step of `just ci` passes locally, and the 27 end-to-end tests pass both ways (`just e2e` and `just e2e-desktop`). Two runs of `just ci` from start to end stopped at a timing test of an earlier phase, a different one each time, while the development computer was short of memory; the tests, the build and the end-to-end tests then passed in one run.

### What was checked without building the app

- **The TypeScript** against the type definitions of `@tauri-apps/api` 2.13 and the four plugins, and its behaviour against a pretend computer (`platform/desktop.test.ts`).
- **`tauri.conf.json`** against the JSON schema that ships with `@tauri-apps/cli` 2.13.
- **Each capability** against the permission lists in the published crates (`tauri` 2.13.0 and the plugins), and each call in `desktop.ts` against the command it sends.
- **The Rust program** by reading the same crates: the functions it calls exist with these arguments. It has not met a compiler.
- **The content security policy and an API on another site** in Chromium, with every end-to-end test. Not in the system's own web view.

### What changed for people who use the web app

Nothing they can see. A file's address is now completed against the API's address, and the bell and the computer's notifications open a line the same way. The desktop side is a file of its own that a browser never downloads; the web app itself carries only Tauri's check for "am I in the app's window".

### Not verified

- **That it compiles, installs and starts**, on either system. Everything in "Before this phase is Done".
- **The system's web views.** WKWebView on macOS and WebView2 on Windows are not Chromium: whether the live connection survives a window that is hidden for a long time (a web view puts a hidden page to sleep after some minutes; on macOS 14 and later the window's configuration says not to, and on Windows, where there is no such setting, the page holds a lock, which Tauri's documentation names as the way), whether a download made in the page (the audit log's and the usage export) is saved, and whether copying to the clipboard works.
- **The computer's notifications from an app that is not signed**, and the click on one. Tauri reports a click on Windows only while the notification is on screen, not from the notification centre.
- **An API on this computer from the built app on macOS.** A page inside the app is treated as secure and may be refused plain `http://`, also to `localhost`. `just desktop` does not have this: there the pages come from the dev server.
- **The installers:** that they register `opsdesk://`, and what macOS and Windows say about an app that is not signed.
- **Sign-in with Clerk inside the window.** The app signs in only the way the web app does without Clerk.

### Known limits

- **Not signed, and it does not update itself.** A new version is a new installer. The owner's decision, until Phase 18.
- **One API per build.** There is no screen to choose a server.
- **macOS on Apple Silicon and Windows on x64 only.** No Intel Mac, no Linux.
- **Notifications come only while the app runs** (in the tray counts). Nothing is pushed to a computer where Opsdesk is closed: there the email tells.
- **Closing the window does not end the app.** Settings → Notifications says so; nothing says it at the first close.
- **Windows shows the number of waiting requests only in the tray icon's tooltip.** No number on the taskbar icon.
- **The tray icon on macOS is the app's coloured icon**, not a menu bar icon that follows light and dark.
- **Start at sign-in opens the window**, not only the tray.
- **Files open in the browser, not in the app.** No folder picker, no offline copy of tasks.
- **No `Cargo.lock` yet:** the first build chooses the versions of the Rust packages within the ranges in `Cargo.toml`.

