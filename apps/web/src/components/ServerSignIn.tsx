import { useEffect, useRef } from "react";
import { toServer } from "../api/adapt";
import { endServerSignIn } from "../api/writes";
import { errorMessage } from "../lib/api";
import { pluralize } from "../lib/format";
import { replaceRoute } from "../lib/route";
import { wayBack } from "../lib/servers";
import { useStore } from "../store/useStore";

/**
 * Back from the sign-in page of an MCP server. What it answered is given to the server here, where the person
 * is signed in, and they go on where they were. The answer works once and does not stay in the address.
 */
export function ServerSignIn({ answer }: { answer: string }) {
  const toast = useStore((s) => s.toast);
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current) return;
    asked.current = true;
    const back = (message: string, tone?: "failure") => {
      toast(message, tone);
      replaceRoute(wayBack());
    };
    endServerSignIn(answer).then(
      (server) => {
        const { name, tools } = toServer(server);
        back(`Signed in to ${name}. It offers ${pluralize(tools.length, "tool")}.`);
      },
      (failure: unknown) => back(errorMessage(failure), "failure"),
    );
  }, [answer, toast]);

  return (
    <p role="status" className="p-6 text-body text-ink-2">
      Finishing the sign-in…
    </p>
  );
}
