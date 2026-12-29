import {
  ArrowRight,
  Building2,
  CircleCheck,
  Hourglass,
  Receipt,
  Repeat,
  ArrowUp,
  Check,
  Copy,
  Sparkles,
  ChevronDown,
  PanelLeft,
  Pencil,
  Plus,
  RotateCcw,
  Square,
  SquareCheck,
  SquarePen,
  Trash2,
  Timer,
  TriangleAlert,
  Upload,
  Network,
} from "lucide-react";
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type CSSProperties,
  type DragEvent,
  type KeyboardEvent,
} from "react";
import { AgentMark, StatusBadge } from "../components/Badges";
import { Markdown } from "../components/Markdown";
import { HUES, taskRef } from "../lib/selectors";
import { Button, IconButton } from "../components/ui/Button";
import { useDismiss } from "../components/ui/Menu";
import { firstTime } from "../lib/entrance";
import { brief, clock, cn, count, pluralize } from "../lib/format";
import { plainLine } from "../lib/markdown";
import { href, navigate, teamPlanPath } from "../lib/route";
import { useChatMessages, useTask } from "../api/details";
import { FileCards, UploadTray } from "../components/Files";
import { ACCEPT } from "../lib/files";
import { useUploads } from "../lib/useUploads";
import { useStore } from "../store/useStore";
import { useCan } from "../store/useSession";
import type { Agent, Chat, ChatChange, ChatMessage, ChatStep, Task } from "../types";

