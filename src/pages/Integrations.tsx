import { BookOpenText, Contact, Database, FileSpreadsheet, FolderOpen, Info, LoaderCircle, Mail, Sheet, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { PageHeader } from "../components/Common";
import { Button } from "../components/ui/Button";
import { Field, TextInput } from "../components/ui/Fields";
import { Modal } from "../components/ui/Overlay";
import { cn, pluralize, relative } from "../lib/format";
import { useStore } from "../store/useStore";
import type { Integration, IntegrationKind, IntegrationStatus } from "../types";

const ICON: Record<IntegrationKind, LucideIcon> = {
  gmail: Mail,
  sheets: Sheet,
  excel: FileSpreadsheet,
  tally: BookOpenText,
  erp: Database,
  crm: Contact,
  folders: FolderOpen,
};

const ACCOUNT_LABEL: Record<IntegrationKind, { label: string; placeholder: string }> = {
  gmail: { label: "Mailbox", placeholder: "accounts@northstar.example" },
  sheets: { label: "Google account", placeholder: "ops@northstar.example" },
  excel: { label: "Microsoft account", placeholder: "ops@northstar.example" },
  tally: { label: "Company file", placeholder: "Northstar Distribution FY 26-27" },
  erp: { label: "ERP address", placeholder: "erp.northstar.example" },
  crm: { label: "CRM workspace", placeholder: "Northstar sales workspace" },
  folders: { label: "Folder path", placeholder: "/Shared/Invoices inbox" },
};

const STATUS: Record<IntegrationStatus, { label: string; dot: string; text: string }> = {
  connected: { label: "Connected", dot: "bg-ok", text: "text-ok" },
  not_connected: { label: "Not connected", dot: "bg-line-2", text: "text-ink-2" },
  attention: { label: "Needs attention", dot: "bg-bad", text: "font-medium text-bad" },
};

function IntegrationCard({ integration, usedBy, onOpen }: { integration: Integration; usedBy: number; onOpen: () => void }) {
  const Icon = ICON[integration.kind];
  const status = STATUS[integration.status];
  return (
    <article className="flex flex-col rounded-lg border border-line bg-surface p-4">
      <div className="flex items-start gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-md border border-line bg-paper text-ink" aria-hidden="true">
          <Icon className="size-4.5" />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="text-heading">{integration.name}</h2>
          <p className={cn("mt-0.5 flex items-center gap-1.5 text-caption", status.text)}>
            <span className={cn("size-1.5 rounded-full", status.dot)} aria-hidden="true" />
            {status.label}
          </p>
        </div>
      </div>
      <p className="mt-3 text-label font-normal text-ink-2">{integration.description}</p>

      <div className="mt-3 min-h-10 text-caption text-ink-2">
        {integration.status === "attention" && integration.note ? (
          <p className="text-bad">{integration.note}</p>
        ) : integration.account ? (
          <>
            <p className="truncate text-ink">{integration.account}</p>
            {integration.lastSyncAt && <p>Last synced {relative(integration.lastSyncAt).toLowerCase()}</p>}
          </>
        ) : (
          <p>Connect it to make it available to agents.</p>
        )}
      </div>

      <div className="mt-4 flex items-center justify-between gap-3 border-t border-line pt-3">
        <span className="text-caption text-ink-2">{usedBy ? `Used by ${pluralize(usedBy, "agent")}` : "Not used by any agent"}</span>
        <Button size="sm" variant={integration.status === "connected" ? "secondary" : "primary"} onClick={onOpen}>
          {integration.status === "connected" ? "Manage" : integration.status === "attention" ? "Reconnect" : "Connect"}
        </Button>
      </div>
    </article>
  );
}

function IntegrationSetupModal({ integration, onClose }: { integration: Integration; onClose: () => void }) {
  const setIntegration = useStore((s) => s.setIntegration);
  const field = ACCOUNT_LABEL[integration.kind];
  const [account, setAccount] = useState(integration.account ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const connected = integration.status === "connected";

  const connect = () => {
    if (!account.trim()) {
      setError(`Enter the ${field.label.toLowerCase()} to connect, for example ${field.placeholder}.`);
      return;
    }
    setBusy(true);
    // A short pause stands in for the sign-in round trip. Nothing leaves the browser.
    timer.current = window.setTimeout(() => {
      setIntegration(
        integration.id,
        { status: "connected", account: account.trim(), lastSyncAt: new Date().toISOString(), note: undefined },
        `${integration.name} connected (demo)`,
      );
      onClose();
    }, 900);
  };

  const disconnect = () => {
    setIntegration(integration.id, { status: "not_connected", account: undefined, lastSyncAt: undefined, note: undefined }, `${integration.name} disconnected`, "info");
    onClose();
  };

  return (
    <Modal
      title={connected ? `Manage ${integration.name}` : integration.status === "attention" ? `Reconnect ${integration.name}` : `Connect ${integration.name}`}
      description={integration.description}
      onClose={onClose}
      footer={
        <>
          {connected && (
            <Button variant="danger" className="me-auto" onClick={disconnect} disabled={busy}>
              Disconnect {integration.name}
            </Button>
          )}
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" onClick={connect} disabled={busy} icon={busy ? <LoaderCircle className="size-4 animate-spin" /> : undefined}>
            {busy ? "Connecting…" : connected ? "Save connection" : integration.status === "attention" ? "Reconnect" : "Connect"}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div className="flex items-start gap-2.5 rounded-md border border-line bg-paper px-3 py-2.5">
          <Info className="mt-0.5 size-4 shrink-0 text-ink-2" aria-hidden="true" />
          <p className="text-caption text-ink-2">
            <span className="font-medium text-ink">This is a mock setup.</span> No sign-in window opens, no credentials are stored and nothing connects to {integration.name}. Only the status in this prototype changes.
          </p>
        </div>

        {integration.status === "attention" && integration.note && <p className="text-label font-normal text-bad">{integration.note}</p>}

        <Field label={field.label} hint="Any value works in the demo.">
          {(id) => (
            <>
              <TextInput
                id={id}
                data-autofocus
                value={account}
                placeholder={field.placeholder}
                aria-invalid={Boolean(error)}
                disabled={busy}
                onChange={(e) => {
                  setAccount(e.target.value);
                  setError("");
                }}
              />
              {error && <p className="text-caption text-bad">{error}</p>}
            </>
          )}
        </Field>

        <div>
          <p className="text-label">Agents would be able to</p>
          <ul className="mt-1.5 divide-y divide-line border-y border-line">
            {integration.permissions.map((permission) => (
              <li key={permission} className="py-2 text-label font-normal text-ink-2">
                {permission}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Modal>
  );
}

export function Integrations() {
  const integrations = useStore((s) => s.integrations);
  const agents = useStore((s) => s.agents);
  const [openId, setOpenId] = useState<string | null>(null);
  const open = integrations.find((i) => i.id === openId);
  const connected = integrations.filter((i) => i.status === "connected").length;
  const attention = integrations.filter((i) => i.status === "attention").length;

  return (
    <div className="mx-auto max-w-340 space-y-5 px-4 py-6 sm:px-6">
      <PageHeader
        title="Integrations"
        summary={`${connected} of ${integrations.length} connected${attention ? `, ${attention} ${attention === 1 ? "needs" : "need"} attention` : ""}. These are the systems agents read from and write to.`}
      />

      <div className="flex items-start gap-2.5 rounded-lg border border-line bg-surface px-4 py-3">
        <Info className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden="true" />
        <p className="text-label font-normal text-ink-2">
          <span className="font-medium text-ink">No real integration takes place in this prototype.</span> Connection states are demo data, and connecting only changes what you see here.
        </p>
      </div>

      <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(min(100%,18.5rem),1fr))]">
        {integrations.map((integration) => (
          <IntegrationCard
            key={integration.id}
            integration={integration}
            usedBy={agents.filter((a) => a.enabled && a.tools.includes(integration.id)).length}
            onOpen={() => setOpenId(integration.id)}
          />
        ))}
      </div>

      {open && <IntegrationSetupModal key={open.id} integration={open} onClose={() => setOpenId(null)} />}
    </div>
  );
}
