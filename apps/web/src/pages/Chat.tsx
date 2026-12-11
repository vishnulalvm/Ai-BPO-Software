import {
  ArrowRight,
  ArrowUp,
  Bot,
  Check,
  Sparkles,
  ChevronDown,
  PanelLeft,
  Paperclip,
  Pencil,
  Plus,
  RotateCcw,
  Square,
  SquareCheck,
  SquarePen,
  Trash2,
  TriangleAlert,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent, type KeyboardEvent } from "react";
import { AGENT_ICONS, AgentMark, StatusBadge } from "../components/Badges";
import { Markdown } from "../components/Markdown";
import { HUES, taskRef } from "../lib/selectors";
import { Button, IconButton } from "../components/ui/Button";
import { useDismiss } from "../components/ui/Menu";
import { clock, cn, relative } from "../lib/format";
import { href, navigate, teamPlanPath } from "../lib/route";
import { useChatMessages, useTask } from "../api/details";
import { FileCards, UploadTray } from "../components/Files";
import { ACCEPT } from "../lib/files";
import { useUploads } from "../lib/useUploads";
import { useStore } from "../store/useStore";
import { useCan } from "../store/useSession";
import type { Agent, Chat, ChatMessage, Task } from "../types";

const MAX_FILES = 10;
const TITLE_MAX = 80;
const WAIT = "Wait until your files are uploaded, then send.";

/* ---------- Sidebar ---------- */

/** A chat's title while it is being changed. Enter or leaving the field saves, Escape leaves it as it was. */
function RenameChat({ chat, onDone }: { chat: Chat; onDone: () => void }) {
  const renameChat = useStore((s) => s.renameChat);
  const [title, setTitle] = useState(chat.title);
  const left = useRef(false);

  const save = () => {
    if (left.current) return;
    left.current = true;
    void renameChat(chat.id, title);
    onDone();
  };

  return (
    <input
      autoFocus
      aria-label={`New title for ${chat.title}`}
      value={title}
      maxLength={TITLE_MAX}
      onChange={(e) => setTitle(e.target.value)}
      onFocus={(e) => e.target.select()}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === "Enter") save();
        if (e.key === "Escape") {
          left.current = true;
          onDone();
        }
      }}
      className="h-9 w-full rounded-lg border border-accent/40 bg-surface px-2.5 text-label font-normal text-ink focus:outline-none"
    />
  );
}

function ChatSidebar({ activeId, onNavigate, onClose }: { activeId?: string; onNavigate: () => void; onClose: () => void }) {
  const chats = useStore((s) => s.chats);
  const deleteChat = useStore((s) => s.deleteChat);
  const [renaming, setRenaming] = useState<string | null>(null);

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center justify-between px-3">
        <span className="ps-1 text-heading">Chats</span>
        <IconButton label="Hide chat list" size="sm" onClick={onClose}>
          <PanelLeft className="size-4" />
        </IconButton>
      </div>
      <div className="px-2">
        <a
          href={href("/chat")}
          onClick={onNavigate}
          className={cn(
            "flex h-10 items-center gap-2.5 rounded-lg px-2.5 text-label transition-colors",
            !activeId ? "bg-surface text-ink shadow-card" : "text-ink hover:bg-surface/70",
          )}
        >
          <SquarePen className="size-4" />
          New chat
        </a>
      </div>

      <p className="mt-5 px-4 pb-1.5 text-caption text-ink-2">Recents</p>
      <ul className="quiet-scroll min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {chats.length === 0 && <li className="px-2.5 py-2 text-caption text-ink-3">Your chats with agents show up here.</li>}
        {chats.map((chat) =>
          chat.id === renaming ? (
            <li key={chat.id}>
              <RenameChat chat={chat} onDone={() => setRenaming(null)} />
            </li>
          ) : (
            <li key={chat.id} className="group relative">
              <a
                href={href(`/chat/${chat.id}`)}
                onClick={onNavigate}
                aria-current={chat.id === activeId ? "page" : undefined}
                className={cn(
                  "flex h-9 items-center rounded-lg ps-2.5 pe-16 text-label font-normal transition-colors",
                  chat.id === activeId ? "bg-surface text-ink shadow-card" : "text-ink-2 hover:bg-surface/70 hover:text-ink",
                )}
                title={chat.title}
              >
                <span className="truncate">{chat.title}</span>
              </a>
              <span className="absolute end-1 top-1 flex opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 max-lg:opacity-100">
                <IconButton label={`Rename chat ${chat.title}`} size="sm" onClick={() => setRenaming(chat.id)}>
                  <Pencil className="size-3.5" />
                </IconButton>
                <IconButton
                  label={`Delete chat ${chat.title}`}
                  size="sm"
                  onClick={() => {
                    void deleteChat(chat.id);
                    if (chat.id === activeId) navigate("/chat");
                  }}
                >
                  <Trash2 className="size-3.5" />
                </IconButton>
              </span>
            </li>
          ),
        )}
      </ul>
    </div>
  );
}

