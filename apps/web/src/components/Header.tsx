import { Bot, Building2, Columns3, LogOut, MessageSquare, Plus, Settings, UserRound, type LucideIcon } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { cn, initials } from "../lib/format";
import { ROLE_LABEL } from "../lib/permissions";
import { href, type PageId } from "../lib/route";
import { useCan, useMembership, useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { CompanyForm } from "./CompanyForm";
import { Logo } from "./Logo";
import { NotificationBell } from "./NotificationBell";
import { Menu, type MenuItem } from "./ui/Menu";
import { Modal } from "./ui/Overlay";

const TABS: { page: PageId; label: string; icon: LucideIcon }[] = [
  { page: "chat", label: "Chat", icon: MessageSquare },
  { page: "board", label: "Board", icon: Columns3 },
  { page: "agents", label: "Agents", icon: Bot },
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
    <nav aria-label="Main" className="relative flex rounded-xl bg-paper-2/80 p-1">
      {box && (
        <span
          aria-hidden="true"
          className="absolute inset-y-1 rounded-lg bg-accent-soft shadow-[0_0_0_1px_rgb(47_107_237/0.12)] transition-[left,width] duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)]"
          style={{ left: box.left, width: box.width }}
        />
      )}
      {TABS.map(({ page: target, label, icon: Icon }) => {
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
              "relative z-1 flex h-8 items-center gap-1.5 rounded-lg px-3 text-label transition-colors duration-200",
              active ? "text-accent" : "font-normal text-ink-2 hover:text-ink",
            )}
          >
            <Icon className={cn("size-4 transition-colors", active && "text-accent")} />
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
            className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-accent-soft text-caption font-semibold text-accent transition-colors hover:bg-accent-soft/70"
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
 * Says whether changes made elsewhere are arriving. Quiet while they are: a dot. A lost connection is named,
 * because the screen may then be behind.
 */
function LiveStatus() {
  const live = useStore((s) => s.live);
  if (live === "live") {
    return (
      <span role="status" title="Live: changes show up as they happen" className="flex size-6 items-center justify-center max-sm:hidden">
        <span aria-hidden="true" className="size-2 rounded-full bg-ok" />
        <span className="sr-only">Live</span>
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
  // "Waiting for you" is only true for people who can decide.
  const pending = useCan("approvals.decide") ? pendingCount : 0;

  return (
    <header className="relative z-(--z-sticky) flex h-15 shrink-0 items-center gap-3 border-b border-line bg-surface/90 px-4 backdrop-blur sm:gap-5 sm:px-6">
      <a href={href("/chat")} className="flex min-w-0 items-center gap-2.5 rounded-md" aria-label={`${company}, go to chat`}>
        <Logo />
        <span className="truncate text-heading max-md:hidden">{company}</span>
      </a>
      <span aria-hidden="true" className="h-5 w-px bg-line max-md:hidden" />

      <Tabs page={page} />

      <div className="ms-auto flex items-center gap-2">
        <LiveStatus />
        {pending > 0 && (
          <a
            href={href("/board?filter=approval")}
            className="flex h-8 items-center gap-1.5 rounded-md bg-warn-soft px-3 text-caption font-medium text-warn transition-colors hover:bg-warn-soft/70 max-sm:hidden"
          >
            {pending} waiting for you
          </a>
        )}
        <NotificationBell />
        <a
          href={href("/settings")}
          aria-label="Settings"
          title="Settings"
          aria-current={page === "settings" ? "page" : undefined}
          className={cn(
            "group flex size-9 shrink-0 items-center justify-center rounded-xl border transition-colors",
            page === "settings" ? "border-accent/30 bg-accent-soft text-accent" : "border-line text-ink-2 hover:bg-paper hover:text-ink",
          )}
        >
          <Settings className="size-4.5 transition-transform duration-500 group-hover:rotate-90" />
        </a>
        <AccountMenu />
      </div>
    </header>
  );
}
