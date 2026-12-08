/**
 * Sign-in is on when a Clerk publishable key is set. Without one the app runs in demo mode: no sign-in,
 * every control available, data kept in this browser. That keeps `just dev`, the tests and CI free of secrets.
 */
export const CLERK_PUBLISHABLE_KEY: string | undefined = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY || undefined;

export const AUTH_ENABLED = Boolean(CLERK_PUBLISHABLE_KEY);
