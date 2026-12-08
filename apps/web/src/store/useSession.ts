import { create } from "zustand";
import { api, errorMessage, setApiCompany } from "../lib/api";
import { AUTH_ENABLED } from "../lib/auth";
import type { Permission, Role } from "../lib/permissions";

export interface SessionUser {
  id: string;
  email: string;
  name: string;
}

export interface SessionCompany {
  id: string;
  slug: string;
  name: string;
  industry: string;
  location: string;
  timezone: string;
  currency: string;
  locale: string;
}

export interface Membership {
  company: SessionCompany;
  role: Role;
  title: string;
  permissions: Permission[];
}

interface Me {
  user: SessionUser;
  memberships: Membership[];
}

/**
 * `demo`: sign-in is off, every control is available.
 * `idle`: signed in, nothing loaded yet. `loading`, `ready` and `failed` follow the first request.
 */
export type SessionStatus = "demo" | "idle" | "loading" | "ready" | "failed";

/** What the sign-in provider offers the rest of the app. Set by the sign-in layer. */
export interface AccountActions {
  signOut: () => void;
  manageAccount: () => void;
}

interface SessionState {
  status: SessionStatus;
  error: string | null;
  user: SessionUser | null;
  memberships: Membership[];
  companyId: string | null;
  account: AccountActions | null;

  load: () => Promise<void>;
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
  status: AUTH_ENABLED ? "idle" : "demo",
  error: null,
  user: null,
  memberships: [],
  companyId: null,
  account: null,

  load: async () => {
    set({ status: "loading", error: null });
    try {
      const me = await api<Me>("/me");
      const companyId = pick(me.memberships, get().companyId ?? remembered());
      setApiCompany(companyId);
      remember(companyId);
      set({ status: "ready", user: me.user, memberships: me.memberships, companyId });
    } catch (error) {
      set({ status: "failed", error: errorMessage(error) });
    }
  },

  switchCompany: (companyId) => {
    if (!get().memberships.some((m) => m.company.id === companyId)) return;
    setApiCompany(companyId);
    remember(companyId);
    set({ companyId });
  },

  createCompany: async (name) => {
    const membership = await api<Membership>("/companies", { method: "POST", body: { name } });
    set((s) => ({ memberships: [...s.memberships, membership] }));
    get().switchCompany(membership.company.id);
    return membership;
  },

  setAccount: (account) => set({ account }),

  clear: () => {
    setApiCompany(null);
    set({ status: AUTH_ENABLED ? "idle" : "demo", error: null, user: null, memberships: [], companyId: null });
  },
}));

/** The membership for the company the user is working in. Null in demo mode. */
export function useMembership(): Membership | null {
  return useSession((s) => s.memberships.find((m) => m.company.id === s.companyId) ?? null);
}

/**
 * Whether the signed-in user may do something in the active company. Use it to hide controls;
 * the API checks every request again. Always true in demo mode.
 */
export function useCan(permission: Permission): boolean {
  return useSession((s) => {
    if (s.status === "demo") return true;
    const membership = s.memberships.find((m) => m.company.id === s.companyId);
    return membership?.permissions.includes(permission) ?? false;
  });
}
