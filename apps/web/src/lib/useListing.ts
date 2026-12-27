import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "./api";

/** A list that a screen reads itself, because the store does not hold it. */
export type Listing<T> = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; value: T };

/**
 * Reads a list when the screen opens, when `changes` goes up (the store counts what changed elsewhere) and
 * when `reload` is called. `read` has to be the same function each time: define it outside the component.
 */
export function useListing<T>(read: () => Promise<T>, changes: number) {
  const [listing, setListing] = useState<Listing<T>>({ state: "loading" });
  const [round, setRound] = useState(0);
  useEffect(() => {
    let stale = false;
    read().then(
      (value) => {
        if (!stale) setListing({ state: "ready", value });
      },
      (failure: unknown) => {
        if (!stale) setListing({ state: "failed", message: errorMessage(failure) });
      },
    );
    return () => {
      stale = true;
    };
  }, [read, round, changes]);
  return {
    listing,
    reload: useCallback(() => setRound((n) => n + 1), []),
    /** Shows a change that was saved from here at once. What the server holds comes with the next read. */
    patch: useCallback(
      (change: (value: T) => T) => setListing((now) => (now.state === "ready" ? { state: "ready", value: change(now.value) } : now)),
      [],
    ),
  };
}
