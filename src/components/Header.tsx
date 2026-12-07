import { Bot, Columns3, MessageSquare, Settings, type LucideIcon } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { cn } from "../lib/format";
import { href, type PageId } from "../lib/route";
import { useStore } from "../store/useStore";

const TABS: { page: PageId; label: string; icon: LucideIcon }[] = [
  { page: "chat", label: "Chat", icon: MessageSquare },
  { page: "board", label: "Board", icon: Columns3 },
  { page: "agents", label: "Agents", icon: Bot },
];

export function Logo() {
  return (
    <svg viewBox="0 0 32 32" className="size-7 shrink-0" aria-hidden="true">
      <defs>
        <linearGradient id="logo-grad" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#4f7ff5" />
          <stop offset="1" stopColor="#2a5bd8" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill="url(#logo-grad)" />
      <path d="M9 21V11h6.5a3.5 3.5 0 0 1 0 7H13" fill="none" stroke="#fff" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="22" cy="20.5" r="1.9" fill="#fff" />
    </svg>
  );
}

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

export function Header({ page }: { page: PageId }) {
  const company = useStore((s) => s.company.name);
  const pending = useStore((s) => s.approvals.filter((a) => a.status === "pending").length);

  return (
    <header className="relative z-(--z-sticky) flex h-15 shrink-0 items-center gap-3 border-b border-line bg-surface/90 px-4 backdrop-blur sm:gap-5 sm:px-6">
      <a href={href("/chat")} className="flex min-w-0 items-center gap-2.5 rounded-md" aria-label={`${company}, go to chat`}>
        <Logo />
        <span className="truncate text-heading max-md:hidden">{company}</span>
      </a>
      <span aria-hidden="true" className="h-5 w-px bg-line max-md:hidden" />

      <Tabs page={page} />

      <div className="ms-auto flex items-center gap-2">
        {pending > 0 && (
          <a
            href={href("/board?filter=approval")}
            className="flex h-8 items-center gap-1.5 rounded-full bg-warn-soft px-3 text-caption font-medium text-warn transition-colors hover:bg-warn-soft/70 max-sm:hidden"
          >
            <span className="size-1.5 rounded-full bg-warn" aria-hidden="true" />
            {pending} waiting for you
          </a>
        )}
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
      </div>
    </header>
  );
}
