import { ChevronDown, CircleAlert, Ellipsis, KeyRound, Plug, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { toServer } from "../api/adapt";
import { addServer, beginServerSignIn, checkServer, removeServer, updateServer } from "../api/writes";
import { ApiError, client, errorMessage, unwrap } from "../lib/api";
import { cn, count, pluralize, relative } from "../lib/format";
import { SERVER_STATUS, USE_LABEL, saidToRead, usedTools } from "../lib/servers";
import { useListing } from "../lib/useListing";
import { useCan } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { ServerTool, ToolServer, ToolUse } from "../types";
import { ConfirmDialog, EmptyState, GoneChoices, ListingState } from "./Common";
import { Button, IconButton } from "./ui/Button";
import { Field, Select, TextInput } from "./ui/Fields";
import { Menu } from "./ui/Menu";
import { Modal } from "./ui/Overlay";

const readServers = async () => {
  const list = await unwrap(client.GET("/api/v1/mcp-servers"));
  return { servers: list.items.map(toServer), limit: list.limit, toolsLimit: list.toolsLimit };
};

/** Which box of a form a refusal is about, and what it says. */
function refusalOf(failure: unknown): { field: string; message: string } {
  const field = failure instanceof ApiError && typeof failure.problem.field === "string" ? failure.problem.field : "";
  return { field, message: errorMessage(failure) };
}

interface KeyFieldsProps {
  value: string;
  onChange: (key: string) => void;
  header: string;
  onHeader: (header: string) => void;
  refused: { field: string; message: string } | null;
}

/** The key a server asks for, and, folded away, the request header it goes in. */
function KeyFields({ value, onChange, header, onHeader, refused }: KeyFieldsProps) {
  const [more, setMore] = useState(false);
  return (
    <>
      <Field label="Key or token" hint="Made in your account at the service. Opsdesk encrypts it and never shows it again.">
        {(id) => (
          <>
            <TextInput
              id={id}
              type="password"
              autoComplete="off"
              value={value}
              aria-invalid={refused?.field === "key"}
              onChange={(e) => onChange(e.target.value)}
            />
            {refused?.field === "key" && (
              <p role="alert" className="text-caption text-bad">
                {refused.message}
              </p>
            )}
          </>
        )}
      </Field>
      {more || refused?.field === "header" ? (
        <Field label="Header the key goes in" optional hint="Only when the service's guide names one, such as X-API-Key.">
          {(id) => (
            <>
              <TextInput id={id} value={header} placeholder="Authorization" onChange={(e) => onHeader(e.target.value)} />
              {refused?.field === "header" && (
                <p role="alert" className="text-caption text-bad">
                  {refused.message}
                </p>
              )}
            </>
          )}
        </Field>
      ) : (
        <button type="button" className="text-caption font-medium text-accent hover:underline" onClick={() => setMore(true)}>
          The service's guide names a header for the key
        </button>
      )}
    </>
  );
}

/** Adds a server by its address. It is asked what it offers before it is kept, so the answer takes a moment. */
function AddServerDialog({ onAdded, onClose }: { onAdded: (server: ToolServer) => void; onClose: () => void }) {
  const [address, setAddress] = useState("");
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [header, setHeader] = useState("");
  const [withKey, setWithKey] = useState(false);
  const [refused, setRefused] = useState<{ field: string; message: string } | null>(null);
  const [adding, setAdding] = useState(false);
  const formId = useId();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    // The form of a dialog that lies over another one is no business of what is around it.
    event.stopPropagation();
    if (!address.trim()) return setRefused({ field: "address", message: "Paste the server's web address." });
    setAdding(true);
    setRefused(null);
    try {
      const added = await addServer({
        address: address.trim(),
        ...(name.trim() && { name: name.trim() }),
        ...(withKey && key.trim() && { key: key.trim(), ...(header.trim() && { header: header.trim() }) }),
      });
      onAdded(toServer(added));
      onClose();
    } catch (failure) {
      const about = refusalOf(failure);
      // The server asks for a key: the box for it appears, with what the server said beside it.
      if (about.field === "key" || about.field === "header") setWithKey(true);
      setRefused(about);
      setAdding(false);
    }
  };

  return (
    <Modal
      title="Add an MCP server"
      description="Many services offer their tools to AI agents at an MCP address. Look for “MCP” in the service's help pages and paste the address here."
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form={formId} disabled={adding}>
            {adding ? "Asking the server…" : "Add server"}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={(event) => void submit(event)} className="space-y-5" noValidate>
        <Field label="Web address" hint="It begins with https://. Add only servers of services you know: agents read what they answer.">
          {(id) => (
            <>
              <TextInput
                id={id}
                type="url"
                inputMode="url"
                data-autofocus
                value={address}
                aria-invalid={refused?.field === "address"}
                placeholder="https://mcp.example.com/mcp"
                onChange={(e) => setAddress(e.target.value)}
              />
              {refused?.field === "address" && (
                <p role="alert" className="text-caption text-bad">
                  {refused.message}
                </p>
              )}
            </>
          )}
        </Field>
        <Field label="Name" optional hint="Left empty, it is called what the server calls itself.">
          {(id) => (
            <>
              <TextInput id={id} value={name} maxLength={60} placeholder="Support desk" onChange={(e) => setName(e.target.value)} />
              {refused?.field === "name" && (
                <p role="alert" className="text-caption text-bad">
                  {refused.message}
                </p>
              )}
            </>
          )}
        </Field>
        {withKey ? (
          <KeyFields value={key} onChange={setKey} header={header} onHeader={setHeader} refused={refused} />
        ) : (
          <button type="button" className="text-caption font-medium text-accent hover:underline" onClick={() => setWithKey(true)}>
            I have a key for this server
          </button>
        )}
        {refused && !["address", "name", "key", "header"].includes(refused.field) && (
          <p role="alert" className="text-caption text-bad">
            {refused.message}
          </p>
        )}
      </form>
    </Modal>
  );
}

