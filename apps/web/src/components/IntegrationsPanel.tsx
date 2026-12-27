import { Check, CircleAlert, CircleCheck, Copy, MonitorCog, Wrench, X } from "lucide-react";
import { useEffect, useState } from "react";
import { cn, relative } from "../lib/format";
import { navigate, useRoute } from "../lib/route";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Integration, OfficeComputer, PairingCode } from "../types";
import { rememberWay } from "../lib/servers";
import { ConfirmDialog } from "./Common";
import { McpServers } from "./McpServers";
import { TOOL_COLOR, TOOL_ICON, TOOL_STATUS as STATUS } from "./Tools";
import { Button } from "./ui/Button";
import { Modal } from "./ui/Overlay";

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

/** What a row that the office computer brings says in place of a button: what to do, and where. */
function throughComputer(integration: Integration, office: OfficeComputer | null): string | null {
  if (integration.status !== "not_connected") return null;
  if (!office) return "Connects through the office computer. Pair one above.";
  if (integration.kind === "tally") return `Tally is not set up on ${office.name} yet. Run “opsdesk-connector tally” there.`;
  return `No folder is shared on ${office.name} yet. Run “opsdesk-connector folder add NAME PATH” there.`;
}

/** A command to type at the office computer, with a button that copies it. */
function Command({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <div className="mt-2 flex items-start gap-2 rounded-md border border-line bg-paper px-3 py-2">
      <code className="min-w-0 flex-1 font-mono text-caption break-all whitespace-pre-wrap text-ink">{text}</code>
      <button
        type="button"
        aria-label={copied ? "Copied" : label}
        title={copied ? "Copied" : label}
        onClick={() => void navigator.clipboard?.writeText(text).then(() => setCopied(true))}
        className="flex size-6 shrink-0 items-center justify-center rounded-md text-ink-2 hover:bg-surface hover:text-ink"
      >
        {copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
      </button>
    </div>
  );
}

/**
 * Pairing: a code from here is typed into Opsdesk Connector on the office computer. The dialog stays open
 * and says so when the computer has paired, which this browser learns from the live updates.
 */
function PairDialog({ office, onClose }: { office: OfficeComputer | null; onClose: () => void }) {
  const newCode = useStore((s) => s.newPairingCode);
  // The computer that was paired when the dialog opened, if any: a different one means this pairing worked.
  const [before] = useState(() => (office ? `${office.id} ${office.pairedAt}` : ""));
  const [code, setCode] = useState<PairingCode | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);
  const paired = office !== null && `${office.id} ${office.pairedAt}` !== before;

  // Asked for when the dialog opens, and again when the person wants a new one. A code that arrives after
  // a newer one was asked for is dropped: the server has ended it already.
  const [round, setRound] = useState(0);
  useEffect(() => {
    let stale = false;
    void newCode().then((saved) => {
      if (stale) return;
      if (saved.ok) setCode(saved.value);
      else setProblem(saved.message);
    });
    return () => {
      stale = true;
    };
  }, [newCode, round]);

  const again = () => {
    setProblem(null);
    setExpired(false);
    setCode(null);
    setRound((n) => n + 1);
  };

  useEffect(() => {
    if (!code) return;
    const timer = setTimeout(() => setExpired(true), Math.max(new Date(code.expiresAt).getTime() - Date.now(), 0));
    return () => clearTimeout(timer);
  }, [code]);

  const server = globalThis.location?.origin ?? "";

  return (
    <Modal
      title="Pair the office computer"
      description="Do this at the computer where Tally runs. It needs Opsdesk Connector installed."
      onClose={onClose}
      footer={<Button onClick={onClose}>{paired ? "Done" : "Close"}</Button>}
    >
      {paired ? (
        <div role="status" className="flex items-start gap-2.5 rounded-lg bg-ok-soft px-3.5 py-3 text-label font-normal text-ink">
          <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden="true" />
          <div className="min-w-0">
            <p>{office.name} is paired.</p>
            <p className="mt-1 text-caption text-ink-2">
              Next, at that computer: set up Tally, share the folders agents may use, then start the connector.
            </p>
            <Command
              text={"opsdesk-connector tally\nopsdesk-connector folder add Invoices PATH\nopsdesk-connector run"}
              label="Copy the commands"
            />
          </div>
        </div>
      ) : (
        <>
          {office && (
            <p className="mb-4 flex items-start gap-2 rounded-md bg-warn-soft px-2.5 py-2 text-caption text-ink">
              <CircleAlert className="mt-px size-3.5 shrink-0 text-warn" aria-hidden="true" />A company has one office computer. The one you
              pair now takes the place of {office.name}.
            </p>
          )}
          {problem && (
            <div role="alert" className="rounded-lg bg-bad-soft px-3.5 py-3 text-label font-normal text-ink">
              <p>{problem}</p>
              <Button size="sm" className="mt-2" onClick={again}>
                Try again
              </Button>
            </div>
          )}
          {!problem && !code && <p className="text-caption text-ink-2">Getting a code…</p>}
          {code && expired && (
            <div role="alert" className="rounded-lg bg-paper-2 px-3.5 py-3 text-label font-normal text-ink">
              <p>This code has run out. A code works for 10 minutes.</p>
              <Button size="sm" variant="primary" className="mt-2" onClick={again}>
                Get a new code
              </Button>
            </div>
          )}
          {code && !expired && (
            <>
              <p className="text-caption text-ink-2">Pairing code</p>
              <p className="mt-1 font-mono text-title tracking-widest text-ink" data-testid="pairing-code">
                {code.code}
              </p>
              <p className="mt-1 text-caption text-ink-2">
                Works once, for 10 minutes. Anyone who has it can pair a computer, so do not send it on.
              </p>
              <p className="mt-5 text-label text-ink">Run this at the office computer</p>
              <Command text={`opsdesk-connector pair ${code.code} --server ${server}`} label="Copy the command" />
              <p className="mt-4 text-caption text-ink-3" role="status">
                Waiting for the computer. This dialog says so when it has paired.
              </p>
            </>
          )}
        </>
      )}
    </Modal>
  );
}

