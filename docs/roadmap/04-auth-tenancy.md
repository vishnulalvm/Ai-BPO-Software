# Phase 04: Authentication, roles and multi-tenancy

> Status: **Proposed** · Depends on: 03 · Estimated effort: 3–4 days

## 1. Goal

Real users sign in, belong to one or more companies with a role, and can only ever see their own company's data, enforced in the API **and** the database.

## 2. Requirements

**Functional**
- Sign in / sign out / sign up with email and Google; invite team members by email.
- Roles: `owner`, `admin`, `manager` (approves), `operator` (runs tasks), `viewer`.
- Company switcher (already in the UI header) works for users in several companies.

**Non-functional**
- No password storage in our system.
- Tenant isolation guaranteed even if a query forgets a `WHERE company_id`.
- Tokens short-lived; refresh handled by the provider SDK.

## 3. Tech stack

| Concern | Choice | Notes |
| --- | --- | --- |
| Identity provider | **Auth0** or **Clerk** (managed OIDC) | Free tiers cover development; MFA, social login, organisations built in. Clerk has the smoothest React DX; Auth0 is the most established enterprise choice. Self-hosted **Zitadel/Keycloak** only if a customer demands on-prem |
| Frontend SDK | Provider's React SDK | Supplies access token to the API client |
| Token validation | **PyJWT** with JWKS caching (or `authlib`) | Verify `iss`, `aud`, `exp`, signature |
| Authorization | Role → permission map in code; FastAPI dependencies `require(perm)` | Move to **OpenFGA/Cerbos** only if permissions become fine-grained |
| DB isolation | **PostgreSQL Row-Level Security** | `SET LOCAL app.company_id` per transaction |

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