/** Another key for a server that is there already. It is tried before it takes the old one's place. */
function KeyDialog({ server, onSaved, onClose }: { server: ToolServer; onSaved: (server: ToolServer) => void; onClose: () => void }) {
  const [key, setKey] = useState("");
  const [header, setHeader] = useState("");
  const [refused, setRefused] = useState<{ field: string; message: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const formId = useId();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!key.trim()) return setRefused({ field: "key", message: "Paste the new key." });
    setSaving(true);
    setRefused(null);
    try {
      const saved = await updateServer(server.id, {
        version: server.version,
        key: key.trim(),
        ...(header.trim() && { header: header.trim() }),
      });
      onSaved(toServer(saved));
      onClose();
    } catch (failure) {
      setRefused(refusalOf(failure));
      setSaving(false);
    }
  };

  return (
    <Modal
      title={`A key for ${server.name}`}
      description={`Opsdesk tries it at ${server.host} first. Nothing changes when the server does not accept it.`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form={formId} disabled={saving}>
            {saving ? "Trying the key…" : "Save key"}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={(event) => void submit(event)} className="space-y-5" noValidate>
        <KeyFields value={key} onChange={setKey} header={header} onHeader={setHeader} refused={refused} />
        {refused && refused.field !== "key" && refused.field !== "header" && (
          <p role="alert" className="text-caption text-bad">
            {refused.message}
          </p>
        )}
      </form>
    </Modal>
  );
}

interface ToolLinesProps {
  server: ToolServer;
  canManage: boolean;
  /** A change is on its way. */
  busy: boolean;
  onUse: (tools: ServerTool[], use: ToolUse) => void;
}