/**
 * Setting up an app that the office computer brings (Tally, local folders), wherever the app is shown:
 * pairing starts here, and what is left to do at the computer is said with its command. For people who
 * may manage connections.
 */
export function OfficeSetup({ app }: { app: Integration }) {
  const office = useStore((s) => s.office);
  const [pairing, setPairing] = useState(false);
  if (app.status === "connected") return null;
  const tally = app.kind === "tally";

  return (
    <>
      {/* First, and so in the same place whether a computer is paired or not: the dialog stays open while one pairs. */}
      {pairing && <PairDialog office={office} onClose={() => setPairing(false)} />}
      {!office ? (
        <>
          <p className="text-caption text-ink-2">
            {app.name} {tally ? "is" : "are"} reached through a computer at your office. Pair it once, and Tally and local folders both come
            through it.
          </p>
          <Button size="sm" variant="primary" className="self-start" onClick={() => setPairing(true)}>
            Set up {app.name}
          </Button>
        </>
      ) : (
        <>
          {!office.online && (
            <p className="text-caption text-warn">
              {office.name} is offline. Check that it is switched on and that Opsdesk Connector is running on it.
            </p>
          )}
          {app.note && <p className="text-caption text-warn">{app.note}</p>}
          {app.status === "not_connected" && (
            <div>
              <p className="text-caption text-ink-2">
                {tally
                  ? `Tally is not set up on ${office.name} yet. Run this at that computer:`
                  : `No folder is shared on ${office.name} yet. Run this at that computer, with a name for the folder and where it is:`}
              </p>
              <Command text={tally ? "opsdesk-connector tally" : "opsdesk-connector folder add NAME PATH"} label="Copy the command" />
            </div>
          )}
          <button
            type="button"
            className="self-start text-caption font-medium text-accent hover:underline"
            onClick={() => setPairing(true)}
          >
            Pair another computer
          </button>
        </>
      )}
    </>
  );
}