/* ---------- Composer ---------- */

/** The team designer's name, wherever it is shown. It is no agent of the company: it proposes agents. */
const DESIGNER = "Team designer";

function DesignerMark({ size = "md" }: { size?: "sm" | "md" }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex shrink-0 items-center justify-center bg-accent-soft text-accent",
        size === "sm" ? "size-6 rounded-[5px]" : "size-8 rounded-md",
      )}
    >
      <Sparkles className={size === "sm" ? "size-3.5" : "size-4"} strokeWidth={2} />
    </span>
  );
}

function AgentPicker({
  agents,
  selected,
  onToggle,
  onAll,
  open,
  setOpen,
  designer,
  onDesigner,
}: {
  agents: Agent[];
  selected: string[];
  onToggle: (id: string) => void;
  onAll: (all: boolean) => void;
  open: boolean;
  setOpen: (open: boolean) => void;
  /** Whether the message goes to the team designer. */
  designer: boolean;
  /** Left out for people who may not add agents: they are not offered the designer. */
  onDesigner?: () => void;
}) {
  const ref = useDismiss(open, () => setOpen(false));
  const all = agents.length > 0 && selected.length === agents.length;
  const label = designer
    ? DESIGNER
    : selected.length === 0
      ? "Choose agents"
      : selected.length === 1
        ? (agents.find((a) => a.id === selected[0])?.name ?? "1 agent")
        : `${selected.length} agents`;

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={() => setOpen(!open)}
        className={cn(
          "flex h-9 items-center gap-1.5 rounded-lg border px-3 text-label transition-colors",
          selected.length || designer
            ? "border-accent/30 bg-accent-soft text-accent"
            : "border-line-2 text-ink-2 hover:bg-paper hover:text-ink",
        )}
      >
        {designer ? <Sparkles className="size-4" /> : <Bot className="size-4" />}
        <span className="max-w-40 truncate">{label}</span>
        <ChevronDown className="size-3.5" />
      </button>
      {open && (
        <div className="absolute bottom-full start-0 z-(--z-dropdown) mb-2 w-72 animate-pop-in rounded-xl border border-line bg-surface p-1.5 shadow-pop">
          <div className="flex items-center justify-between px-2 pt-1 pb-2">
            <span className="text-caption text-ink-2">Send to</span>
            {agents.length > 0 && (
              <button type="button" onClick={() => onAll(!all)} className="text-caption font-medium text-accent hover:underline">
                {all ? "Clear" : "Select all"}
              </button>
            )}
          </div>
          {onDesigner && (
            <button
              type="button"
              aria-pressed={designer}
              onClick={onDesigner}
              className="mb-1 flex w-full items-center gap-2.5 rounded-lg border-b border-line px-2 py-2 text-start hover:bg-paper"
            >
              <DesignerMark size="sm" />
              <span className="min-w-0 flex-1">
                <span className="block text-label font-normal">{DESIGNER}</span>
                <span className="block text-caption text-ink-2">Proposes agents for your company</span>
              </span>
              {designer && <Check className="size-4 text-accent" strokeWidth={3} />}
            </button>
          )}
          <ul role="listbox" aria-multiselectable="true" aria-label="Agents" className="quiet-scroll max-h-72 overflow-y-auto">
            {agents.map((agent) => {
              const checked = selected.includes(agent.id);
              return (
                <li key={agent.id} role="option" aria-selected={checked}>
                  <button
                    type="button"
                    onClick={() => onToggle(agent.id)}
                    className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-start hover:bg-paper"
                  >
                    <AgentMark agent={agent} size="sm" />
                    <span className="min-w-0 flex-1 truncate text-label font-normal">{agent.name}</span>
                    {agent.paused && <span className="text-caption text-ink-3">Paused</span>}
                    <span
                      className={cn(
                        "flex size-4.5 items-center justify-center rounded border",
                        checked ? "border-accent bg-accent text-white" : "border-line-2",
                      )}
                    >
                      {checked && <Check className="size-3" strokeWidth={3} />}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

// Questions every company's agents can answer from the first day: they need no connection, only the tasks.
const PROMPTS = ["What is waiting for my approval?", "Which tasks failed this week, and why?", "What did you finish today?"];
// Ways to begin with the team designer. It asks for what it still needs.
const DESIGN_PROMPTS = [
  "Help me set up agents for my company.",
  "Here is the work my team repeats every week. Which agents do we need?",
  "Propose a team for how we handle supplier invoices.",
];

export function Composer({
  chatId,
  initialAgents,
  initialDesigner = false,
  onSent,
  quickPick,
  only,
  about,
}: {
  chatId: string | null;
  initialAgents: string[];
  /** Whether the message goes to the team designer, unless the person chooses otherwise. */
  initialDesigner?: boolean;
  onSent: (chatId: string) => void;
  quickPick?: boolean;
  /** The one agent every message goes to (the chat beside the work). Nobody else is offered. */
  only?: Agent;
  /** The task the chat was opened from. The person chooses whether a message is about it. */
  about?: Task;
}) {
  const agents = useStore((s) => s.agents).filter((a) => a.enabled);
  const sendChat = useStore((s) => s.sendChat);
  const [text, setText] = useState("");
  const usable = (ids: string[]) => ids.filter((id) => agents.some((a) => a.id === id));
  const [selected, setSelected] = useState<string[]>(() => usable(initialAgents));
  // The team designer proposes agents, so it is offered to the people who may add them.
  const canDesign = useCan("agents.edit");
  const [toDesigner, setToDesigner] = useState(initialDesigner);
  const designer = !only && canDesign && toDesigner;
  const [aboutTask, setAboutTask] = useState(true);
  /** Who the message goes to. */
  const to = only ? [only.id] : selected;
  // A chat's earlier messages load after it opens. Once they are here, a follow-up goes to the agents
  // of the last message (or to the designer), unless the person has already picked some.
  const lastUsed = `${initialAgents.join(",")}:${initialDesigner}`;
  const [seenLastUsed, setSeenLastUsed] = useState(lastUsed);
  if (lastUsed !== seenLastUsed) {
    setSeenLastUsed(lastUsed);
    if (selected.length === 0 && !toDesigner) {
      setSelected(usable(initialAgents));
      setToDesigner(initialDesigner);
    }
  }
  /** The designer is written to on its own: choosing it lets the agents go, and choosing an agent lets it go. */
  const pickDesigner = (on: boolean) => {
    setToDesigner(on);
    if (on) setSelected([]);
    setHint("");
  };
  const pickAgent = (id: string) => {
    setToDesigner(false);
    setSelected((s) => (s.includes(id) ? s.filter((a) => a !== id) : [...s, id]));
    setHint("");
  };
  const files = useUploads(MAX_FILES);
  const canAttach = useCan("files.add");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [said, setHint] = useState("");
  const [dragging, setDragging] = useState(false);
  const [mode, setMode] = useState<"each" | "relay">("each");
  const [sending, setSending] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);

  // Grow the textarea with its content, up to a cap.
  useEffect(() => {
    const el = textarea.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [text]);

  // Each file starts uploading as it is added, so sending does not wait for it.
  const addFiles = (list: FileList | null) => setHint(files.add(list) ?? "");

  // Asked to wait for the files: once they are there, there is nothing left to say.
  const hint = said === WAIT && !files.busy ? "" : said;
  const something = text.trim().length > 0 || files.ready.length > 0;
  const canSend = something && (designer || to.length > 0) && !sending && !files.busy && !files.failed;

  const submit = async () => {
    if (sending || !something) return;
    if (files.busy) {
      setHint(WAIT);
      return;
    }
    if (files.failed) {
      // Sent now, the message would go without a file the person meant to send.
      setHint("One file was not attached. Dismiss it or attach it again, then send.");
      return;
    }
    if (to.length === 0 && !designer) {
      setHint("Choose at least one agent to send this to.");
      setPickerOpen(true);
      return;
    }
    const draft = { text, uploads: files.uploads, files: files.ready };
    setText("");
    files.forget();
    setHint("");
    setSending(true);
    const sent = await sendChat(chatId, {
      text: draft.text,
      agentIds: designer ? [] : to,
      files: draft.files,
      mode: only ? "each" : mode,
      designer,
      taskId: about && aboutTask ? about.id : undefined,
    });
    setSending(false);
    if (sent.ok) {
      onSent(sent.value);
      return;
    }
    // Put the message back, unless the person has started another one in the meantime.
    setText((now) => now || draft.text);
    files.restore(draft.uploads);
    setHint(`Your message was not sent. ${sent.message}`);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submit();
    }
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (canAttach) addFiles(e.dataTransfer.files);
  };

  return (
    <div className="w-full">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          if (canAttach) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={cn(
          "relative rounded-3xl border bg-surface p-2 shadow-[0_1px_2px_rgb(20_24_31/0.05),0_8px_28px_-10px_rgb(20_24_31/0.18)] transition-[border-color,box-shadow] duration-300 focus-within:border-accent/40 focus-within:shadow-[0_0_0_4px_rgb(47_107_237/0.08),0_8px_28px_-10px_rgb(20_24_31/0.18)]",
          dragging ? "border-accent bg-accent-soft/40" : "border-line",
        )}
      >
        {dragging && (
          <div className="pointer-events-none absolute inset-0 z-1 flex items-center justify-center gap-2 rounded-3xl text-label text-accent">
            <Upload className="size-4" />
            Drop files to attach
          </div>
        )}

        {designer && (
          <div className="flex flex-wrap gap-1.5 px-2 pt-1.5 pb-1">
            <span className="inline-flex h-7 items-center gap-1.5 rounded-lg bg-paper-2 ps-1 pe-1 text-caption text-ink">
              <DesignerMark size="sm" />
              {DESIGNER}
              <button
                type="button"
                aria-label={`Remove ${DESIGNER}`}
                onClick={() => pickDesigner(false)}
                className="flex size-5 items-center justify-center rounded-full text-ink-2 hover:bg-line hover:text-ink"
              >
                <X className="size-3" />
              </button>
            </span>
          </div>
        )}
        {about && (
          <label className="flex items-center gap-2 px-3 pt-2 pb-1 text-caption text-ink-2">
            <input
              type="checkbox"
              className="size-4 shrink-0 accent-(--color-accent)"
              checked={aboutTask}
              onChange={(e) => setAboutTask(e.target.checked)}
            />
            <span className="min-w-0 truncate">
              Ask about <span className="mono">{taskRef(about)}</span>: {about.title}
            </span>
          </label>
        )}
        {!only && selected.length > 0 && (
          <div className="flex flex-wrap gap-1.5 px-2 pt-1.5 pb-1">
            {selected.map((id) => {
              const agent = agents.find((a) => a.id === id);
              if (!agent) return null;
              return (
                <span key={id} className="inline-flex h-7 items-center gap-1.5 rounded-lg bg-paper-2 ps-1 pe-1 text-caption text-ink">
                  <AgentMark agent={agent} size="sm" />
                  {agent.name}
                  <button
                    type="button"
                    aria-label={`Remove ${agent.name}`}
                    onClick={() => setSelected((s) => s.filter((a) => a !== id))}
                    className="flex size-5 items-center justify-center rounded-full text-ink-2 hover:bg-line hover:text-ink"
                  >
                    <X className="size-3" />
                  </button>
                </span>
              );
            })}
          </div>
        )}
        <UploadTray uploads={files.uploads} onRemove={files.remove} className="px-2 pt-1.5 pb-1" />

        <textarea
          ref={textarea}
          rows={1}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setHint("");
          }}
          onKeyDown={onKeyDown}
          aria-label={designer ? "Message to the team designer" : only ? `Message to ${only.name}` : "Message to your agents"}
          placeholder={
            designer
              ? "Describe your company and the work that repeats…"
              : to.length
                ? "Ask a question or describe the work…"
                : "Ask your agents something…"
          }
          className="block max-h-50 min-h-11 w-full resize-none bg-transparent px-3 py-2.5 text-[0.9375rem] text-ink placeholder:text-ink-3 focus:outline-none"
        />

        <div className="flex items-center gap-1.5 px-1">
          <input
            ref={fileInput}
            type="file"
            multiple
            hidden
            accept={ACCEPT}
            onChange={(e: ChangeEvent<HTMLInputElement>) => {
              addFiles(e.target.files);
              e.target.value = "";
            }}
          />
          {canAttach && (
            <IconButton label="Attach files" className="rounded-lg" onClick={() => fileInput.current?.click()}>
              <Paperclip className="size-4.5" />
            </IconButton>
          )}
          {!only && (
            <AgentPicker
              agents={agents}
              selected={selected}
              open={pickerOpen}
              setOpen={setPickerOpen}
              onToggle={pickAgent}
              onAll={(all) => {
                setToDesigner(false);
                setSelected(all ? agents.map((a) => a.id) : []);
              }}
              designer={designer}
              onDesigner={canDesign ? () => pickDesigner(!designer) : undefined}
            />
          )}
          {!only && selected.length > 1 && (
            <div
              role="radiogroup"
              aria-label="How the agents share the work"
              className="flex animate-pop-in items-center gap-0.5 rounded-lg bg-paper-2 p-0.5"
            >
              {(
                [
                  { value: "each", label: "Each answers", title: "Every agent answers for itself, and takes on its own task" },
                  {
                    value: "relay",
                    label: "One after another",
                    title: "The first agent answers. A task it creates is passed on in the order you picked the agents",
                  },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  role="radio"
                  aria-checked={mode === opt.value}
                  title={opt.title}
                  onClick={() => setMode(opt.value)}
                  className={cn(
                    "h-7 rounded-md px-2.5 text-caption font-medium transition-colors max-sm:px-2",
                    mode === opt.value ? "bg-surface text-ink shadow-card" : "text-ink-2 hover:text-ink",
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          )}
          <button
            type="button"
            onClick={() => void submit()}
            aria-label="Send"
            title={canSend ? "Send" : files.busy ? "Wait until your files are uploaded" : "Write a message and choose who it is for"}
            className={cn(
              "ms-auto flex size-9 items-center justify-center rounded-lg transition-all duration-200",
              canSend
                ? "scale-100 bg-accent text-white shadow-[0_4px_12px_-2px_rgb(47_107_237/0.5)] hover:bg-accent-strong"
                : "scale-95 bg-paper-2 text-ink-3",
            )}
          >
            <ArrowUp className="size-4.5" strokeWidth={2.5} />
          </button>
        </div>
      </div>
      {quickPick && (
        <div className="mt-5 space-y-4">
          <div className="flex flex-wrap justify-center gap-2" role="group" aria-label="Send to">
            {agents.map((agent, i) => {
              const on = selected.includes(agent.id);
              const hue = HUES[agent.hue];
              const Icon = AGENT_ICONS[agent.icon];
              return (
                <button
                  key={agent.id}
                  type="button"
                  aria-pressed={on}
                  onClick={() => pickAgent(agent.id)}
                  style={{
                    animationDelay: `${120 + i * 40}ms`,
                    ...(on ? { background: hue.bg, borderColor: hue.pastel, color: hue.fg } : {}),
                  }}
                  className="flex h-9 animate-rise-in items-center gap-2 rounded-lg border border-line bg-surface ps-1 pe-3 text-label font-normal text-ink-2 shadow-card transition-colors hover:border-line-2 hover:text-ink"
                >
                  <span
                    className="flex size-7 items-center justify-center rounded-full transition-transform duration-300"
                    style={{ background: hue.pastel, color: hue.fg, transform: on ? "scale(1)" : "scale(0.86)" }}
                  >
                    {on ? <Check className="size-3.5" strokeWidth={3} /> : <Icon className="size-3.5" />}
                  </span>
                  {agent.name}
                </button>
              );
            })}
            {canDesign && (
              <button
                type="button"
                aria-pressed={designer}
                onClick={() => pickDesigner(!designer)}
                style={{ animationDelay: `${120 + agents.length * 40}ms` }}
                className={cn(
                  "flex h-9 animate-rise-in items-center gap-2 rounded-lg border ps-1 pe-3 text-label font-normal shadow-card transition-colors",
                  designer
                    ? "border-accent/30 bg-accent-soft text-accent"
                    : "border-line bg-surface text-ink-2 hover:border-line-2 hover:text-ink",
                )}
              >
                <span className="flex size-7 items-center justify-center rounded-full bg-accent-soft text-accent">
                  {designer ? <Check className="size-3.5" strokeWidth={3} /> : <Sparkles className="size-3.5" />}
                </span>
                {DESIGNER}
              </button>
            )}
          </div>
          <div className="flex flex-col items-center gap-1.5">
            {(designer ? DESIGN_PROMPTS : agents.length ? PROMPTS : []).map((prompt, i) => (
              <button
                key={prompt}
                type="button"
                onClick={() => {
                  setText(prompt);
                  textarea.current?.focus();
                }}
                style={{ animationDelay: `${260 + i * 50}ms` }}
                className="group flex animate-rise-in items-center gap-2 rounded-lg px-3 py-1.5 text-label font-normal text-ink-2 transition-colors hover:bg-surface hover:text-ink"
              >
                <Sparkles className="size-3.5 text-accent transition-transform duration-300 group-hover:rotate-12" />
                {prompt}
              </button>
            ))}
          </div>
        </div>
      )}
      <p
        className={cn("mt-2 min-h-4 text-center text-caption", (quickPick || only) && !hint && "sr-only", hint ? "text-bad" : "text-ink-3")}
        aria-live="polite"
      >
        {hint ||
          (designer
            ? "The team designer proposes agents. Nothing is created until you approve it."
            : "Agents answer here. Work you ask for becomes a task on the board.")}
      </p>
    </div>
  );
}

/* ---------- Thread ---------- */

/** The task a person's message is about. It opens the task. */
function AboutTask({ taskId }: { taskId: string }) {
  const { task } = useTask(taskId);
  const openTask = useStore((s) => s.openTask);
  if (!task) return null;
  return (
    <button
      type="button"
      onClick={() => openTask(task.id)}
      className="flex max-w-[85%] items-center gap-1.5 rounded-lg border border-line px-2 py-1 text-caption text-ink-2 transition-colors hover:border-line-2 hover:text-ink"
    >
      <SquareCheck className="size-3.5 shrink-0 text-accent" aria-hidden="true" />
      <span className="shrink-0">
        About <span className="mono">{taskRef(task)}</span>
      </span>{" "}
      <span className="truncate">{task.title}</span>
    </button>
  );
}

function TaskLink({ taskId }: { taskId: string }) {
  const { task, loading, error } = useTask(taskId);
  const openTask = useStore((s) => s.openTask);
  if (!task) {
    return (
      <p role={loading ? "status" : undefined} className="mt-2 text-caption text-ink-3">
        {loading ? "Loading the task…" : (error ?? "This task was removed.")}
      </p>
    );
  }
  return (
    <button
      type="button"
      onClick={() => openTask(task.id)}
      className="mt-2.5 flex w-full max-w-md items-center gap-3 rounded-xl border border-line bg-surface p-3 text-start shadow-card transition-colors hover:border-line-2"
    >
      <span className="min-w-0 flex-1">
        <span className="block truncate text-label">{task.title}</span>
        <span className="mt-1 flex items-center gap-1.5 text-caption text-ink-2">
          <SquareCheck className="size-3.5 text-accent" />
          <span className="mono">{taskRef(task)}</span>
        </span>
      </span>
      <StatusBadge status={task.status} />
    </button>
  );
}

function Message({ chatId, message, agents }: { chatId: string; message: ChatMessage; agents: Agent[] }) {
  const stopAnswer = useStore((s) => s.stopAnswer);
  const retryAnswer = useStore((s) => s.retryAnswer);
  const [asking, setAsking] = useState(false);

  if (message.role === "user") {
    const to = (message.agentIds ?? []).map((id) => agents.find((a) => a.id === id)).filter((a): a is Agent => Boolean(a));
    return (
      <div className="flex flex-col items-end gap-2">
        {message.attachments && message.attachments.length > 0 && <FileCards files={message.attachments} align="end" />}
        {message.aboutTaskId && <AboutTask taskId={message.aboutTaskId} />}
        {message.text && (
          <p className="max-w-[85%] rounded-3xl bg-paper-2 px-4 py-2.5 text-[0.9375rem] whitespace-pre-wrap text-ink">{message.text}</p>
        )}
        <p className="flex items-center gap-1.5 text-caption text-ink-3">
          To
          <span className="flex -space-x-1">
            {message.designer && <DesignerMark size="sm" />}
            {to.map((a) => (
              <span key={a.id} title={a.name} className="rounded-[6px] ring-2 ring-surface">
                <AgentMark agent={a} size="sm" />
              </span>
            ))}
          </span>
          <span className="max-w-60 truncate">{message.designer ? DESIGNER : to.length === 1 ? to[0]?.name : `${to.length} agents`}</span>
          <span aria-hidden="true">·</span>
          <time dateTime={message.at}>{clock(message.at)}</time>
        </p>
      </div>
    );
  }

  const agent = agents.find((a) => a.id === message.agentId);
  const name = message.designer ? DESIGNER : (agent?.name ?? "Removed agent");
  const { state } = message;
  // Written again, an answer could create its task a second time: the server refuses, so it is not offered.
  const canRetry = (state === "failed" || state === "stopped") && !message.taskId;

  const retry = async () => {
    setAsking(true);
    await retryAnswer(chatId, message.id);
    setAsking(false);
  };

  return (
    <div className="flex gap-3">
      {message.designer ? <DesignerMark /> : agent ? <AgentMark agent={agent} /> : <span className="size-8" />}
      <div className="min-w-0 flex-1">
        <p className="flex items-baseline gap-2">
          <span className="text-label">{name}</span>
          <time dateTime={message.at} className="text-caption text-ink-3">
            {clock(message.at)}
          </time>
        </p>
        <div className="mt-0.5">
          {state === "failed" ? (
            <p className="flex items-start gap-2 text-[0.9375rem] text-bad">
              <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span>
                <span className="sr-only">No answer: </span>
                {message.text}
              </span>
            </p>
          ) : message.text ? (
            <Markdown text={message.text} />
          ) : (
            state === "writing" && <Typing name={name} />
          )}
        </div>
        {state === "stopped" && <p className="mt-1 text-caption text-ink-3">You stopped this answer.</p>}
        {message.taskId && <TaskLink taskId={message.taskId} />}
        {message.planId && state !== "writing" && (
          <a
            href={href(teamPlanPath(message.planId))}
            className="mt-2.5 flex w-full max-w-md items-center gap-3 rounded-xl border border-line bg-surface p-3 text-start shadow-card transition-colors hover:border-line-2"
          >
            <DesignerMark />
            <span className="min-w-0 flex-1">
              <span className="block text-label">Review the proposed team</span>
              <span className="mt-0.5 block text-caption text-ink-2">Read it, change what does not fit, then create the agents.</span>
            </span>
            <ArrowRight className="size-4 shrink-0 text-ink-3" aria-hidden="true" />
          </a>
        )}
        {state === "writing" && (
          <Button
            size="sm"
            className="mt-2.5"
            icon={<Square className="size-3 fill-current" />}
            aria-label={`Stop ${name}'s answer`}
            onClick={() => void stopAnswer(chatId, message.id)}
          >
            Stop
          </Button>
        )}
        {canRetry && (
          <Button
            size="sm"
            className="mt-2.5"
            icon={<RotateCcw className="size-3.5" />}
            aria-label={`Ask ${name} again`}
            disabled={asking}
            onClick={() => void retry()}
          >
            Try again
          </Button>
        )}
      </div>
    </div>
  );
}

/** An answer that has not begun: the agent's model is thinking, or looking something up. */
function Typing({ name }: { name: string }) {
  return (
    <span role="status" aria-label={`${name} is replying`} className="inline-flex items-center gap-1 rounded-lg bg-paper-2 px-3 py-2.5">
      {[0, 1, 2].map((i) => (
        <span key={i} className="size-1.5 animate-bounce rounded-full bg-ink-3" style={{ animationDelay: `${i * 120}ms` }} />
      ))}
    </span>
  );
}

/** How close to the end of the thread still counts as "reading the newest". */
const NEAR_END_PX = 160;

export function Thread({ chat }: { chat: Chat }) {
  const agents = useStore((s) => s.agents);
  const earlier = useChatMessages(chat);
  const end = useRef<HTMLDivElement>(null);
  /** How much of the answers that are being written has arrived. */
  const arriving = chat.messages.reduce((sum, m) => sum + (m.state === "writing" ? m.text.length : 0), 0);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [chat.messages.length]);

  useEffect(() => {
    // While an answer grows the thread follows it, unless the person has scrolled up to read.
    const box = end.current?.closest("[data-thread]");
    if (box && box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_END_PX) end.current?.scrollIntoView({ block: "end" });
  }, [arriving]);

  return (
    <div className="mx-auto w-full max-w-3xl space-y-6 px-4 py-8">
      {earlier.loading && (
        <p role="status" className="text-center text-caption text-ink-2">
          Loading messages…
        </p>
      )}
      {earlier.error && (
        <div role="alert" className="flex flex-col items-center gap-2 text-center">
          <p className="text-caption text-ink-2">We couldn't load this chat's messages. {earlier.error}</p>
          <Button size="sm" onClick={earlier.retry}>
            Try again
          </Button>
        </div>
      )}
      {chat.messages.map((m) => (
        <div key={m.id} className="animate-rise-in">
          <Message chatId={chat.id} message={m} agents={agents} />
        </div>
      ))}
      <div ref={end} />
    </div>
  );
}

/* ---------- Page ---------- */

export function ChatPage({ chatId, toDesigner = false }: { chatId?: string; toDesigner?: boolean }) {
  const chat = useStore((s) => s.chats.find((c) => c.id === chatId));
  const agents = useStore((s) => s.agents);
  const [listOpen, setListOpen] = useState(() => window.matchMedia("(min-width: 1024px)").matches);

  /** Reuse the agents from the last message in this chat, so a follow-up goes to the same people. */
  const lastAsked = useMemo(() => [...(chat?.messages ?? [])].reverse().find((m) => m.role === "user"), [chat]);
  const lastAgents = useMemo(() => lastAsked?.agentIds ?? [], [lastAsked]);
  const enabledCount = agents.filter((a) => a.enabled).length;
  const canDesign = useCan("agents.edit");
  // With no agent to write to, the designer is who there is to talk to: it proposes the first ones.
  const startWithDesigner = canDesign && (toDesigner || enabledCount === 0);

  const closeOnMobile = () => {
    if (!window.matchMedia("(min-width: 1024px)").matches) setListOpen(false);
  };

  return (
    <div className="relative flex h-full min-h-0">
      {listOpen && (
        <>
          <div className="absolute inset-0 z-(--z-overlay) bg-ink/20 lg:hidden" onClick={() => setListOpen(false)} aria-hidden="true" />
          <aside
            aria-label="Chats"
            className="z-(--z-overlay) w-64 shrink-0 animate-fade-in border-e border-line bg-paper/70 max-lg:absolute max-lg:bg-paper max-lg:inset-y-0 max-lg:start-0 max-lg:shadow-pop"
          >
            <ChatSidebar activeId={chat?.id} onNavigate={closeOnMobile} onClose={() => setListOpen(false)} />
          </aside>
        </>
      )}

      <div className="relative flex min-w-0 flex-1 flex-col">
        {!listOpen && (
          <div className="absolute start-3 top-3 z-(--z-sticky) flex gap-1">
            <IconButton label="Show chat list" onClick={() => setListOpen(true)}>
              <PanelLeft className="size-4.5" />
            </IconButton>
            <IconButton label="New chat" onClick={() => navigate("/chat")}>
              <SquarePen className="size-4.5" />
            </IconButton>
          </div>
        )}

        {chat ? (
          <>
            <div data-thread className="quiet-scroll min-h-0 flex-1 overflow-y-auto">
              <Thread chat={chat} />
            </div>
            <div className="mx-auto w-full max-w-3xl shrink-0 px-4 pb-3">
              <Composer
                key={chat.id}
                chatId={chat.id}
                initialAgents={lastAgents}
                initialDesigner={Boolean(lastAsked?.designer)}
                onSent={() => undefined}
              />
            </div>
          </>
        ) : (
          <div className="quiet-scroll relative flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto px-4 pb-[6vh]">
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 top-0 h-[60%] animate-fade-in"
              style={{
                background: "radial-gradient(60% 70% at 50% 0%, rgb(47 107 237 / 0.09), rgb(161 73 214 / 0.05) 45%, transparent 75%)",
              }}
            />
            {chatId && <p className="mb-4 text-caption text-ink-2">That chat no longer exists. Start a new one below.</p>}
            <h1 className="relative mb-2 animate-rise-in text-center text-[1.875rem] leading-tight font-semibold tracking-tight text-ink">
              {startWithDesigner ? "Which agents does your company need?" : "What should your agents work on?"}
            </h1>
            <p className="relative mb-8 max-w-[65ch] animate-rise-in text-center text-body text-ink-2 [animation-delay:60ms]">
              {startWithDesigner
                ? "Tell the team designer what your company does and which work repeats. It asks what it needs, then proposes agents for you to review."
                : `Pick one or more agents, then ask a question or describe the work. ${enabledCount === 0 ? "You need an agent first." : ""}`}
            </p>
            <div className="relative w-full max-w-3xl animate-rise-in [animation-delay:100ms]">
              {enabledCount === 0 && !canDesign ? (
                <a
                  href={href("/agents/new")}
                  className="mx-auto flex h-10 w-fit items-center gap-2 rounded-lg bg-accent px-4 text-label text-white hover:bg-accent-strong"
                >
                  <Plus className="size-4" />
                  Create an agent
                </a>
              ) : (
                <Composer
                  key={startWithDesigner ? "design" : "new"}
                  chatId={null}
                  initialAgents={[]}
                  initialDesigner={startWithDesigner}
                  quickPick
                  onSent={(id) => navigate(`/chat/${id}`)}
                />
              )}
            </div>
            <RecentHint />
          </div>
        )}
      </div>
    </div>
  );
}

function RecentHint() {
  const latest = useStore((s) => s.chats[0]);
  if (!latest) return null;
  return (
    <a href={href(`/chat/${latest.id}`)} className="mt-6 text-caption text-ink-2 hover:text-ink hover:underline hover:underline-offset-4">
      Continue “{latest.title}” · {relative(latest.updatedAt).toLowerCase()}
    </a>
  );
}
