# Phase 04: Authentication, roles and multi-tenancy

> Status: **In progress** · Depends on: 03 · Estimated effort: 3–4 days
>
> The code is complete and `just ci` passes. Sign-in has not been tried against a real Clerk application yet: see "Before this phase is Done" in section 9.

## 1. Goal

Real users sign in, belong to one or more companies with a role, and can only ever see their own company's data, enforced in the API **and** the database.

## 2. Requirements

**Functional**
- Sign in / sign out / sign up with email and Google; invite team members by email.
- Roles: `owner`, `admin`, `manager` (approves), `operator` (runs tasks), `viewer`.
- Company switcher in the header for users in several companies. (The prototype had none; this phase adds it.)

**Non-functional**
- No password storage in our system.
- Tenant isolation guaranteed even if a query forgets a `WHERE company_id`.
- Tokens short-lived; refresh handled by the provider SDK.

## 3. Tech stack

| Concern | Choice | Notes |
| --- | --- | --- |
| Identity provider | **Clerk** (decided at the start of the phase) | Free tier covers development; email, Google and MFA built in. Self-hosted **Zitadel/Keycloak** only if a customer demands on-prem |
| Frontend SDK | `@clerk/react` 6 | Sign-in screens and the session token for the API client |
| Token validation | **PyJWT** with JWKS caching | Verify signature (RS256), `iss`, `exp`, `nbf`, `azp`; `aud` when one is configured |
| Authorization | Role → permission map in code; FastAPI dependencies `require(perm)` | Move to **OpenFGA/Cerbos** only if permissions become fine-grained |
| DB isolation | **PostgreSQL Row-Level Security** | `app.company_id`, `app.user_id` and `app.user_email` set per transaction |

## 4. Architecture and integration

```
Browser ──login──▶ IdP ──JWT──▶ Browser
Browser ──Authorization: Bearer <JWT>, X-Company-ID──▶ FastAPI
FastAPI: verify JWT → load user + membership(company) → check role
         → open transaction → SET LOCAL app.company_id = :id → queries
Postgres: RLS policy  company_id = current_setting('app.company_id')::uuid
```

- The app connects as a non-superuser role **without** `BYPASSRLS`; migrations run as a separate owner role.
- Background workers (Temporal) set the same `app.company_id` for each activity.
- Permission map (example): `approvals.decide` → owner/admin/manager; `agents.edit` → owner/admin; `tasks.create` → all except viewer.

### Decision changes (made while building)

| # | Was | Now | Why |
| --- | --- | --- | --- |
| D1 | Auth0 or Clerk | **Clerk** | The owner's decision |
| D2 | "organisations built in" at the provider | **Companies, memberships and roles live in our database.** Clerk only proves who the person is | Roles drive row-level security and approvals, so they must sit next to the data. Clerk Organizations would be a second source of truth (and a paid add-on). Changing provider later touches one module |
| D3 | Token carries the identity | **The Clerk session token needs three custom claims:** `email`, `email_verified`, `name` | Clerk's default token has only the user id. Without the claims the API would call Clerk on every first sign-in. Set them once in the Clerk dashboard (README) |
| D4 | No first-run flow | **Anyone who signs in with no company can create one** (`POST /api/v1/companies`) and becomes its owner | Otherwise a new sign-up lands on an empty screen. Restrict or bill for this in Phase 15 |
| D5 | Invite flow sends an email | **An invitation is a row in `invitations`; it is accepted when a person with that verified email calls `GET /me`.** Clerk sends the email only when `OPSDESK_CLERK_SECRET_KEY` is set | Works with no email provider (Phase 16), and the email address is the proof, not a link that can be forwarded |
| D6 | One policy per table | **`tenant_isolation` on every tenant table, plus three read-only policies** so a person can read their own memberships, the companies they are in and invitations to their email before a company is chosen | `GET /me` runs before any company is selected |
| D7 | Not specified | **`activity_events`, `task_events` and `usage_records` are append-only for the API's database role** (no UPDATE or DELETE grant) | An audit trail the application cannot rewrite |
| D8 | Not specified | **Two connections:** the API uses the restricted role `opsdesk_app`; migrations and the seed use the owner (`OPSDESK_DATABASE_ADMIN_URL`) | The owner bypasses row-level security, so the API must never be the owner |
| D9 | "Seed user: link on first sign-in by email" | Done, **only for a verified email**; an email already linked to another sign-in is refused (409) | Linking by an unverified email would let anyone claim an account |
| D10 | Sign-in always on | **The web app runs in demo mode when `VITE_CLERK_PUBLISHABLE_KEY` is not set** | `just dev`, the tests and CI need no secrets, and the prototype stays usable until Phase 05 reads from the API |
| D11 | E2E login with a test user | **Not built yet** | Needs a Clerk application and its keys. Role behaviour is covered by component tests and API tests |

Also decided: `users` has no row-level security (a person can be in several companies; nothing in it is per-company). The UI hides what a role cannot use, but only for the main controls (approve and reject, new task, new and saved agents, settings, team). The rest follows in Phase 06, when each action reaches the API, which refuses it anyway.

## 5. Implementation steps

