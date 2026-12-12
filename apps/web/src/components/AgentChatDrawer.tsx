import { Maximize2, SquarePen, X } from "lucide-react";
import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { cn } from "../lib/format";
import { navigate } from "../lib/route";
import { AGENT_STATUS_LABEL, agentStatus } from "../lib/selectors";
import { ASSISTANT, AssistantMark, Composer, Thread } from "../pages/Chat";
import { useStore } from "../store/useStore";
import type { Agent, Chat, Task } from "../types";
import { AgentMark } from "./Badges";
import { IconButton } from "./ui/Button";
import { useOverlay } from "./ui/Overlay";

/**
 * A chat with one agent beside the work: it opens over the board or the list of agents, and the page behind
 * stays where it was. It is the same chat as on the Chat page, where it is listed too. A task has its own
 * Chat tab (`TaskDetailDrawer`), which shows the same conversation component.
 */
export function AgentChatDrawer() {
  const open = useStore((s) => s.agentChat);
  const agent = useStore((s) => s.agents.find((a) => a.id === open?.agentId));
  const close = useStore((s) => s.closeAgentChat);

  // The agent was removed while the chat was open.
  useEffect(() => {
    if (open && !agent) close();
  }, [open, agent, close]);

  return open && agent ? <Drawer key={agent.id} agent={agent} /> : null;
}

/**
 * The conversation itself: the thread and the box to write in. `slot` names the chat it goes on in for this
 * page load (the agent's own, or one per task), so a drawer and a task's Chat tab do not share one by accident.
 */
export function AgentConversation({ agent, task, slot = agent.id }: { agent: Agent; task?: Task; slot?: string }) {
  const setAgentChat = useStore((s) => s.setAgentChat);
  const chatId = useStore((s) => s.agentChatIds[slot]);
  // A chat that was deleted meanwhile is not there: the next message starts a new one.
  const chat = useStore((s) => s.chats.find((c) => c.id === chatId));

  return (
    <>
      <div data-thread className={cn("quiet-scroll min-h-0 flex-1 overflow-y-auto", !chat && "flex items-center")}>
        {chat ? (
          <Thread chat={chat} />
        ) : (
          <p className="mx-auto max-w-[36ch] px-6 text-center text-body text-ink-2">
            {task
              ? `Ask ${agent.name} about this task: why it decided what it did, or what it still needs.`
              : `Ask ${agent.name} a question, or describe work for it. Work you ask for becomes a task on the board.`}
          </p>
        )}
      </div>

      <div className="shrink-0 px-3 pb-3">
        {agent.enabled ? (
          <Composer
            chatId={chat?.id ?? null}
            initialAgents={[agent.id]}
            only={agent}
            about={task}
            onSent={(id) => setAgentChat(slot, id)}
          />
        ) : (
          <p className="py-3 text-center text-caption text-ink-2">{agent.name} is switched off. Switch it on to chat with it.</p>
        )}
      </div>
    </>
  );
}

/** The chat the assistant's drawer goes on in, for this page load: `agentChatIds` under this name. */
const ASSISTANT_SLOT = "assistant";

/**
 * The Opsdesk assistant beside the work, opened from the header on any page: the same chat as on the Chat
 * page, where it is listed too. A message is for the assistant unless the person chooses agents in the box.
 */
export function AssistantChatDrawer() {
  const open = useStore((s) => s.assistantChat);
  return open ? <AssistantDrawer /> : null;
}

