/**
 * Sign-in is on when a Clerk publishable key is set. Without one the app sends no token, and the API signs
 * every request in as its development user (`OPSDESK_DEV_LOGIN_EMAIL`, local and test only). That keeps
 * `just dev`, the tests and CI free of secrets.
 */
export const CLERK_PUBLISHABLE_KEY: string | undefined = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY || undefined;

export const AUTH_ENABLED = Boolean(CLERK_PUBLISHABLE_KEY);