1. Create IdP tenant (dev + later prod), configure SPA app + API audience.
2. Table `invitations`; migration. (`users` and `memberships`, with the five roles, exist since Phase 03. The seed user has no `external_auth_id` yet: link it on first sign-in by email.)
3. `deps.get_current_user` (JWT verify, upsert user on first login), `deps.get_company_context` (membership check from `X-Company-ID`).
4. `require(permission)` dependency; permission matrix module with tests.
5. RLS: enable on every tenant table; policies; DB roles; session hook setting `app.company_id`.
6. Frontend: wrap app in provider; login screen; attach token in API client; company switcher sets active company; hide controls the role cannot use (UI only, server enforces).
7. Invite flow: owner invites → email (Phase 16, use provider's built-in invite email until then).
8. Audit sign-ins via IdP logs.

## 6. Testing and definition of done

- Unit: permission matrix, JWT validation (expired, wrong audience, bad signature) using locally generated keys.
- Integration: **cross-tenant test**: user of company A requesting company B ids gets 404; a raw query without filter under RLS returns zero rows of B.
- E2E: login with a test user (IdP test mode), approve as manager, approve button hidden for viewer.

## 7. Dependencies and prerequisites

- Phase 03 schema.
- IdP account (decision: Auth0 vs Clerk — confirm before starting).

## 8. Scalability and extensions

- Enterprise SSO (SAML/OIDC per customer) and SCIM provisioning via the IdP (or WorkOS).
- API keys for machine access (hashed in DB, scoped).
- Per-role approval amount limits feed Phase 14.
- Large tenants can be moved to a dedicated database without code changes because isolation already lives in RLS + context.

## 9. Outcome (as delivered)

### Before this phase is Done

Only the owner can do the first three steps; they need a Clerk account.

1. Create a Clerk application (email and Google). Put its publishable key in `apps/web/.env` and its Frontend API URL in `apps/api/.env` (see the README).
2. In the Clerk dashboard, add the three session-token claims (README).
3. Run `just db-create` (creates the `opsdesk_app` role), `just migrate`, then `just seed --owner <your email>`.
4. Sign in at `http://localhost:5173` and check: the account menu, the Team section, an invitation to a second address.
5. Then add the Playwright sign-in test with `@clerk/testing` and set the Status to Done.

Not verified by anything yet: the real Clerk token format against `core/auth.py` (tests use locally signed tokens with the documented claims), Clerk's sign-in and sign-up screens inside this app, the invitation email call (`POST /v1/invitations`, written from Clerk's documentation), and the new CI database setup on GitHub (nothing has been pushed).

### What exists

- **Token check** (`core/auth.py`): RS256 only, keys from the issuer's JWKS (cached for an hour, refetched at most every 30 seconds for an unknown key id, old keys kept if the fetch fails). Rejects a wrong issuer, an expired or not-yet-valid token, a missing subject, and an `azp` that is not one of the allowed origins. Every failure is a 401 with `WWW-Authenticate: Bearer`.
- **People and companies** (`modules/identity`, `modules/companies`): first sign-in creates the user or links the waiting row with the same verified email. `GET /me` returns the user, their companies, the role and the permissions of that role. `POST /companies` creates a company with its owner. `X-Company-ID` selects the company; a non-member gets 403.
- **Roles:** owner, admin, manager, operator, viewer. The matrix is in `modules/identity/permissions.py`; `require(permission)` guards an endpoint. Nobody can give or change a role above their own, change their own role, or remove the last owner.
- **Team API:** `GET /members`, `PATCH` and `DELETE /members/{id}` (a member may remove themselves), `GET` and `POST /invitations`, `DELETE /invitations/{id}`. Invitations last 14 days; inviting the same address again renews it.
- **Row-level security** (migration `0002`): enabled on `companies` and the 19 tenant tables. With no company set, the API's role sees no rows. Verified by tests that run as the restricted role, including a query with no `WHERE` clause.
- **Web app:** sign-in gate (Clerk loaded in its own chunk), first-run "Set up your company" screen, account menu in the header (switch company, create company, manage account, sign out), **Settings → Team**, read-only settings below admin, and controls that follow the role. `lib/api.ts` sends the token and `X-Company-ID` and turns Problem Details into messages that are safe to show.
- **Seed:** `just seed --owner <email>` makes that email an owner of the demo company at its first sign-in.
- **Tests:** 193 pytest tests (99% coverage) and 82 Vitest tests. `just ci` passes locally.
- **Also fixed:** `pnpm install` failed on pnpm 12 because lefthook's install script was neither allowed nor denied (`pnpm-workspace.yaml`).

### Left open for later phases

- **The screens showed the browser's demo data after sign-in.** Fixed in Phase 05: every screen now reads the signed-in person's company from the API. Phase 05 also added a development sign-in (`OPSDESK_DEV_LOGIN_EMAIL`) for working without Clerk keys; it does not replace the steps above.
- **Who may create a company (Phase 15).** Today: anyone who can sign in.
- **Invitation emails (Phase 16).** Clerk's email is a stopgap; it does not name the company or the inviter.
- **Sign-in audit (step 8).** Clerk's own logs only. Phase 06 writes role changes, removals and invitations to `activity_events`. Sign-in history is left for the audit log (Phase 14).
- **Background workers (Phase 08)** must call `set_rls_context` for each activity, as the request dependency does.
- **Rate limiting** on `POST /invitations` and `POST /companies` (Phase 17).
