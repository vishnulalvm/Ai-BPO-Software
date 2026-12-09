import { CircleAlert, CircleCheck, Wrench, X } from "lucide-react";
import { useEffect, useState } from "react";
import { cn, relative } from "../lib/format";
import { navigate, useRoute } from "../lib/route";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Integration } from "../types";
import { ConfirmDialog } from "./Common";
import { TOOL_COLOR, TOOL_ICON } from "./Tools";
import { Button } from "./ui/Button";

const STATUS: Record<Integration["status"], { label: string; className: string }> = {
  connected: { label: "Connected", className: "bg-ok-soft text-ok" },
  attention: { label: "Needs attention", className: "bg-warn-soft text-warn" },
  not_connected: { label: "Not connected", className: "bg-paper-2 text-ink-2" },
};

/**
 * How a try to connect ended. The provider sends the person back with one of these words in the address
 * (`?connect=`); the sentence is chosen here, so nothing in an address is shown as it came.
 */
function outcome(result: string, name: string): { good: boolean; text: string } | null {
  switch (result) {
    case "connected":
      return { good: true, text: `${name} is connected. Agents that use it can work with it from their next step.` };
    case "denied":
      return { good: false, text: `${name} was not connected: the sign-in was cancelled. Connect it when you are ready.` };
    case "partial":
      return {
        good: false,
        text: `${name} was not connected: some of the permissions were left out. Connect again and allow everything in the list.`,
      };
    case "expired":
      return { good: false, text: "That sign-in took longer than 10 minutes, or was not started here. Connect again." };
    case "forbidden":
      return { good: false, text: "Your role no longer allows connecting integrations. Ask an admin or an owner." };
    case "failed":
      return { good: false, text: `${name} could not be connected. Try again in a minute.` };
    default:
      return null;
  }
}

function Row({ integration, canManage }: { integration: Integration; canManage: boolean }) {
  const connect = useStore((s) => s.connectIntegration);
  const disconnect = useStore((s) => s.disconnectIntegration);
  const [leaving, setLeaving] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [ending, setEnding] = useState(false);
  const Icon = TOOL_ICON[integration.kind] ?? Wrench;
  const color = TOOL_COLOR[integration.kind] ?? "#5d6b7e";
  const status = STATUS[integration.status];
  const live = integration.status !== "not_connected";

  const begin = async () => {
    setLeaving(true);
    const saved = await connect(integration.id);
    // The provider's own sign-in page. The person comes back to this screen.
    if (saved.ok) window.location.assign(saved.value);
    else setLeaving(false);
  };

  const end = async () => {
    setEnding(true);
    await disconnect(integration.id);
    setEnding(false);
  };

  return (
    <li className="flex flex-col gap-4 py-5 first:pt-0 last:pb-0 sm:flex-row sm:items-start">
      <span
        className="flex size-10 shrink-0 items-center justify-center rounded-lg"
        style={{ background: `${color}1a`, color }}
        aria-hidden="true"
      >
        <Icon className="size-5" strokeWidth={2} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <h3 className="text-label text-ink">{integration.name}</h3>
          <span className={cn("rounded-full px-2 py-0.5 text-caption font-medium", status.className)}>{status.label}</span>
        </div>
        <p className="mt-1 max-w-[65ch] text-caption text-ink-2">{integration.description}</p>
        {integration.account && (
          <p className="mt-2 text-caption break-words text-ink">
            {integration.status === "connected" ? "Connected as " : "Account: "}
            <span className="font-medium">{integration.account}</span>
            {integration.lastSyncAt && <span className="text-ink-3"> · {relative(integration.lastSyncAt)}</span>}
          </p>
        )}
        {integration.note && (
          <p className="mt-2 flex max-w-[65ch] items-start gap-2 rounded-md bg-warn-soft px-2.5 py-2 text-caption text-ink">
            <CircleAlert className="mt-px size-3.5 shrink-0 text-warn" aria-hidden="true" />
            {integration.note}
          </p>
        )}
        {integration.permissions.length > 0 && (
          <div className="mt-3">
            <p className="text-caption text-ink-3">{live ? "Opsdesk may" : "When connected, Opsdesk may"}</p>
            <ul className="mt-1 list-disc space-y-0.5 ps-4 text-caption text-ink-2">
              {integration.permissions.map((permission) => (
                <li key={permission}>{permission}</li>
              ))}
            </ul>
          </div>
        )}
        {!integration.connectable && integration.setup && <p className="mt-3 max-w-[65ch] text-caption text-ink-3">{integration.setup}</p>}
      </div>
      {canManage && (integration.connectable || live) && (
        <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
          {integration.connectable && integration.status !== "connected" && (
            <Button variant="primary" size="sm" disabled={leaving} onClick={() => void begin()}>
              {leaving ? "Opening sign-in…" : live ? `Connect ${integration.name} again` : `Connect ${integration.name}`}
            </Button>
          )}
          {live && integration.connectable && (
            <Button size="sm" disabled={ending} onClick={() => setConfirming(true)}>
              {ending ? "Disconnecting…" : `Disconnect ${integration.name}`}
            </Button>
          )}
        </div>
      )}
      {confirming && (
        <ConfirmDialog
          title={`Disconnect ${integration.name}?`}
          body={`Opsdesk forgets its access to ${integration.account ?? "this account"}. An agent that needs ${integration.name} says so at its next step, and that step is not done until it is connected again.`}
          confirmLabel="Disconnect"
          danger
          onConfirm={() => void end()}
          onClose={() => setConfirming(false)}
        />
      )}
    </li>
  );
}

/** The accounts and systems agents work in: what each is, whether it is connected, and connecting it. */
export function IntegrationsPanel() {
  const integrations = useStore((s) => s.integrations);
  const canManage = useCan("integrations.manage");
  const { query } = useRoute();
  const result = query.get("connect");
  // Back from a provider's sign-in, which is a fresh load of the page: how it ended is said once.
  const [message, setMessage] = useState(() => {
    const name = integrations.find((one) => one.id === query.get("integration"))?.name ?? "The integration";
    return result ? outcome(result, name) : null;
  });

  // The words in the address have done their work. Without them a reload does not say it again.
  useEffect(() => {
    if (result) navigate("/settings?section=integrations");
  }, [result]);

  return (
    <div>
      {message && (
        <p
          role={message.good ? "status" : "alert"}
          className={cn(
            "mb-5 flex items-start gap-2.5 rounded-lg px-3.5 py-3 text-label font-normal text-ink",
            message.good ? "bg-ok-soft" : "bg-bad-soft",
          )}
        >
          {message.good ? (
            <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden="true" />
          ) : (
            <CircleAlert className="mt-0.5 size-4 shrink-0 text-bad" aria-hidden="true" />
          )}
          <span className="min-w-0 flex-1">{message.text}</span>
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => setMessage(null)}
            className="flex size-6 shrink-0 items-center justify-center rounded-full text-ink-2 hover:bg-surface hover:text-ink"
          >
            <X className="size-3.5" />
          </button>
        </p>
      )}
      {!canManage && (
        <p className="mb-5 rounded-lg border border-line bg-paper px-4 py-3 text-caption text-ink-2">
          You can see what is connected. Only admins and owners can connect or disconnect.
        </p>
      )}
      {integrations.length === 0 ? (
        <p className="text-caption text-ink-2">Nothing can be connected yet.</p>
      ) : (
        <ul className="divide-y divide-line">
          {integrations.map((integration) => (
            <Row key={integration.id} integration={integration} canManage={canManage} />
          ))}
        </ul>
      )}
    </div>
  );
}