/** The office computer: whether one is paired, how it is, and pairing or removing it. */
function OfficeCard({ canManage }: { canManage: boolean }) {
  const office = useStore((s) => s.office);
  const remove = useStore((s) => s.removeOffice);
  const [pairing, setPairing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [removing, setRemoving] = useState(false);
  const about = office ? [office.version && `Connector ${office.version}`, office.platform].filter(Boolean).join(" · ") : "";

  const end = async () => {
    setRemoving(true);
    await remove();
    setRemoving(false);
  };

  return (
    <section aria-labelledby="office-computer" className="mb-6 rounded-lg border border-line bg-paper px-4 py-4">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-surface text-ink-2" aria-hidden="true">
          <MonitorCog className="size-5" strokeWidth={2} />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <h3 id="office-computer" className="text-label text-ink">
              Office computer
            </h3>
            {office && (
              <span
                className={cn(
                  "rounded-full px-2 py-0.5 text-caption font-medium",
                  office.online ? "bg-ok-soft text-ok" : "bg-warn-soft text-warn",
                )}
              >
                {office.online ? "Online" : "Offline"}
              </span>
            )}
          </div>
          {!office ? (
            <p className="mt-1 max-w-[65ch] text-caption text-ink-2">
              Tally and local folders are reached through a computer at your office that runs Opsdesk Connector. It only calls out to
              Opsdesk, so nothing has to be opened in your network.
            </p>
          ) : (
            <>
              <p className="mt-1 text-caption break-words text-ink">
                <span className="font-medium">{office.name}</span>
                {about && <span className="text-ink-3"> · {about}</span>}
              </p>
              {!office.online && (
                <p className="mt-2 flex max-w-[65ch] items-start gap-2 rounded-md bg-warn-soft px-2.5 py-2 text-caption text-ink">
                  <CircleAlert className="mt-px size-3.5 shrink-0 text-warn" aria-hidden="true" />
                  {office.lastSeenAt ? `Last heard from ${relative(office.lastSeenAt)}. ` : "It has not been heard from yet. "}
                  Check that it is switched on and online, and that Opsdesk Connector is running on it.
                </p>
              )}
              <dl className="mt-3 grid max-w-[65ch] grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-caption">
                <dt className="text-ink-3">Tally</dt>
                <dd className="min-w-0 break-words text-ink-2">
                  {!office.tally ? "Not set up on this computer" : (office.tally.problem ?? office.tally.company ?? "Running")}
                </dd>
                <dt className="text-ink-3">Folders</dt>
                <dd className="min-w-0 break-words text-ink-2">
                  {office.folders.length === 0
                    ? "None shared"
                    : office.folders.map((folder) => (folder.problem ? `${folder.name} (not reachable)` : folder.name)).join(", ")}
                </dd>
              </dl>
            </>
          )}
        </div>
        {canManage && (
          <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
            <Button variant={office ? "secondary" : "primary"} size="sm" onClick={() => setPairing(true)}>
              {office ? "Pair another computer" : "Pair a computer"}
            </Button>
            {office && (
              <Button size="sm" disabled={removing} onClick={() => setConfirming(true)}>
                {removing ? "Removing…" : "Remove computer"}
              </Button>
            )}
          </div>
        )}
      </div>
      {pairing && <PairDialog office={office} onClose={() => setPairing(false)} />}
      {confirming && office && (
        <ConfirmDialog
          title={`Remove ${office.name}?`}
          body="Opsdesk stops working with this computer at once. Tally and local folders read “Not connected”, and an agent that needs them says so at its next step. Nothing is deleted on the computer."
          confirmLabel="Remove computer"
          danger
          onConfirm={() => void end()}
          onClose={() => setConfirming(false)}
        />
      )}
    </section>
  );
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
  const office = useStore((s) => s.office);
  // Brought by the office computer: there is no sign-in to begin here, and nothing to disconnect by itself.
  const byComputer = integration.way === "computer";
  const how = byComputer ? throughComputer(integration, office) : null;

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
            {byComputer
              ? integration.kind === "tally"
                ? "Books: "
                : "Folders: "
              : integration.status === "connected"
                ? "Connected as "
                : "Account: "}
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
        {how && <p className="mt-3 max-w-[65ch] text-caption text-ink-3">{how}</p>}
      </div>
      {canManage && !byComputer && (integration.connectable || live) && (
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
      {integrations.some((one) => one.way === "computer") && <OfficeCard canManage={canManage} />}
      {integrations.length === 0 ? (
        <p className="text-caption text-ink-2">Nothing can be connected yet.</p>
      ) : (
        <ul className="divide-y divide-line">
          {integrations.map((integration) => (
            <Row key={integration.id} integration={integration} canManage={canManage} />
          ))}
        </ul>
      )}
      <section aria-labelledby="mcp-servers" className="mt-6 border-t border-line pt-6">
        <h3 id="mcp-servers" className="text-label text-ink">
          MCP servers
        </h3>
        <p className="mt-1 mb-4 max-w-[65ch] text-caption text-ink-2">
          Tools of other services, over MCP. An agent has the servers that are ticked for it, in its settings under Tools and MCP.
        </p>
        <McpServers
          onLeave={(address) => {
            rememberWay("/settings?section=integrations");
            window.location.assign(address);
          }}
        />
      </section>
    </div>
  );
}
