import { QueryClient } from "@tanstack/react-query";
import { ApiError } from "../lib/api";

/** Retry what might pass next time (no connection, a server fault). An answer like 403 or 404 will not change. */
function shouldRetry(failures: number, error: unknown) {
  const transient = error instanceof ApiError && (error.status === 0 || error.status >= 500);
  return transient && failures < 2;
}

export const createQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: { retry: shouldRetry, refetchOnWindowFocus: false, refetchOnReconnect: false },
    },
  });
