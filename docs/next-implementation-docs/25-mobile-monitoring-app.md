# Phase 25: Mobile monitoring app

> Status: **Proposed** · Depends on: existing Phase 04 (auth/tenancy), Phase 05 (API reads), Phase 07 (realtime), Phase 14 (approvals) and Phase 16 (notifications) · Priority: **Medium / after core workflows are reliable**

## 1. Goal

Deliver a companion iOS and Android app that lets founders, managers and approvers monitor their digital workforce while away from their desks. The first mobile release is a monitoring and control surface—not a mobile workflow builder and not a place where agents execute locally.

## 2. Recommended stack

- React Native with Expo and TypeScript.
- Reuse generated API contracts from `packages/contracts` and existing API conventions.
- TanStack Query for server state; small local state for navigation and UI.
- `expo-notifications` for initial cross-platform push integration, or direct FCM/APNs if advanced provider control is required.
- Secure OS-backed token storage (Keychain on iOS, Keystore-backed storage on Android).
- Deep links into task, approval and agent detail screens.

Expo documents push delivery through its service or direct FCM/APNs. Choose one consistent delivery path and store platform/device tokens server-side: https://docs.expo.dev/guides/using-push-notifications-services/.

Do not try to package the Python agent runtime inside the mobile application. The mobile app calls the cloud API and observes remote agents.

## 3. Initial screens

1. **Overview:** active agents, tasks running, tasks needing attention, approvals waiting and recent failures.
2. **Agents:** list/filter agents; status, last activity, department and quick actions.
3. **Agent detail:** current task, recent tasks, health, short activity feed and pause/resume where permitted.
4. **Tasks:** running, waiting approval, failed and completed; task details and safe retry/pause/cancel actions.
5. **Approvals:** review exact action details, evidence and policy reason; approve/reject with comment after server revalidation.
6. **Notifications:** approval requests, failures, connector attention and daily summaries.
7. **Profile/security:** company switcher, notification preferences, active sessions and sign out.

Defer the full Agent Builder, workflow graph editor and complex configuration to desktop/web.

## 4. Architecture

```text
React Native / Expo mobile app
  ├─ OIDC login using system browser + PKCE
  ├─ secure token storage
  ├─ typed API client (shared contracts)
  ├─ push token registration
  └─ deep-link navigation
          |
          v
Existing FastAPI API + tenant authorization
          |
          ├─ PostgreSQL / RLS
          ├─ existing task and approval services
          ├─ SSE while app is foregrounded (where supported/reliable)
          └─ Notification service → FCM/APNs or Expo → device
```

Push notifications should be treated as a wake-up/alert signal. On tap, the app must fetch fresh task/approval data from the authenticated API before displaying or executing an action. Never trust the notification payload as the source of truth.

## 5. Data/API work

Reuse existing API reads and mutations wherever possible. Add only:

- `POST /devices/push-tokens` to register a device token and platform.
- `DELETE /devices/push-tokens/{id}` on logout/unregister.
- `GET /mobile/summary` only if existing endpoints cannot efficiently provide the overview.
- Notification deep-link metadata with an opaque resource ID, not sensitive invoice details.

Store company_id, user_id, platform, token, app_version, last_seen_at and revoked_at. A user's device token must not grant access to company data.

## 6. Push and approval behaviour

- Request notification permission contextually and allow users to change preferences.
- Support approval requested, task failure, connector attention, escalation and daily digest.
- Do not put invoice totals, bank information, customer personal data or confidential descriptions in lock-screen push payloads.
- Deep-link to an authenticated screen, then retrieve the authorized details.
- Approval/rejection must call the existing server-side approval endpoint and re-evaluate current approval state, role and policy.
- Do not allow offline approvals or offline financial actions.

## 7. Security and reliability

- Follow the existing OIDC provider's native-app guidance and PKCE flow; do not embed a client secret.
- Store refresh/access tokens only in secure OS storage.
- Enforce the user's current company membership and permissions on every API call.
- Support remote session/device revocation.
- Cache only limited, non-sensitive read-only summaries; clear on sign-out/company switch.
- Handle notification token rotation, duplicate notifications, expired sessions and deep-link authorization failures.
- Provide app lock/biometric gate as an optional defence-in-depth feature, not a replacement for server authorization.

## 8. Implementation steps

1. Create `apps/mobile` using Expo + React Native + TypeScript.
2. Reuse API contracts and auth configuration; implement secure PKCE login.
3. Implement Overview, Agents, Tasks and Approvals screens.
4. Add device registration and push notification delivery.
5. Add deep links and server re-fetch on notification tap.
6. Add agent/task actions with server-side permission checks.
7. Add offline read-only cache and clear-on-company-switch behaviour.
8. Test on physical Android and iOS devices and submit through store release processes.

## 9. Testing and definition of done

- Users can sign in, switch companies and only view their authorized data.
- Push notifications arrive on supported Android/iOS devices and deep-link correctly.
- Stale or duplicate notifications do not create duplicate actions.
- Approval requires a live authenticated request and server-side permission/policy check.
- No sensitive business data appears in push payloads or device logs.
- Logout and remote revocation invalidate access.
- App works across supported screen sizes and handles offline/poor network states.
