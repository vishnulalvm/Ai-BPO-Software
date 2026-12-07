# Phase 19: Desktop app (Tauri) — optional

> Status: **Proposed** · Depends on: 05 (better after 16) · Estimated effort: 1 week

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