function ToolLines({ server, canManage, busy, onUse }: ToolLinesProps) {
  const reading = saidToRead(server.tools);
  return (
    <div className="rounded-md bg-paper px-3 py-2.5">
      {canManage && (
        <p className="mb-1.5 text-caption text-ink-2">
          What you choose here counts for every agent that has {server.name}. A tool that changes something waits for a person each time,
          unless the agent works on its own.
        </p>
      )}
      {canManage && reading.length > 0 && (
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-md border border-line bg-surface px-3 py-2">
          <p className="min-w-0 flex-1 basis-64 text-caption text-ink">
            {server.name} says that{" "}
            {reading.length === 1 ? `“${reading[0]!.title}” only looks` : `${reading.length} of its tools only look`} things up. Opsdesk
            cannot check that. If you agree, agents can use {reading.length === 1 ? "it" : "them"} in chats too, without asking.
          </p>
          <Button size="sm" disabled={busy} onClick={() => onUse(reading, "look")}>
            {reading.length === 1 ? "It only looks things up" : "They only look things up"}
          </Button>
        </div>
      )}
      <ul className="divide-y divide-line">
        {server.tools.map((tool) => (
          <li key={tool.name} className="flex flex-wrap items-start gap-x-4 gap-y-1.5 py-2">
            <div className="min-w-0 flex-1 basis-56">
              <p className="text-caption font-medium break-words text-ink">{tool.title}</p>
              {tool.description && (
                <p className={cn("text-caption break-words text-ink-2", !tool.changed && "line-clamp-2")}>{tool.description}</p>
              )}
              {tool.changed && (
                <p className="mt-0.5 text-caption text-warn">
                  {server.name} changed what this tool says or takes. Agents do not have it until{" "}
                  {canManage ? "you choose" : "an admin chooses"} again.
                </p>
              )}
            </div>
            {canManage ? (
              <Select
                className="w-48 shrink-0"
                aria-label={`What agents may do with ${tool.title}`}
                value={tool.changed ? "" : tool.use}
                disabled={busy}
                onChange={(e) => onUse([tool], e.target.value as ToolUse)}
              >
                {tool.changed && (
                  <option value="" disabled>
                    Choose again…
                  </option>
                )}
                {(Object.keys(USE_LABEL) as ToolUse[]).map((use) => (
                  <option key={use} value={use}>
                    {USE_LABEL[use]}
                  </option>
                ))}
              </Select>
            ) : (
              <span className="shrink-0 text-caption text-ink-2">{USE_LABEL[tool.use]}</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

interface McpServersProps {
  /** The ids of the servers the agent has. Left out: the list is the company's, with nothing to tick. */
  chosen?: string[];
  onChoose?: (ids: string[]) => void;
  /** Leaves for a server's sign-in page. The builder saves the agent first. */
  onLeave: (address: string) => void;
  /** What happens before the person leaves, said in the question whether to go. */
  leaving?: string;
}

/**
 * The MCP servers the company added, each with its tools: adding one, signing in to it, saying what agents
 * may do with it. In an agent's settings each has a tick. Everything but the tick is saved at once.
 */
export function McpServers({ chosen, onChoose, onLeave, leaving }: McpServersProps) {
  const canManage = useCan("integrations.manage");
  const toast = useStore((s) => s.toast);
  const changes = useStore((s) => s.serverChanges);
  const { listing, reload, patch } = useListing(readServers, changes);
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [keyFor, setKeyFor] = useState<ToolServer | null>(null);
  const [removing, setRemoving] = useState<ToolServer | null>(null);
  /** The server something is being asked of, and a sign-in page the person is about to go to. */
  const [busy, setBusy] = useState<string | null>(null);
  const [going, setGoing] = useState<{ server: ToolServer; url: string; host: string } | null>(null);

  if (listing.state !== "ready")
    return <ListingState what="the MCP servers" message={listing.state === "failed" ? listing.message : undefined} onRetry={reload} />;
  const { servers, limit, toolsLimit } = listing.value;
  const known = (chosen ?? []).filter((id) => servers.some((server) => server.id === id));
  const full = servers.length >= limit;

  const put = (server: ToolServer) =>
    patch((value) => ({
      ...value,
      servers: [...value.servers.filter((one) => one.id !== server.id), server].sort((a, b) => a.name.localeCompare(b.name)),
    }));

  /** Asks something of the server, one thing at a time, and says so when it did not work. */
  const doing = async (server: ToolServer, act: () => Promise<void>) => {
    setBusy(server.id);
    try {
      await act();
    } catch (failure) {
      toast(errorMessage(failure), "failure");
      reload();
    }
    setBusy(null);
  };

  const signIn = (server: ToolServer) =>
    void doing(server, async () => {
      const page = await beginServerSignIn(server.id);
      setGoing({ server, ...page });
    });

  const look = (server: ToolServer) =>
    void doing(server, async () => {
      const found = toServer(await checkServer(server.id));
      put(found);
      toast(`${found.name} offers ${pluralize(found.tools.length, "tool")}`);
    });

  const use = (server: ToolServer, tools: ServerTool[], how: ToolUse) =>
    void doing(server, async () => {
      const uses = Object.fromEntries(tools.map((tool) => [tool.name, how]));
      put(toServer(await updateServer(server.id, { version: server.version, uses })));
    });

  const remove = (server: ToolServer) =>
    void doing(server, async () => {
      await removeServer(server.id);
      patch((value) => ({ ...value, servers: value.servers.filter((one) => one.id !== server.id) }));
      if (chosen?.includes(server.id)) onChoose?.(chosen.filter((id) => id !== server.id));
    });

  const addButton = canManage && (
    <Button size="sm" variant="primary" icon={<Plus className="size-3.5" />} disabled={full} onClick={() => setAdding(true)}>
      Add MCP server
    </Button>
  );

  return (
    <div className="space-y-4">
      {chosen && onChoose && (
        <GoneChoices gone={chosen.length - known.length} one="An MCP server" many="MCP servers" onUntick={() => onChoose(known)} />
      )}
      {servers.length === 0 ? (
        <EmptyState
          compact
          icon={<Plug />}
          title="No MCP servers yet"
          body={
            canManage
              ? "Add the MCP address of a service you use, and agents can work with its tools."
              : "Services an admin or owner adds over MCP will show up here."
          }
          action={addButton || undefined}
        />
      ) : (
        <>
          {addButton}
          {full && canManage && (
            <p className="text-caption text-ink-2">A company has {count(limit)} MCP servers at most. Remove one before you add another.</p>
          )}
          <ul className="divide-y divide-line rounded-lg border border-line">
            {servers.map((server) => {
              const status = SERVER_STATUS[server.status];
              const ticked = chosen?.includes(server.id) ?? false;
              const used = usedTools(server.tools);
              const unfolded = open === server.id;
              const anew = server.tools.filter((tool) => tool.changed).length;
              const about = (
                <>
                  <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-paper-2 text-ink-2" aria-hidden="true">
                    <Plug className="size-3.5" strokeWidth={2} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-label">{server.name}</span>
                    <span className="block truncate text-caption text-ink-2">
                      {server.host}
                      {server.checkedAt && ` · looked at ${relative(server.checkedAt).toLowerCase()}`}
                    </span>
                  </span>
                  <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-caption font-medium", status.className)}>{status.label}</span>
                </>
              );
              return (
                <li key={server.id} className="flex flex-col gap-2 px-3 py-2.5">
                  <div className="flex items-center gap-2">
                    {chosen && onChoose ? (
                      <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-3">
                        <input
                          type="checkbox"
                          className="size-4 shrink-0 accent-(--color-accent)"
                          checked={ticked}
                          onChange={() => onChoose(ticked ? chosen.filter((id) => id !== server.id) : [...chosen, server.id])}
                        />
                        {about}
                      </label>
                    ) : (
                      <span className="flex min-w-0 flex-1 items-center gap-3">{about}</span>
                    )}
                    {canManage && (
                      <Menu
                        trigger={(props) => (
                          <IconButton label={`Options for ${server.name}`} size="sm" disabled={busy === server.id} {...props}>
                            <Ellipsis className="size-4" />
                          </IconButton>
                        )}
                        items={[
                          { label: "Look again at its tools", icon: <RefreshCw />, onSelect: () => look(server) },
                          {
                            label: server.access === "key" ? "Use another key" : "Use a key",
                            icon: <KeyRound />,
                            onSelect: () => setKeyFor(server),
                          },
                          { label: "Remove", icon: <Trash2 />, danger: true, separated: true, onSelect: () => setRemoving(server) },
                        ]}
                      />
                    )}
                  </div>

                  <div className={cn("flex flex-col gap-2", chosen ? "ps-18" : "ps-11")}>
                    {server.note && (
                      <p className="flex items-start gap-2 text-caption text-warn">
                        <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
                        {server.note}
                      </p>
                    )}
                    {server.status !== "connected" &&
                      (!canManage ? (
                        <p className="text-caption text-ink-2">Ask an admin or an owner to sign in to it.</p>
                      ) : server.access === "sign-in" ? (
                        <Button
                          size="sm"
                          variant="primary"
                          className="self-start"
                          disabled={busy === server.id}
                          onClick={() => signIn(server)}
                        >
                          {busy === server.id ? "Opening sign-in…" : `Sign in to ${server.name}`}
                        </Button>
                      ) : (
                        <Button size="sm" variant="primary" className="self-start" onClick={() => setKeyFor(server)}>
                          {server.access === "key" ? "Give it a new key" : "Give it a key"}
                        </Button>
                      ))}
                    {server.leftOut.length > 0 && (
                      <p className="text-caption text-ink-2">
                        Agents cannot be given {server.leftOut.length === 1 ? "one of its tools" : `${server.leftOut.length} of its tools`}:{" "}
                        {server.leftOut.join(", ")}.
                      </p>
                    )}
                    {anew > 0 && !unfolded && (
                      <p className="flex items-start gap-2 text-caption text-warn">
                        <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
                        {server.name} changed {pluralize(anew, "tool")}. {anew === 1 ? "It is" : "They are"} switched off until an admin or
                        an owner has looked.
                      </p>
                    )}
                    {server.tools.length > 0 && (
                      <button
                        type="button"
                        aria-expanded={unfolded}
                        aria-label={`Tools of ${server.name}: ${used} of ${server.tools.length} used`}
                        onClick={() => setOpen(unfolded ? null : server.id)}
                        className="flex items-center gap-1 self-start text-caption font-medium text-accent hover:underline"
                      >
                        {used === server.tools.length
                          ? pluralize(used, "tool")
                          : `${count(used)} of ${pluralize(server.tools.length, "tool")} used`}
                        <ChevronDown className={cn("size-3.5 transition-transform", unfolded && "rotate-180")} />
                      </button>
                    )}
                    {unfolded && (
                      <ToolLines
                        server={server}
                        canManage={canManage}
                        busy={busy === server.id}
                        onUse={(tools, how) => use(server, tools, how)}
                      />
                    )}
                    {unfolded && server.tools.length > toolsLimit && (
                      <p className="text-caption text-ink-2">Agents work with {count(toolsLimit)} tools of one server at most.</p>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      )}

      {adding && (
        <AddServerDialog
          onAdded={(server) => {
            put(server);
            // A server added from an agent's settings is meant for this agent.
            if (chosen && onChoose) onChoose([...chosen, server.id]);
            // The list says the rest: whether it is connected, and its tools. A message would cover the dialog's buttons.
            setOpen(server.id);
          }}
          onClose={() => setAdding(false)}
        />
      )}
      {keyFor && <KeyDialog server={keyFor} onSaved={put} onClose={() => setKeyFor(null)} />}
      {removing && (
        <ConfirmDialog
          danger
          title={`Remove ${removing.name}?`}
          body={
            removing.agentIds.length > 0
              ? `${pluralize(removing.agentIds.length, "agent")} ${removing.agentIds.length === 1 ? "has" : "have"} it and will work without its tools from the next step on. Opsdesk forgets the key or the sign-in.`
              : "Opsdesk forgets its address and the key or the sign-in."
          }
          confirmLabel="Remove server"
          onConfirm={() => remove(removing)}
          onClose={() => setRemoving(null)}
        />
      )}
      {going && (
        <ConfirmDialog
          title={`Sign in to ${going.server.name}?`}
          body={`This opens ${going.host}, the sign-in page ${going.server.name} gave. Go on only if you know that address.${leaving ? ` ${leaving}` : ""} You come back here afterwards.`}
          confirmLabel={`Go to ${going.host}`}
          onConfirm={() => onLeave(going.url)}
          onClose={() => setGoing(null)}
        />
      )}
    </div>
  );
}
