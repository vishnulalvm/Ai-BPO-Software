import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CloudOff } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { EmptyState } from "../components/Common";
import { Button } from "../components/ui/Button";
import { errorMessage } from "../lib/api";
import { useMembership, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { toWorkspace } from "./adapt";
import { followCompany } from "./live";
import { workspaceQuery } from "./workspace";

/**
 * Loads the active company's data, then shows the screens. While it loads, and when it cannot,
 * the screens are replaced by a status the person can act on.
 */
export function WorkspaceGate({ children }: { children: ReactNode }) {
  const user = useSession((s) => s.user);
  const membership = useMembership();
  const companyId = membership?.company.id ?? "";
  const loadedId = useStore((s) => s.workspaceId);
  const hydrate = useStore((s) => s.hydrate);
  const { data, error, isFetching, refetch } = useQuery({ ...workspaceQuery(companyId), enabled: Boolean(companyId) });

  // The fetched data becomes the store's working copy. `data` keeps its identity until a new fetch succeeds.
  useEffect(() => {
    if (data && user && membership) hydrate(membership.company.id, toWorkspace(data, user, membership));
    // The role may change while the data stays the same; the company's data does not depend on it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, hydrate]);

  // An action found the server holding something else than the screen shows (someone else changed it):
  // fetch the company's data again, with the task logs and chats that were opened. The screens stay up.
  const queryClient = useQueryClient();
  const reloads = useStore((s) => s.reloads);
  const seen = useRef(reloads);
  useEffect(() => {
    if (reloads === seen.current) return;
    seen.current = reloads;
    if (companyId) void queryClient.invalidateQueries({ queryKey: ["company", companyId] });
  }, [reloads, companyId, queryClient]);

  // Live updates start from the stream position that was read just before the data: nothing falls in between.
  // A later reload of the data does not restart them: what the stream sends again is only read again.
  const loaded = loadedId === companyId && Boolean(companyId);
  const position = data?.position;
  useEffect(() => {
    if (!loaded || position === undefined) return;
    return followCompany(position);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded, companyId]);

  if (loaded) return children;

  const name = membership?.company.name ?? "your company";
  if (error && !isFetching) {
    return (
      <div className="flex h-full items-center justify-center bg-paper p-6">
        <div role="alert" className="rounded-xl border border-line bg-surface">
          <EmptyState
            icon={<CloudOff />}
            title={`We couldn't load ${name}`}
            body={errorMessage(error)}
            action={
              <Button variant="primary" onClick={() => void refetch()}>
                Try again
              </Button>
            }
          />
          {import.meta.env.DEV && (
            <p className="border-t border-line px-6 py-3 text-center text-caption text-ink-2">
              Developer note: the API runs with <span className="mono">just api</span>.
            </p>
          )}
        </div>
      </div>
    );
  }
  return (
    <div className="flex h-full items-center justify-center bg-paper p-6">
      <p role="status" className="text-body text-ink-2">
        Loading {name}…
      </p>
    </div>
  );
}