function AssistantDrawer() {
  const close = useStore((s) => s.closeAssistantChat);
  const setAgentChat = useStore((s) => s.setAgentChat);
  const chatId = useStore((s) => s.agentChatIds[ASSISTANT_SLOT]);
  const chat = useStore((s) => s.chats.find((c) => c.id === chatId));
  const company = useStore((s) => s.company.name);
  // A follow-up goes to whoever the last message was for, as on the Chat page.
  const lastAsked = useMemo(() => [...(chat?.messages ?? [])].reverse().find((m) => m.role === "user"), [chat]);
  const lastAgents = useMemo(() => lastAsked?.agentIds ?? [], [lastAsked]);

  return (
    <Side
      label={`Chat with the ${ASSISTANT}`}
      mark={<AssistantMark />}
      title={ASSISTANT}
      about="Changes wait for your Confirm"
      chat={chat}
      onNew={() => setAgentChat(ASSISTANT_SLOT, null)}
      onClose={close}
    >
      <div data-thread className={cn("quiet-scroll min-h-0 flex-1 overflow-y-auto", !chat && "flex items-center")}>
        {chat ? (
          <Thread chat={chat} />
        ) : (
          <p className="mx-auto max-w-[38ch] px-6 text-center text-body text-pretty text-ink-2">
            Ask about anything in {company}: tasks and their results, agents, apps, this month's use. Or say what to change. It shows you
            the change, and nothing happens until you confirm.
          </p>
        )}
      </div>
      <div className="shrink-0 px-3 pb-3">
        {/* One box for as long as the drawer is open: the person's place in it stays when the first message makes the chat. */}
        <Composer
          compact
          chatId={chat?.id ?? null}
          initialAgents={lastAgents}
          initialDesigner={Boolean(lastAsked?.designer)}
          onSent={(id) => setAgentChat(ASSISTANT_SLOT, id)}
        />
      </div>
    </Side>
  );
}

function Drawer({ agent }: { agent: Agent }) {
  const close = useStore((s) => s.closeAgentChat);
  const setAgentChat = useStore((s) => s.setAgentChat);
  const chatId = useStore((s) => s.agentChatIds[agent.id]);
  const chat = useStore((s) => s.chats.find((c) => c.id === chatId));
  const department = useStore((s) => s.company.departments.find((d) => d.id === agent.departmentId)?.name);
  const status = useStore((s) => AGENT_STATUS_LABEL[agentStatus(agent, s.tasks)]);

  return (
    <Side
      label={`Chat with ${agent.name}`}
      mark={<AgentMark agent={agent} />}
      title={agent.name}
      about={[department, status].filter(Boolean).join(", ")}
      chat={chat}
      onNew={() => setAgentChat(agent.id, null)}
      onClose={close}
    >
      <AgentConversation agent={agent} />
    </Side>
  );
}

/** The panel at the side of the page that a chat beside the work is shown in. */
function Side({
  label,
  mark,
  title,
  about,
  chat,
  onNew,
  onClose,
  children,
}: {
  label: string;
  mark: ReactNode;
  title: string;
  about: string;
  /** The chat that is shown, once there is one. */
  chat?: Chat;
  onNew: () => void;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useOverlay(ref, onClose);

  return (
    <div className="fixed inset-0 z-(--z-overlay)">
      <div className="absolute inset-0 animate-fade-in bg-ink/12" onClick={onClose} aria-hidden="true" />
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        tabIndex={-1}
        className="absolute inset-y-0 end-0 flex w-full max-w-md animate-drawer-in flex-col bg-surface shadow-drawer outline-none motion-reduce:animate-none"
      >
        <header className="flex items-center gap-3 border-b border-line py-3 ps-4 pe-3">
          {mark}
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-heading">{title}</h2>
            <p className="truncate text-caption text-ink-2">{about}</p>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {chat && (
              <>
                <IconButton label="Start a new chat" size="sm" onClick={onNew}>
                  <SquarePen className="size-4" />
                </IconButton>
                <IconButton
                  label="Open this chat on the Chat page"
                  size="sm"
                  onClick={() => {
                    onClose();
                    navigate(`/chat/${chat.id}`);
                  }}
                >
                  <Maximize2 className="size-4" />
                </IconButton>
              </>
            )}
            <IconButton label="Close chat" size="sm" onClick={onClose}>
              <X className="size-4" />
            </IconButton>
          </div>
        </header>

        {children}
      </div>
    </div>
  );
}
