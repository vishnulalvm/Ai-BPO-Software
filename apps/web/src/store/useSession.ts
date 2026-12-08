import { create } from "zustand";
import { ApiError, client, errorMessage, setApiCompany, unwrap, type Schemas } from "../lib/api";
import type { Permission } from "../lib/permissions";

export type SessionUser = Schemas["UserOut"];
export type SessionCompany = Schemas["CompanyOut"];
export type Membership = Schemas["MembershipOut"];

/** `idle`: nothing loaded yet. `loading`, `ready` and `failed` follow the request for the account. */
export type SessionStatus = "idle" | "loading" | "ready" | "failed";

/** What the sign-in provider offers the rest of the app. Set by the sign-in layer. */
export interface AccountActions {
  signOut: () => void;
  manageAccount: () => void;
}

interface SessionState {
  status: SessionStatus;
  error: string | null;
  /** The API's code for the failure, e.g. "unauthorized". */
  errorCode: string | null;
  user: SessionUser | null;
  memberships: Membership[];
  companyId: string | null;
  account: AccountActions | null;

  load: () => Promise<void>;
  /** Reads the account again without leaving the screen: a role changed, or a company was left. */
  refresh: () => Promise<void>;
  switchCompany: (companyId: string) => void;
  createCompany: (name: string) => Promise<Membership>;
  setAccount: (account: AccountActions | null) => void;
  /** Forget the signed-in user, on sign-out. */
  clear: () => void;
}

const COMPANY_KEY = "opsdesk-company";

function remembered(): string | null {
  try {
    return window.localStorage.getItem(COMPANY_KEY);
  } catch {
    return null;
  }
}

function remember(companyId: string | null) {
  try {
    if (companyId) window.localStorage.setItem(COMPANY_KEY, companyId);
    else window.localStorage.removeItem(COMPANY_KEY);
  } catch {
    // Storage is blocked: the choice lasts until the page reloads.
  }
}

/** The remembered company if the user is still in it, else their first one. */
function pick(memberships: Membership[], preferred: string | null): string | null {
  const match = memberships.find((m) => m.company.id === preferred);
  return (match ?? memberships[0])?.company.id ?? null;
}

export const useSession = create<SessionState>()((set, get) => ({
  status: "idle",
  error: null,
  errorCode: null,
  user: null,
  memberships: [],
  companyId: null,
  account: null,

  load: async () => {
    set({ status: "loading", error: null, errorCode: null });
    try {
      const me = await unwrap(client.GET("/api/v1/me"));
      const companyId = pick(me.memberships, get().companyId ?? remembered());
      setApiCompany(companyId);
      remember(companyId);
      set({ status: "ready", user: me.user, memberships: me.memberships, companyId });
    } catch (error) {
      set({ status: "failed", error: errorMessage(error), errorCode: error instanceof ApiError ? error.code : null });
    }
  },

  refresh: async () => {
    if (get().status !== "ready") return;
    try {
      const me = await unwrap(client.GET("/api/v1/me"));
      const companyId = pick(me.memberships, get().companyId);
      setApiCompany(companyId);
      remember(companyId);
      set({ user: me.user, memberships: me.memberships, companyId });
    } catch {
      // Not now. The next request says so if the session itself is gone.
    }
  },

  switchCompany: (companyId) => {
    if (!get().memberships.some((m) => m.company.id === companyId)) return;
    setApiCompany(companyId);
    remember(companyId);
    set({ companyId });
  },

  createCompany: async (name) => {
    const membership = await unwrap(client.POST("/api/v1/companies", { body: { name } }));
    set((s) => ({ memberships: [...s.memberships, membership] }));
    get().switchCompany(membership.company.id);
    return membership;
  },

  setAccount: (account) => set({ account }),

  clear: () => {
    setApiCompany(null);
    set({ status: "idle", error: null, errorCode: null, user: null, memberships: [], companyId: null });
  },
}));

/** The membership for the company the user is working in. Null until the account has loaded. */
export function useMembership(): Membership | null {
  return useSession((s) => s.memberships.find((m) => m.company.id === s.companyId) ?? null);
}

/**
 * Whether the signed-in user may do something in the active company. Use it to hide controls;
 * the API checks every request again.
 */
export function useCan(permission: Permission): boolean {
  return useSession((s) => {
    const membership = s.memberships.find((m) => m.company.id === s.companyId);
    return membership?.permissions.includes(permission) ?? false;
  });
}