const MAX_FILES = 10;
const TITLE_MAX = 80;
const WAIT = "Wait until your files are uploaded, then send.";
/** A message this high is on one line: a line of text and the space around it. */
const ONE_LINE_PX = 44;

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
          <PanelLeft className="icon-draw size-4" />
        </IconButton>
      </div>
      <div className="px-2">
        <a
          href={href("/chat")}
          onClick={onNavigate}
          className={cn(
            "group flex h-10 items-center gap-2.5 rounded-xl px-2.5 text-label transition-[background-color,box-shadow,transform] duration-200 active:scale-[0.98]",
            !activeId ? "bg-surface text-ink shadow-card" : "text-ink hover:bg-paper-2/70",
          )}
        >
          <span className="flex size-6 items-center justify-center rounded-lg bg-accent-soft text-accent transition-transform duration-300 group-hover:scale-110">
            <SquarePen className="icon-wiggle size-3.5" />
          </span>
          New chat
        </a>
      </div>

      <p className="mt-6 px-4 pb-2 text-caption font-medium text-ink-3">Recents</p>
      <ul className="quiet-scroll min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {chats.length === 0 && <li className="px-2.5 py-2 text-caption text-ink-3">Your chats with agents show up here.</li>}
        {chats.map((chat, i) =>
          chat.id === renaming ? (
            <li key={chat.id}>
              <RenameChat chat={chat} onDone={() => setRenaming(null)} />
            </li>
          ) : (
            <li
              key={chat.id}
              data-entering={firstTime(`chat:${chat.id}`)}
              className="group relative entering:animate-rise-in"
              style={{ animationDelay: `${Math.min(i, 12) * 25}ms` }}
            >
              <a
                href={href(`/chat/${chat.id}`)}
                onClick={onNavigate}
                aria-current={chat.id === activeId ? "page" : undefined}
                className={cn(
                  "relative flex h-9 items-center rounded-xl ps-3 pe-3 text-label font-normal transition-[background-color,color,padding] duration-200 group-focus-within:pe-17 group-hover:pe-17 max-lg:pe-17",
                  chat.id === activeId ? "bg-accent-soft font-medium text-accent" : "text-ink-2 hover:bg-paper-2/70 hover:text-ink",
                )}
              >
                <span className="truncate">{chat.title}</span>
              </a>
              <span className="absolute end-1 top-1 flex translate-x-1 opacity-0 transition-[opacity,transform] duration-200 group-focus-within:translate-x-0 group-focus-within:opacity-100 group-hover:translate-x-0 group-hover:opacity-100 max-lg:translate-x-0 max-lg:opacity-100">
                <IconButton label={`Rename chat ${chat.title}`} size="sm" className="rounded-lg" onClick={() => setRenaming(chat.id)}>
                  <Pencil className="icon-wiggle size-3.5" />
                </IconButton>
                <IconButton
                  label={`Delete chat ${chat.title}`}
                  size="sm"
                  className="rounded-lg hover:bg-bad-soft hover:text-bad"
                  onClick={() => {
                    void deleteChat(chat.id);
                    if (chat.id === activeId) navigate("/chat");
                  }}
                >
                  <Trash2 className="icon-shake size-3.5" />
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

/**
 * The Opsdesk assistant's name, wherever it is shown. It is no agent of the company: a message that is for no
 * agent goes to it. It reads the whole company and proposes changes, and changes nothing itself.
 */
export const ASSISTANT = "Opsdesk assistant";

/** Opsdesk's own mark, small: the assistant speaks for the app. */
export function AssistantMark({ size = "md" }: { size?: "sm" | "md" }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex shrink-0 items-center justify-center bg-linear-to-br from-[#4f7ff5] to-[#2a5bd8]",
        size === "sm" ? "size-6 rounded-[5px]" : "size-8 rounded-md",
      )}
    >
      <svg viewBox="0 0 32 32" className="size-full">
        <path
          d="M9 21V11h6.5a3.5 3.5 0 0 1 0 7H13"
          fill="none"
          stroke="#fff"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="22" cy="20.5" r="1.9" fill="#fff" />
      </svg>
    </span>
  );
}

/** One line about an agent, for the picker: the first sentence of its description. */
function aboutAgent(agent: Agent) {
  const text = plainLine(agent.description);
  const end = text.search(/[.!?](\s|$)/);
  return end > 0 ? text.slice(0, end + 1) : text;
}

type Mode = "each" | "relay";

const MODES = [
  { value: "each", label: "Each answers", title: "Every agent answers for itself, and takes on its own task" },
  {
    value: "relay",
    label: "One after another",
    title: "The first agent answers. A task it creates is passed on in the order you picked the agents",
  },
] as const;

function AgentPicker({
  agents,
  selected,
  onToggle,
  onAll,
  open,
  setOpen,
  assistant,
  onAssistant,
  designer,
  onDesigner,
  mode,
  onMode,
  below = false,
  compact = false,
}: {
  agents: Agent[];
  selected: string[];
  onToggle: (id: string) => void;
  onAll: (all: boolean) => void;
  open: boolean;
  setOpen: (open: boolean) => void;
  /** Whether the message goes to the Opsdesk assistant: no agent is chosen, and not the designer. */
  assistant: boolean;
  onAssistant: () => void;
  /** Whether the message goes to the team designer. */
  designer: boolean;
  /** Left out for people who may not add agents: they are not offered the designer. */
  onDesigner?: () => void;
  /** How several agents share the work. */
  mode: Mode;
  onMode: (mode: Mode) => void;
  /** Open the list under the button: where the composer is high on the page, with room below it. */
  below?: boolean;
  /** Where the box is narrow: the button shows who it is for by their marks, and the names are in its title. */
  compact?: boolean;
}) {
  const ref = useDismiss(open, () => setOpen(false));
  const all = agents.length > 0 && selected.length === agents.length;
  const chosen = selected.map((id) => agents.find((a) => a.id === id)).filter((a): a is Agent => Boolean(a));
  // The picker is the one place that says who the message is for, so it names them.
  const [first] = chosen;
  const label = designer ? DESIGNER : !first ? ASSISTANT : chosen.length === 1 ? first.name : `${first.name} +${chosen.length - 1}`;

  return (
    <div ref={ref} className="relative flex h-10 min-w-0 shrink items-center">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        title={
          compact || chosen.length > 1
            ? `For ${chosen.length ? chosen.map((a) => a.name).join(", ") : label}`
            : "Choose who the message is for"
        }
        onClick={() => setOpen(!open)}
        className="flex h-9 max-w-full items-center gap-2 rounded-full ps-2.5 pe-2 text-label text-ink transition-colors hover:bg-paper-2"
      >
        {designer ? (
          <DesignerMark size="sm" />
        ) : first ? (
          <span className="flex shrink-0 -space-x-1">
            {chosen.slice(0, 3).map((agent) => (
              <span key={agent.id} className="rounded-[6px] ring-2 ring-surface">
                <AgentMark agent={agent} size="sm" />
              </span>
            ))}
          </span>
        ) : (
          <AssistantMark size="sm" />
        )}
        <span className={compact ? "sr-only" : "max-w-44 min-w-0 truncate max-sm:sr-only"}>{label}</span>
        <ChevronDown className={cn("size-4 shrink-0 text-ink-3 transition-transform duration-200", open ? "rotate-180" : "icon-drop")} />
      </button>
      {open && (
        <div
          className={cn(
            "absolute end-0 z-(--z-dropdown) flex w-84 max-w-[calc(100vw-2rem)] animate-pop-in flex-col rounded-2xl border border-line bg-surface p-1.5 shadow-pop",
            // It stays inside the window, and the agents scroll within it: a list that ran past the edge would make
            // the page scroll, and closing it would then move the page under the pointer.
            below ? "top-full mt-3 max-h-[42dvh]" : "bottom-full mb-3 max-h-[min(34rem,70dvh)]",
          )}
        >
          {/* First who is always there, Opsdesk itself and the designer; then the company's own agents. */}
          <p className="px-2.5 pt-1.5 pb-2 text-caption font-medium text-ink-2">Send to</p>
          <button
            type="button"
            aria-pressed={assistant}
            onClick={onAssistant}
            className={cn(
              "flex w-full shrink-0 items-center gap-3 rounded-xl px-2.5 py-2 text-start transition-colors hover:bg-paper",
              assistant && "bg-accent-soft/50",
            )}
          >
            <AssistantMark />
            <span className="min-w-0 flex-1">
              <span className="block text-label font-medium text-ink">{ASSISTANT}</span>
              <span className="block truncate text-caption text-ink-2">Knows and can change the company</span>
            </span>
            {assistant && <Check className="size-4 shrink-0 text-accent" strokeWidth={3} />}
          </button>
          {onDesigner && (
            <button
              type="button"
              aria-pressed={designer}
              onClick={onDesigner}
              className={cn(
                "flex w-full shrink-0 items-center gap-3 rounded-xl px-2.5 py-2 text-start transition-colors hover:bg-paper",
                designer && "bg-accent-soft/50",
              )}
            >
              <DesignerMark />
              <span className="min-w-0 flex-1">
                <span className="block text-label font-medium text-ink">{DESIGNER}</span>
                <span className="block truncate text-caption text-ink-2">Proposes new agents for your company</span>
              </span>
              {designer && <Check className="size-4 shrink-0 text-accent" strokeWidth={3} />}
            </button>
          )}
          {agents.length > 0 && (
            <div className="mt-1.5 flex items-center justify-between border-t border-line px-2.5 pt-2.5 pb-1.5">
              <span className="text-caption font-medium text-ink-2">Agents</span>
              <button type="button" onClick={() => onAll(!all)} className="text-caption font-medium text-accent hover:underline">
                {all ? "Clear" : "Select all"}
              </button>
            </div>
          )}
          <ul
            role="listbox"
            aria-multiselectable="true"
            aria-label="Agents"
            className={cn("quiet-scroll flex-1 overflow-y-auto", agents.length > 0 && "min-h-16")}
          >
            {agents.map((agent) => {
              const checked = selected.includes(agent.id);
              const about = aboutAgent(agent);
              return (
                <li key={agent.id} role="option" aria-selected={checked}>
                  <button
                    type="button"
                    onClick={() => onToggle(agent.id)}
                    title={about || undefined}
                    className={cn(
                      "flex w-full items-center gap-3 rounded-xl px-2.5 py-2 text-start transition-colors hover:bg-paper",
                      checked && "bg-accent-soft/50",
                    )}
                  >
                    <AgentMark agent={agent} size="md" />
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2">
                        <span className="truncate text-label font-medium text-ink">{agent.name}</span>
                        {agent.paused && <span className="shrink-0 text-caption text-ink-3">Paused</span>}
                      </span>
                      {about && <span className="block truncate text-caption text-ink-2">{about}</span>}
                    </span>
                    <span
                      className={cn(
                        "flex size-4.5 shrink-0 items-center justify-center rounded border transition-colors",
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
          {chosen.length > 1 && (
            <div className="mt-1 flex items-center justify-between gap-2 border-t border-line px-2.5 pt-2.5 pb-1">
              <span className="text-caption whitespace-nowrap text-ink-2">Several agents</span>
              <div
                role="radiogroup"
                aria-label="How the agents share the work"
                className="flex items-center gap-0.5 rounded-lg bg-paper-2 p-0.5"
              >
                {MODES.map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    role="radio"
                    aria-checked={mode === opt.value}
                    title={opt.title}
                    onClick={() => onMode(opt.value)}
                    className={cn(
                      "h-7 rounded-md px-2.5 text-caption font-medium whitespace-nowrap transition-colors",
                      mode === opt.value ? "bg-surface text-ink shadow-card" : "text-ink-2 hover:text-ink",
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// Questions every company's agents can answer from the first day: they need no connection, only the tasks.
const PROMPTS = [
  { text: "What is waiting for my approval?", icon: Hourglass, motion: "icon-flip" },
  { text: "Which tasks failed this week, and why?", icon: TriangleAlert, motion: "icon-shake" },
  { text: "What did you finish today?", icon: CircleCheck, motion: "icon-draw" },
];
// What the Opsdesk assistant answers from the first day: it reads the whole company.
const ARRANGE_PROMPT = { text: "Arrange my agents in a hierarchy, with leads they report to.", icon: Network, motion: "icon-lift" };
const ASSIST_PROMPTS = [
  { text: "Give me an overview of how the company is doing.", icon: Building2, motion: "icon-lift" },
  { text: "What is waiting for my approval?", icon: Hourglass, motion: "icon-flip" },
  { text: "Which tasks failed this week, and why?", icon: TriangleAlert, motion: "icon-shake" },
];
// Ways to begin with the team designer. It asks for what it still needs.
const DESIGN_PROMPTS = [
  { text: "Help me set up agents for my company.", icon: Building2, motion: "icon-lift" },
  { text: "Here is the work my team repeats every week. Which agents do we need?", icon: Repeat, motion: "icon-spin" },
  { text: "Propose a team for how we handle supplier invoices.", icon: Receipt, motion: "icon-draw" },
  { text: "Build a team with a manager and leads that agents report to.", icon: Network, motion: "icon-lift" },
];

export function Composer({
  chatId,
  initialAgents,
  initialDesigner = false,
  onSent,
  quickPick,
  only,
  about,
  compact = false,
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
  /** In a narrow place (the drawer at the side): shorter words in the box, and who it is for is said under it. */
  compact?: boolean;
}) {
  const allAgents = useStore((s) => s.agents);
  const agents = useMemo(() => allAgents.filter((a) => a.enabled), [allAgents]);
  const sendChat = useStore((s) => s.sendChat);
  const stopAnswer = useStore((s) => s.stopAnswer);
  // The answers in this chat that are being written: while the box is empty, the send button stops them.
  const chatMessages = useStore((s) => (chatId ? s.chats.find((c) => c.id === chatId)?.messages : undefined));
  const writing = useMemo(() => (chatMessages ?? []).filter((m) => m.role === "agent" && m.state === "writing"), [chatMessages]);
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
  // A message for no agent is for the Opsdesk assistant, so there is always someone to write to.
  const assistant = !designer && to.length === 0;
  // One agent alone has nobody to report to.
  const canArrange = canDesign && allAgents.length > 1;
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
  const pickAssistant = () => {
    setToDesigner(false);
    setSelected([]);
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
  const [mode, setMode] = useState<Mode>("each");
  const [sending, setSending] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);

  // A text of more than one line gets the whole width of the box, with the buttons in a row under it. It
  // keeps that until the box is empty again, so that nothing jumps while a person deletes a word.
  const [long, setLong] = useState(false);
  if (long && !text) setLong(false);

  // Grow the textarea with its content, up to its `max-height`.
  useLayoutEffect(() => {
    const el = textarea.current;
    if (!el) return;
    el.style.height = "auto";
    const needed = el.scrollHeight;
    el.style.height = `${needed}px`;
    if (text && (needed > ONE_LINE_PX || text.includes("\n"))) setLong(true);
  }, [text, long]);

  // The colour of the agent the message is for (the first, when there are several); the app's own blue otherwise.
  const tintAgent = only ?? (designer ? undefined : allAgents.find((a) => a.id === selected[0]));
  const tint = tintAgent ? HUES[tintAgent.hue].fg : "var(--color-accent)";

  /** The agents the message is for, by name. */
  const forNames = to
    .map((id) => allAgents.find((a) => a.id === id)?.name)
    .filter(Boolean)
    .join(", ");

  // The send button shows once there is something to send.
  const started = text.trim().length > 0 || files.uploads.length > 0 || sending;

  // "Edit" on a sent message puts its words back here, for the same agents, to change and send again.
  useEffect(() => {
    const take = (e: Event) => {
      const asked = (e as CustomEvent<EditRequest>).detail;
      if (asked.chatId !== chatId) return;
      setText(asked.text);
      setHint("");
      if (!only) {
        if (asked.designer && canDesign) {
          setToDesigner(true);
          setSelected([]);
        } else if (asked.assistant) {
          setToDesigner(false);
          setSelected([]);
        } else if (asked.agentIds.length) {
          const still = asked.agentIds.filter((id) => agents.some((a) => a.id === id));
          if (still.length) {
            setToDesigner(false);
            setSelected(still);
          }
        }
      }
      requestAnimationFrame(() => {
        const el = textarea.current;
        if (!el) return;
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      });
    };
    window.addEventListener(EDIT_EVENT, take);
    return () => window.removeEventListener(EDIT_EVENT, take);
  }, [chatId, only, canDesign, agents]);

  /** Who is writing, in words for the stop button. */
  const writerName = (m: ChatMessage) =>
    m.designer ? DESIGNER : m.assistant ? ASSISTANT : (allAgents.find((a) => a.id === m.agentId)?.name ?? "the agent");
  const [first] = writing;
  const stopLabel = writing.length === 1 && first ? `Stop ${writerName(first)}'s answer` : "Stop the answers";
  const stop = () => {
    if (!chatId) return;
    for (const m of writing) void stopAnswer(chatId, m.id);
  };

  // Each file starts uploading as it is added, so sending does not wait for it.
  const addFiles = (list: FileList | null) => setHint(files.add(list) ?? "");

  // Asked to wait for the files: once they are there, there is nothing left to say.
  const hint = said === WAIT && !files.busy ? "" : said;
  const something = text.trim().length > 0 || files.ready.length > 0;
  const canSend = something && !sending && !files.busy && !files.failed;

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
        style={{ "--tint": tint } as CSSProperties}
        className={cn(
          "relative rounded-[1.75rem] border bg-surface shadow-[0_1px_2px_rgb(20_24_31/0.05),0_8px_28px_-10px_rgb(20_24_31/0.18)] transition-[border-color,box-shadow] duration-300",
          // The light around the box is the colour of the agent it is for.
          "hover:border-[color-mix(in_srgb,var(--tint)_28%,var(--color-line))] hover:shadow-[0_0_0_4px_color-mix(in_srgb,var(--tint)_6%,transparent),0_8px_28px_-10px_rgb(20_24_31/0.18)]",
          "focus-within:border-[color-mix(in_srgb,var(--tint)_45%,transparent)] focus-within:shadow-[0_0_0_4px_color-mix(in_srgb,var(--tint)_12%,transparent),0_10px_30px_-12px_color-mix(in_srgb,var(--tint)_40%,transparent)]",
          dragging ? "border-accent bg-accent-soft/40" : "border-line",
        )}
      >
        {dragging && (
          <div className="pointer-events-none absolute inset-0 z-1 flex items-center justify-center gap-2 rounded-[1.75rem] text-label text-accent">
            <Upload className="size-4" />
            Drop files to attach
          </div>
        )}
        {about && (
          <label className="flex items-center gap-2 px-5 pt-3 text-caption text-ink-2">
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
        <UploadTray uploads={files.uploads} onRemove={files.remove} className="px-4 pt-3" />

        <div className={cn("flex items-end gap-1 p-2", long && "flex-wrap")}>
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
            <IconButton label="Attach files" className="size-10 rounded-full" onClick={() => fileInput.current?.click()}>
              <Plus className="icon-turn size-5" strokeWidth={1.75} />
            </IconButton>
          )}
          <textarea
            ref={textarea}
            rows={1}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setHint("");
            }}
            onKeyDown={onKeyDown}
            aria-label={
              designer
                ? "Message to the team designer"
                : only
                  ? `Message to ${only.name}`
                  : assistant
                    ? "Message to the Opsdesk assistant"
                    : "Message to your agents"
            }
            placeholder={
              designer
                ? "Describe your company and the work that repeats"
                : assistant
                  ? compact
                    ? "Ask, or say what to change"
                    : "Ask anything, or say what to change"
                  : "Ask a question or describe the work"
            }
            className={cn(
              "quiet-scroll block min-h-10 min-w-0 resize-none bg-transparent py-2 text-[0.9375rem] leading-[1.6] text-ink placeholder:text-ink-3 focus:outline-none",
              // Half the window at most: what is above the box, and its buttons, stay in view.
              long ? "order-first max-h-[min(50vh,28rem)] basis-full px-3" : "max-h-60 flex-1",
              !long && (canAttach ? "px-1.5" : "px-3"),
            )}
          />
          {long && <span aria-hidden="true" className="flex-1" />}
          {!only && (
            <AgentPicker
              agents={agents}
              selected={selected}
              open={pickerOpen}
              setOpen={setPickerOpen}
              onToggle={pickAgent}
              assistant={assistant}
              onAssistant={pickAssistant}
              onAll={(all) => {
                setToDesigner(false);
                setSelected(all ? agents.map((a) => a.id) : []);
              }}
              designer={designer}
              onDesigner={canDesign ? () => pickDesigner(!designer) : undefined}
              mode={mode}
              onMode={setMode}
              below={quickPick}
              compact={compact}
            />
          )}
          {!started && writing.length > 0 && (
            <button
              type="button"
              onClick={stop}
              aria-label={stopLabel}
              title={stopLabel}
              className="group/stop relative flex size-10 shrink-0 animate-pop-in items-center justify-center rounded-full bg-ink text-white transition-colors hover:bg-ink/85"
            >
              <span aria-hidden="true" className="absolute inset-0 animate-ping rounded-full bg-ink/15 [animation-duration:1.8s]" />
              <Square className="size-3.5 fill-current transition-transform group-hover/stop:scale-90" />
            </button>
          )}
          {started && (
            <button
              type="button"
              onClick={() => void submit()}
              aria-label="Send"
              title={files.busy ? "Wait until your files are uploaded" : files.failed ? "One file was not attached" : "Send"}
              className={cn(
                "flex size-10 shrink-0 animate-pop-in items-center justify-center rounded-full transition-colors duration-200",
                canSend
                  ? "bg-accent text-white shadow-[0_4px_12px_-2px_rgb(47_107_237/0.5)] hover:bg-accent-strong"
                  : "bg-paper-2 text-ink-3",
              )}
            >
              <ArrowUp className="icon-lift size-4.5" strokeWidth={2.5} />
            </button>
          )}
        </div>
      </div>
      {quickPick && (
        <ul aria-label="Suggestions" className="mt-6 flex flex-col items-start gap-0.5 ps-2">
          {(designer ? DESIGN_PROMPTS : assistant ? (canArrange ? [...ASSIST_PROMPTS, ARRANGE_PROMPT] : ASSIST_PROMPTS) : PROMPTS).map(
            (prompt, i) => (
              <li key={prompt.text}>
                <button
                  type="button"
                  onClick={() => {
                    setText(prompt.text);
                    textarea.current?.focus();
                  }}
                  data-entering={firstTime(`prompt:${prompt.text}`)}
                  style={{ animationDelay: `${160 + i * 50}ms` }}
                  className="group flex entering:animate-rise-in items-center gap-3.5 rounded-xl px-3 py-2.5 text-start text-body text-ink-2 transition-colors hover:bg-surface hover:text-ink"
                >
                  <prompt.icon
                    className={cn(prompt.motion, "size-4.5 shrink-0 text-ink-3 transition-colors group-hover:text-accent")}
                    strokeWidth={1.75}
                  />
                  {prompt.text}
                </button>
              </li>
            ),
          )}
        </ul>
      )}
      <p
        className={cn("mt-2 min-h-4 text-center text-caption", (quickPick || only) && !hint && "sr-only", hint ? "text-bad" : "text-ink-3")}
        aria-live="polite"
      >
        {hint ||
          (designer
            ? "The team designer proposes agents. Nothing is created until you approve it."
            : assistant
              ? "The Opsdesk assistant answers for the whole company. Nothing changes until you confirm it."
              : `${compact ? `For ${forNames}. ` : "Agents answer here. "}Work you ask for becomes a task on the board.`)}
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
      <SquareCheck className="icon-draw size-3.5 shrink-0 text-accent" aria-hidden="true" />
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
          <SquareCheck className="icon-draw size-3.5 text-accent" />
          <span className="mono">{taskRef(task)}</span>
        </span>
      </span>
      <StatusBadge status={task.status} />
    </button>
  );
}

/** What a message offers on hover: copy its words, and for one's own message, write it again. */
function MessageActions({ message, chatId, align }: { message: ChatMessage; chatId: string; align: "start" | "end" }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(t);
  }, [copied]);
  if (!message.text || message.state === "writing" || message.state === "failed") return null;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.text);
      setCopied(true);
    } catch {
      // The browser said no (no permission, or not a secure page): nothing was copied, so nothing is claimed.
    }
  };

  return (
    <div
      className={cn(
        "flex items-center gap-0.5 opacity-0 transition-opacity duration-200 group-hover/message:opacity-100 focus-within:opacity-100 max-lg:opacity-100",
        align === "end" && "justify-end",
      )}
    >
      <IconButton label={copied ? "Copied" : "Copy message"} size="sm" className="rounded-lg" onClick={() => void copy()}>
        {copied ? <Check className="size-3.5 animate-pop-in text-ok" strokeWidth={2.5} /> : <Copy className="icon-pop size-3.5" />}
      </IconButton>
      {message.role === "user" && (
        <IconButton label="Edit message" size="sm" className="rounded-lg" onClick={() => editMessage(chatId, message)}>
          <Pencil className="icon-wiggle size-3.5" />
        </IconButton>
      )}
    </div>
  );
}

/** Asks the chat's composer to take a sent message's words back, to change them and send them again. */
const EDIT_EVENT = "opsdesk:edit-message";
type EditRequest = { chatId: string; text: string; agentIds: string[]; designer: boolean; assistant: boolean };
function editMessage(chatId: string, message: ChatMessage) {
  const detail: EditRequest = {
    chatId,
    text: message.text,
    agentIds: message.agentIds ?? [],
    designer: Boolean(message.designer),
    assistant: Boolean(message.assistant),
  };
  window.dispatchEvent(new CustomEvent<EditRequest>(EDIT_EVENT, { detail }));
}

/** How long something took, the way a stopwatch says it: "0.4s", "12s", "1m 05s". */
function took(ms: number) {
  if (ms < 10_000) return `${(Math.max(0, ms) / 1000).toFixed(1)}s`;
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
}

/** What each of the agent's tools is, in the words of the person who waits. */
const TOOL_WORDS: Record<string, string> = {
  hand_over: "Passed it to the larger model",
  find_tasks: "Looked for tasks",
  list_tasks: "Listed tasks",
  read_task: "Read a task",
  waiting_approvals: "Looked at the approvals",
  create_task: "Created a task",
  create_document: "Created a file",
  create_spreadsheet: "Created an Excel file",
  read_file: "Read a file",
  open_skill: "Opened a skill",
  check_invoice: "Checked an invoice",
  suggest_note: "Suggested a note",
  suggest_improvement: "Reported an improvement",
  propose_team: "Proposed a team",
  read_agent: "Read an agent and its steps",
  read_company: "Read the company's settings",
  read_usage: "Looked at this month's use",
  recent_activity: "Read what happened lately",
  list_notes: "Read what agents are told",
  add_agent: "Proposed a new agent",
  change_agent: "Proposed a change to an agent",
  arrange_agents: "Proposed an agent hierarchy",
  change_agent_steps: "Proposed a change to an agent's steps",
  change_company: "Proposed a change to the company profile",
  connect_app: "Proposed to connect an app",
  disconnect_app: "Proposed to disconnect an app",
  give_task: "Proposed a task",
  change_task: "Proposed a change to a task",
  write_note: "Proposed a note",
  change_note: "Proposed a change to a note",
  decide_note: "Proposed a decision on a note",
  find_ledgers: "Looked in Tally's ledgers",
  find_vouchers: "Looked in Tally's vouchers",
  find_stock_items: "Looked in Tally's stock",
  list_folder: "Looked in a shared folder",
  fetch_folder_file: "Opened a file from a folder",
  find_workbooks: "Looked for workbooks",
};

function stepWords(step: ChatStep) {
  if (step.kind === "tool") {
    // A tool of an MCP server is named after the server: "desk__find_tickets".
    const [from, tool] = step.name.split("__");
    if (from && tool) return `Used ${tool.replaceAll("_", " ")} (${from.replaceAll("_", " ")})`;
    return TOOL_WORDS[step.name] ?? `Used ${step.name.replaceAll("_", " ")}`;
  }
  return { preparing: "Getting ready", thinking: "Thinking", writing: "Writing" }[step.kind];
}

/**
 * How long an agent's answer took: counting while it is written, the total when it ended, and on pointing or
 * focus each step the server recorded. Beside it, the tokens the answer used, once it has ended: what the
 * model read and wrote over all its calls, as the provider counted them. Answers older than the record show
 * nothing.
 */
function AnswerTime({ message }: { message: ChatMessage }) {
  const writing = message.state === "writing";
  const began = message.beganAt ?? message.at;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!writing) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [writing]);

  if (!writing && !message.doneAt) return null;
  const total = Math.max(0, new Date(message.doneAt ?? now).getTime() - new Date(began).getTime());
  const steps = message.steps ?? [];
  // What the steps do not cover: the answer waited to be taken on, and its text was saved.
  const rest = total - steps.reduce((sum, step) => sum + step.ms, 0);
  const rows = [
    ...(rest >= 100 ? [{ words: "Waiting to start", ms: rest }] : []),
    ...steps.map((step) => ({ words: stepWords(step), ms: step.ms })),
  ];
  const read = steps.reduce((sum, step) => sum + (step.tokensIn ?? 0), 0);
  const written = steps.reduce((sum, step) => sum + (step.tokensOut ?? 0), 0);
  const tokens = read + written;

  if (writing) {
    return (
      <span className="tnum inline-flex items-center gap-1 text-caption text-ink-3" aria-hidden="true">
        <Timer className="size-3" />
        {total < 60_000 ? `${Math.floor(total / 1000)}s` : took(total)}
      </span>
    );
  }
  return (
    <span className="group/took relative inline-flex">
      <button
        type="button"
        aria-label={tokens > 0 ? `Took ${took(total)} and ${pluralize(tokens, "token")}` : `Took ${took(total)}`}
        className="tnum inline-flex items-center gap-1 rounded text-caption text-ink-3 transition-colors hover:text-ink-2 focus-visible:text-ink-2"
      >
        <Timer className="icon-spin size-3" aria-hidden="true" />
        {took(total)}
        {tokens > 0 && (
          <>
            <span aria-hidden="true" className="px-0.5">
              ·
            </span>
            {tokens < 1000 ? pluralize(tokens, "token") : `${brief(tokens)}\u00A0tokens`}
          </>
        )}
      </button>
      {(rows.length > 0 || tokens > 0) && (
        <span
          role="tooltip"
          className="pointer-events-none absolute start-0 bottom-full z-(--z-tooltip) mb-1.5 hidden w-60 animate-fade-in rounded-xl bg-ink px-3 py-2.5 text-caption text-paper shadow-pop group-focus-within/took:block group-hover/took:block"
        >
          <span className="mb-1.5 block font-medium">How the {took(total)} went</span>
          {rows.map((row, i) => (
            <span key={i} className="flex items-baseline justify-between gap-3 py-0.5">
              <span className="truncate text-paper/80">{row.words}</span>
              <span className="tnum shrink-0">{took(row.ms)}</span>
            </span>
          ))}
          {tokens > 0 && (
            <span className="mt-1.5 block border-t border-paper/20 pt-1.5">
              <span className="flex items-baseline justify-between gap-3 py-0.5">
                <span className="text-paper/80">Tokens read</span>
                <span className="tnum shrink-0">{count(read)}</span>
              </span>
              <span className="flex items-baseline justify-between gap-3 py-0.5">
                <span className="text-paper/80">Tokens written</span>
                <span className="tnum shrink-0">{count(written)}</span>
              </span>
            </span>
          )}
        </span>
      )}
    </span>
  );
}

/** Where a change that was done can be looked at. */
function ChangeTarget({ change }: { change: ChatChange }) {
  const openTask = useStore((s) => s.openTask);
  // Asked beside the work, the drawer makes room for what the person goes to look at.
  const leave = useStore((s) => s.closeAssistantChat);
  const { targetKind: kind, targetId: id } = change;
  const look = "inline-flex shrink-0 items-center gap-1 text-caption font-medium text-accent hover:underline";
  if (kind === "task" && id) {
    return (
      <button
        type="button"
        className={look}
        onClick={() => {
          leave();
          openTask(id);
        }}
      >
        Open the task
        <ArrowRight className="size-3.5" aria-hidden="true" />
      </button>
    );
  }
  const to =
    kind === "agent" && id
      ? { path: `/agents/${id}`, words: "Open the agent" }
      : kind === "note"
        ? { path: "/settings?section=knowledge", words: "Open what agents know" }
        : kind === "integration"
          ? { path: "/settings?section=integrations", words: "Open the integrations" }
          : kind === "company"
            ? { path: "/settings?section=company", words: "Open the company profile" }
            : kind === "hierarchy"
              ? { path: "/agents?view=hierarchy", words: "Open the hierarchy" }
              : null;
  if (!to) return null;
  return (
    <a href={href(to.path)} className={look} onClick={leave}>
      {to.words}
      <ArrowRight className="size-3.5" aria-hidden="true" />
    </a>
  );
}

/**
 * A change the assistant proposed: what it is, line by line as it is now and as it would be, and the button
 * that does it. Nothing has changed while the card offers Confirm; the server does the change as the person,
 * and refuses it when what the assistant read is no longer so.
 */
function ChangeCard({ chatId, messageId, change }: { chatId: string; messageId: string; change: ChatChange }) {
  const decide = useStore((s) => s.decideChange);
  const connect = useStore((s) => s.connectIntegration);
  // Connecting is the person's own sign-in at the provider: the card starts it, like every Connect button.
  const signIn = change.kind === "connection.connect";
  const app = useStore((s) => (signIn ? s.integrations.find((one) => one.id === change.targetId) : undefined));
  const [busy, setBusy] = useState<"confirm" | "dismiss" | "connect" | null>(null);
  const [problem, setProblem] = useState("");
  const connected = signIn && app?.status === "connected";
  const done = change.status === "done" || connected;
  const open = change.status === "proposed" && !connected;

  const answer = async (decision: "confirm" | "dismiss") => {
    setBusy(decision);
    setProblem("");
    const saved = await decide(chatId, messageId, change.id, decision);
    setBusy(null);
    if (!saved.ok) setProblem(saved.message);
  };
  const begin = async () => {
    if (!change.targetId) return;
    setBusy("connect");
    const saved = await connect(change.targetId);
    // The provider's own sign-in page. The person comes back to Settings, which says how it went.
    if (saved.ok) window.location.assign(saved.value);
    else setBusy(null);
  };

  return (
    <article aria-label={change.title} className="max-w-xl rounded-xl border border-line bg-surface shadow-card">
      <div className="px-3.5 pt-3 pb-3.5">
        <h3 className="text-label text-ink">{change.title}</h3>
        <dl className="mt-2.5 space-y-2.5">
          {change.lines.map((line, i) => (
            <div key={i}>
              <dt className="text-caption text-ink-2">{line.label}</dt>
              <dd className="mt-0.5 text-body">
                {line.before && (
                  <del
                    title={line.before}
                    className={cn("line-clamp-2 break-words whitespace-pre-wrap text-ink-3", line.after ? "decoration-ink-3/60" : "")}
                  >
                    <span className="sr-only">Now: </span>
                    {line.before}
                  </del>
                )}
                {line.after && (
                  <ins className="quiet-scroll block max-h-48 overflow-y-auto break-words whitespace-pre-wrap text-ink no-underline">
                    {line.before && <span className="sr-only">Becomes: </span>}
                    {line.after}
                  </ins>
                )}
              </dd>
            </div>
          ))}
        </dl>
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 border-t border-line px-3.5 py-2.5">
        {open && (
          <>
            {signIn ? (
              <Button variant="primary" size="sm" disabled={busy !== null} onClick={() => void begin()}>
                {busy === "connect" ? "Opening sign-in…" : `Connect ${app?.name ?? "it"}`}
              </Button>
            ) : (
              <Button
                variant="primary"
                size="sm"
                icon={<Check className="size-3.5" strokeWidth={2.5} aria-hidden="true" />}
                disabled={busy !== null}
                onClick={() => void answer("confirm")}
              >
                {busy === "confirm" ? "Doing it…" : "Confirm"}
              </Button>
            )}
            <Button variant="ghost" size="sm" disabled={busy !== null} onClick={() => void answer("dismiss")}>
              Dismiss
            </Button>
            <span className="text-caption text-ink-3">
              {signIn ? "You sign in at the provider and allow Opsdesk." : "Nothing changes until you confirm."}
            </span>
          </>
        )}
        {done && (
          <>
            <p role="status" className="me-auto flex max-w-full items-start gap-1.5 text-caption text-ok">
              <CircleCheck className="mt-px size-3.5 shrink-0" aria-hidden="true" />
              <span>{connected ? `Connected${app?.account ? ` as ${app.account}` : ""}.` : (change.result ?? "Done.")}</span>
            </p>
            <ChangeTarget change={change} />
          </>
        )}
        {change.status === "dismissed" && !connected && <p className="text-caption text-ink-3">Dismissed. Nothing was changed.</p>}
      </div>
      {problem && (
        <p role="alert" className="flex items-start gap-1.5 border-t border-line px-3.5 py-2.5 text-caption text-bad">
          <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          <span>Not done. {problem}</span>
        </p>
      )}
    </article>
  );
}

function Message({ chatId, message, agents }: { chatId: string; message: ChatMessage; agents: Agent[] }) {
  const retryAnswer = useStore((s) => s.retryAnswer);
  const [asking, setAsking] = useState(false);

  if (message.role === "user") {
    const to = (message.agentIds ?? []).map((id) => agents.find((a) => a.id === id)).filter((a): a is Agent => Boolean(a));
    return (
      <div className="group/message flex flex-col items-end gap-2">
        {message.attachments && message.attachments.length > 0 && <FileCards files={message.attachments} align="end" />}
        {message.aboutTaskId && <AboutTask taskId={message.aboutTaskId} />}
        {message.text && (
          <p className="max-w-[85%] rounded-3xl bg-paper-2 px-4 py-2.5 text-[0.9375rem] whitespace-pre-wrap text-ink">{message.text}</p>
        )}
        <div className="flex items-center gap-1.5 text-caption text-ink-3">
          <MessageActions message={message} chatId={chatId} align="end" />
          To
          <span className="flex -space-x-1">
            {message.designer && <DesignerMark size="sm" />}
            {message.assistant && <AssistantMark size="sm" />}
            {to.map((a) => (
              <span key={a.id} title={a.name} className="rounded-[6px] ring-2 ring-surface">
                <AgentMark agent={a} size="sm" />
              </span>
            ))}
          </span>
          <span className="max-w-60 truncate">
            {message.designer ? DESIGNER : message.assistant ? ASSISTANT : to.length === 1 ? to[0]?.name : `${to.length} agents`}
          </span>
          <span aria-hidden="true">·</span>
          <time dateTime={message.at}>{clock(message.at)}</time>
        </div>
      </div>
    );
  }

  const agent = agents.find((a) => a.id === message.agentId);
  const name = message.designer ? DESIGNER : message.assistant ? ASSISTANT : (agent?.name ?? "Removed agent");
  const { state } = message;
  // Written again, an answer could create its task a second time: the server refuses, so it is not offered.
  const canRetry = (state === "failed" || state === "stopped") && !message.taskId;

  const retry = async () => {
    setAsking(true);
    await retryAnswer(chatId, message.id);
    setAsking(false);
  };

  return (
    <div className="group/message flex gap-3">
      {message.designer ? (
        <DesignerMark />
      ) : message.assistant ? (
        <AssistantMark />
      ) : agent ? (
        <AgentMark agent={agent} />
      ) : (
        <span className="size-8" />
      )}
      <div className="min-w-0 flex-1">
        <p className="text-label">{name}</p>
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
            <>
              <Markdown text={message.text} />
              {state === "writing" && (
                <span aria-hidden="true" className="mt-1 inline-block h-4 w-1.5 animate-pulse rounded-full bg-accent/60 align-middle" />
              )}
            </>
          ) : (
            state === "writing" && <Typing name={name} />
          )}
        </div>
        {state === "stopped" && <p className="mt-1 text-caption text-ink-3">You stopped this answer.</p>}
        {message.attachments && message.attachments.length > 0 && state !== "writing" && (
          <div className="mt-2.5">
            <FileCards files={message.attachments} />
          </div>
        )}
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
            <ArrowRight className="icon-go size-4 shrink-0 text-ink-3" aria-hidden="true" />
          </a>
        )}
        {message.changes && state !== "writing" && (
          <ul aria-label="Proposed changes" className="mt-3 space-y-2.5">
            {message.changes.map((change) => (
              <li key={change.id}>
                <ChangeCard chatId={chatId} messageId={message.id} change={change} />
              </li>
            ))}
          </ul>
        )}
        {canRetry && (
          <Button
            size="sm"
            className="mt-2.5"
            icon={<RotateCcw className="icon-spin size-3.5" />}
            aria-label={`Ask ${name} again`}
            disabled={asking}
            onClick={() => void retry()}
          >
            Try again
          </Button>
        )}
        {/* When it was written and how long it took come last, under everything the answer brought. */}
        <div className="mt-2 flex min-h-7 items-center gap-2 text-caption text-ink-3">
          <time dateTime={message.at}>{clock(message.at)}</time>
          <AnswerTime message={message} />
          <MessageActions message={message} chatId={chatId} align="start" />
        </div>
      </div>
    </div>
  );
}

/**
 * Words shown while an answer has not begun. They say only that the agent is at work, never what it is doing:
 * Opsdesk does not know that until the answer comes, and shows no progress it does not have.
 */
const WORKING_WORDS = [
  "Thinking",
  "Pondering",
  "Mulling it over",
  "Connecting the dots",
  "Brewing an answer",
  "Putting it together",
  "Weighing it up",
];

/** An answer that has not begun: the agent's model is thinking, or looking something up. */
function Typing({ name }: { name: string }) {
  const [at, setAt] = useState(() => Math.floor(Math.random() * WORKING_WORDS.length));
  useEffect(() => {
    const t = window.setInterval(() => setAt((i) => (i + 1) % WORKING_WORDS.length), 2400);
    return () => window.clearInterval(t);
  }, []);
  return (
    <span role="status" aria-label={`${name} is replying`} className="inline-flex h-8 items-center text-[0.9375rem]">
      <span key={at} aria-hidden="true" className="text-shimmer animate-fade-in">
        {WORKING_WORDS[at]}…
      </span>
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
        <div key={m.id} data-entering={firstTime(`message:${m.id}`)} className="entering:animate-rise-in">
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
  const company = useStore((s) => s.company.name);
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
            data-entering={firstTime("chat:list")}
            className="z-(--z-overlay) w-64 shrink-0 entering:animate-fade-in border-e border-line max-lg:absolute max-lg:inset-y-0 max-lg:start-0 max-lg:bg-surface max-lg:shadow-pop"
          >
            <ChatSidebar activeId={chat?.id} onNavigate={closeOnMobile} onClose={() => setListOpen(false)} />
          </aside>
        </>
      )}

      <div className="relative flex min-w-0 flex-1 flex-col">
        {!listOpen && (
          <div className="absolute start-3 top-3 z-(--z-sticky) flex gap-1">
            <IconButton label="Show chat list" onClick={() => setListOpen(true)}>
              <PanelLeft className="icon-draw size-4.5" />
            </IconButton>
            <IconButton label="New chat" onClick={() => navigate("/chat")}>
              <SquarePen className="icon-wiggle size-4.5" />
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
            <>
              {chatId && <p className="mb-4 text-caption text-ink-2">That chat no longer exists. Start a new one below.</p>}
              <h1
                data-entering={firstTime("chat:title")}
                className="relative mb-3 entering:animate-rise-in text-center text-[2rem] leading-tight font-semibold tracking-tight text-ink"
              >
                {startWithDesigner ? "Which agents does your company need?" : "How can Opsdesk help?"}
              </h1>
              <p
                data-entering={firstTime("chat:words")}
                className="relative mb-10 max-w-[60ch] entering:animate-rise-in text-center text-body text-pretty text-ink-2 [animation-delay:60ms]"
              >
                {startWithDesigner
                  ? "Tell the team designer what your company does and which work repeats. It asks what it needs, then proposes agents for you to review."
                  : `Ask about anything in ${company}, or say what to change: you confirm each change before it happens. To give work to an agent, choose it in the box.`}
              </p>
            </>
            <div
              data-entering={firstTime("chat:box")}
              className="relative w-full max-w-3xl entering:animate-rise-in [animation-delay:100ms]"
            >
              <Composer
                key={startWithDesigner ? "design" : "new"}
                chatId={null}
                initialAgents={[]}
                initialDesigner={startWithDesigner}
                quickPick
                onSent={(id) => navigate(`/chat/${id}`)}
              />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
