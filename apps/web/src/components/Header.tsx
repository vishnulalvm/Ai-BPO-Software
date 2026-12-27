import { Bot, Building2, Columns3, LogOut, MessageSquare, Plus, Settings, Sparkle, UserRound, type LucideIcon } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { cn, initials } from "../lib/format";
import { ROLE_LABEL } from "../lib/permissions";
import { href, type PageId } from "../lib/route";
import { needsHelp } from "../lib/selectors";
import { useCan, useMembership, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { CompanyForm } from "./CompanyForm";
import { Logo } from "./Logo";
import { NotificationBell } from "./NotificationBell";
import { Menu, type MenuItem } from "./ui/Menu";
import { Modal } from "./ui/Overlay";

/** Each tab's icon, and how it moves when pointed at (see the icon motions in index.css). */
const TABS: { page: PageId; label: string; icon: LucideIcon; motion: string }[] = [
  { page: "chat", label: "Chat", icon: MessageSquare, motion: "icon-wiggle" },
  { page: "board", label: "Board", icon: Columns3, motion: "icon-draw" },
  { page: "agents", label: "Agents", icon: Bot, motion: "icon-tilt" },
];

/** Pill tabs with one white indicator that slides to the active tab. */
function Tabs({ page }: { page: PageId }) {
  const refs = useRef<Record<string, HTMLAnchorElement | null>>({});
  const [box, setBox] = useState<{ left: number; width: number } | null>(null);

  useLayoutEffect(() => {
    const measure = () => {
      const el = refs.current[page];
      setBox(el ? { left: el.offsetLeft, width: el.offsetWidth } : null);
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [page]);

  return (
    <nav aria-label="Main" className="relative flex rounded-full bg-paper-2/70 p-1">
      {box && (
        <span
          aria-hidden="true"
          className="absolute inset-y-1 rounded-full bg-surface shadow-[0_1px_2px_rgb(20_24_31/0.08),0_0_0_1px_rgb(20_24_31/0.04)] transition-[left,width] duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)]"
          style={{ left: box.left, width: box.width }}
        />
      )}
      {TABS.map(({ page: target, label, icon: Icon, motion }) => {
        const active = page === target;
        return (
          <a
            key={target}
            ref={(el) => {
              refs.current[target] = el;
            }}
            href={href(`/${target}`)}
            aria-current={active ? "page" : undefined}
            className={cn(
              "group relative z-1 flex h-8 items-center gap-1.5 rounded-full px-3.5 text-label transition-colors duration-200 active:scale-[0.97]",
              active ? "text-ink" : "font-normal text-ink-2 hover:text-ink",
            )}
          >
            <Icon
              className={cn(motion, "size-4 transition-colors duration-200", active ? "text-accent" : "text-ink-3 group-hover:text-ink-2")}
            />
            <span className="max-sm:sr-only">{label}</span>
          </a>
        );
      })}
    </nav>
  );
}

/** The signed-in person: switch company, start another one, manage the account, sign out. */
function AccountMenu() {
  const user = useSession((s) => s.user);
  const memberships = useSession((s) => s.memberships);
  const companyId = useSession((s) => s.companyId);
  const switchCompany = useSession((s) => s.switchCompany);
  const account = useSession((s) => s.account);
  const toast = useStore((s) => s.toast);
  const [creating, setCreating] = useState(false);

  if (!user) return null;

  const items: MenuItem[] = [
    ...memberships.map(({ company, role }): MenuItem => ({
      label: company.name,
      hint: ROLE_LABEL[role],
      icon: <Building2 />,
      selected: company.id === companyId,
      onSelect: () => {
        if (company.id === companyId) return;
        switchCompany(company.id);
        toast(`Switched to ${company.name}`, "info");
      },
    })),
    { label: "Create company", icon: <Plus />, onSelect: () => setCreating(true) },
    // Local development has no sign-in provider, so nothing to manage or sign out of.
    ...(account
      ? [
          { label: "Manage account", icon: <UserRound />, separated: true, onSelect: account.manageAccount },
          { label: "Sign out", icon: <LogOut />, onSelect: account.signOut },
        ]
      : []),
  ];

  return (
    <>
      <Menu
        width="w-64"
        heading={user.email}
        items={items}
        trigger={(props) => (
          <button
            type="button"
            aria-label={`Account menu for ${user.name}`}
            title={user.name}
            className="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent-soft text-caption font-semibold text-accent ring-0 ring-accent/20 transition-[box-shadow,transform] duration-200 hover:ring-4 active:scale-95 aria-expanded:ring-4"
            {...props}
          >
            {initials(user.name)}
          </button>
        )}
      />
      {creating && (
        <Modal
          title="Create a company"
          description="You become its owner. Your other companies stay as they are."
          width="sm"
          onClose={() => setCreating(false)}
        >
          <CompanyForm
            submitLabel="Create company"
            onCreated={() => {
              setCreating(false);
              toast("Company created. You are its owner.");
            }}
          />
        </Modal>
      )}
    </>
  );
}

/**
 * Says whether changes made elsewhere are arriving. Quiet while they are: nothing shows. A lost connection is named,
 * because the screen may then be behind.
 */
function LiveStatus() {
  const live = useStore((s) => s.live);
  if (live === "live") {
    // Nothing to see while all is well; screen readers still hear it.
    return (
      <span role="status" className="sr-only">
        Live
      </span>
    );
  }
  if (live === "retrying") {
    return (
      <span
        role="status"
        className="flex h-8 items-center gap-2 rounded-md bg-warn-soft px-3 text-caption font-medium whitespace-nowrap text-warn"
      >
        <span aria-hidden="true" className="size-2 animate-pulse rounded-full bg-warn" />
        Reconnecting…
      </span>
    );
  }
  if (live === "ended") {
    return (
      <button
        type="button"
        onClick={() => window.location.reload()}
        title="Changes made elsewhere are not arriving. Reload the page to see them."
        className="flex h-8 items-center gap-2 rounded-md bg-warn-soft px-3 text-caption font-medium whitespace-nowrap text-warn transition-colors hover:bg-warn-soft/70"
      >
        Reload to see changes
      </button>
    );
  }
  return null;
}

export function Header({ page }: { page: PageId }) {
  const membership = useMembership();
  const company = membership?.company.name ?? "Opsdesk";
  // While another company's data loads, the store still holds the last one's. Do not count it.
  const loaded = useStore((s) => s.workspaceId) === membership?.company.id;
  const pendingCount = useStore((s) => s.approvals.filter((a) => a.status === "pending").length) * (loaded ? 1 : 0);
  const stoppedCount = useStore((s) => s.tasks.filter(needsHelp).length) * (loaded ? 1 : 0);
  // What this person can do something about: requests to decide, and tasks that lack something.
  const waiting = (useCan("approvals.decide") ? pendingCount : 0) + (useCan("tasks.manage") ? stoppedCount : 0);
  // The assistant is asked from any page. On the Chat page it is the page itself.
  const canChat = useCan("chat.use");
  const askAssistant = useStore((s) => s.openAssistantChat);

  return (
    <header
      className={cn(
        "relative z-(--z-sticky) flex h-15 shrink-0 items-center gap-3 border-b px-4 sm:gap-5 sm:px-6",
        // On the chat the page's light runs up behind the header, so it has no colour of its own there, only a thin line.
        page === "chat" ? "border-line bg-transparent" : "border-line/70 bg-surface/85 backdrop-blur-md",
      )}
    >
      <a href={href("/chat")} className="group flex min-w-0 items-center gap-2.5 rounded-md" aria-label={`${company}, go to chat`}>
        <span className="transition-transform duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)] group-hover:-rotate-6 group-hover:scale-105 group-active:scale-95">
          <Logo />
        </span>
        <span className="truncate text-heading tracking-tight max-md:hidden">{company}</span>
      </a>
      <span aria-hidden="true" className="h-5 w-px bg-line max-md:hidden" />

      <Tabs page={page} />

      <div className="ms-auto flex items-center gap-1.5">
        <LiveStatus />
        {waiting > 0 && (
          <a
            href={href("/board?filter=approval")}
            className="flex h-8 items-center gap-1.5 rounded-md bg-warn-soft px-3 text-caption font-medium text-warn transition-colors hover:bg-warn-soft/70 max-sm:hidden"
          >
            {waiting} waiting for you
          </a>
        )}
        {canChat && loaded && page !== "chat" && (
          <button
            type="button"
            onClick={askAssistant}
            aria-label="Ask Opsdesk"
            title="Ask the Opsdesk assistant about your company, or have it change something"
            className="group flex h-9 shrink-0 items-center gap-1.5 rounded-full border border-line bg-surface px-3 text-label text-ink-2 transition-colors hover:border-line-2 hover:text-ink active:scale-[0.97] max-lg:size-9 max-lg:justify-center max-lg:px-0"
          >
            <Sparkle className="icon-pop size-4 text-accent" aria-hidden="true" />
            <span className="max-lg:hidden">Ask Opsdesk</span>
          </button>
        )}
        <NotificationBell />
        <a
          href={href("/settings")}
          aria-label="Settings"
          title="Settings"
          aria-current={page === "settings" ? "page" : undefined}
          className={cn(
            "group flex size-9 shrink-0 items-center justify-center rounded-full transition-colors active:scale-95",
            page === "settings" ? "bg-accent-soft text-accent" : "text-ink-2 hover:bg-paper-2 hover:text-ink",
          )}
        >
          <Settings className="size-4.5 transition-transform duration-500 group-hover:rotate-90" />
        </a>
        <AccountMenu />
      </div>
    </header>
  );
}
