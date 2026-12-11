/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Clerk publishable key (pk_test_… or pk_live_…). Leave unset to run in demo mode. */
  readonly VITE_CLERK_PUBLISHABLE_KEY?: string;
  /** The API's address, for a build that is not served from the API's own site: the desktop app. */
  readonly VITE_API_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
