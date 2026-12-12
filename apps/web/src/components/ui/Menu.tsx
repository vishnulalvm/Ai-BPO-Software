import { Check } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { cn } from "../../lib/format";

/**
 * Closes a popover on outside click or Escape. An open popover takes the Escape for itself: inside a dialog
 * or a drawer, the key closes the list first and whatever is around it only when pressed again.
 */
export function useDismiss(open: boolean, onClose: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      onClose();
    };
    document.addEventListener("pointerdown", onPointer);
    // On the way down, before the dialog's own listener hears it.
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open, onClose]);
  return ref;
}

export interface MenuItem {
  label: string;
  icon?: ReactNode;
  onSelect: () => void;
  disabled?: boolean;
  danger?: boolean;
  hint?: string;
  /** Marks the current choice with a check. */
  selected?: boolean;
  /** Draws a rule above this item, to start a new group. */
  separated?: boolean;
}

interface MenuProps {
  /** Render prop for the trigger so callers keep control of its look. */
  trigger: (props: { onClick: () => void; "aria-expanded": boolean; "aria-haspopup": "menu" }) => ReactNode;
  items: MenuItem[];
  align?: "start" | "end";
  width?: string;
  /** Small caption above the items. */
  heading?: string;
}

export function Menu({ trigger, items, align = "end", width = "w-52", heading }: MenuProps) {
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));

  return (
    <div ref={ref} className="relative">
      {trigger({ onClick: () => setOpen((v) => !v), "aria-expanded": open, "aria-haspopup": "menu" })}
      {open && (
        <div
          role="menu"
          className={cn(
            "absolute top-full z-(--z-dropdown) mt-1 animate-pop-in rounded-lg border border-line bg-surface p-1 shadow-pop",
            width,
            align === "end" ? "end-0" : "start-0",
          )}
        >
          <MenuItems heading={heading} items={items} onPick={() => setOpen(false)} />
        </div>
      )}
    </div>
  );
}

/** The lines of a menu. `onPick` runs before the chosen item does what it does. */
function MenuItems({ heading, items, onPick }: { heading?: string; items: MenuItem[]; onPick: () => void }) {
  return (
    <>
      {heading && <p className="truncate px-2 pt-1 pb-1.5 text-caption text-ink-3">{heading}</p>}
      {items.map((item, index) => (
        <button
          // Two companies may share a name, so the label alone is not a safe key.
          key={`${index}:${item.label}`}
          type="button"
          role="menuitem"
          disabled={item.disabled}
          onClick={() => {
            onPick();
            item.onSelect();
          }}
          className={cn(
            "relative flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-start text-label transition-colors hover:bg-paper-2 focus-visible:bg-paper-2 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-45",
            item.danger ? "text-bad" : "text-ink",
            item.separated && "mt-2 before:absolute before:inset-x-1 before:-top-1 before:h-px before:bg-line",
          )}
        >
          {item.icon && <span className={cn("[&>svg]:size-4", item.danger ? "text-bad" : "text-ink-2")}>{item.icon}</span>}
          <span className="min-w-0 flex-1">
            {item.label}
            {item.hint && <span className="block text-caption font-normal text-ink-2">{item.hint}</span>}
          </span>
          {item.selected && <Check className="size-4 shrink-0 text-accent" />}
        </button>
      ))}
    </>
  );
}

interface MenuAtProps {
  /** Where on the screen it opens: the place that was clicked, or the corner of what opened it. */
  at: { x: number; y: number };
  items: MenuItem[];
  heading?: string;
  width?: string;
  /** What it is a menu of, for a screen reader. */
  label: string;
  onClose: () => void;
}

/**
 * A menu that opens at a point: under a right click, or beside a button that is not part of the page's own
 * flow. It stays on the screen whatever the point, takes the keyboard while it is open, and closes on a
 * choice, a click elsewhere or Escape.
 */
export function MenuAt({ at, items, heading, width = "w-56", label, onClose }: MenuAtProps) {
  const ref = useDismiss(true, onClose);

  useLayoutEffect(() => {
    const menu = ref.current;
    if (!menu) return;
    const edge = 8;
    menu.style.left = `${Math.max(edge, Math.min(at.x, window.innerWidth - menu.offsetWidth - edge))}px`;
    menu.style.top = `${Math.max(edge, Math.min(at.y, window.innerHeight - menu.offsetHeight - edge))}px`;
    menu.querySelector<HTMLElement>("[role=menuitem]:not(:disabled)")?.focus();
  }, [at.x, at.y, ref]);

  // When it closes, the keyboard goes back to where it was, unless what was chosen took it elsewhere.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    return () => {
      if (before?.isConnected && (document.activeElement === document.body || !document.activeElement)) before.focus();
    };
  }, []);

  const onKey = (e: ReactKeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const lines = [...(ref.current?.querySelectorAll<HTMLElement>("[role=menuitem]:not(:disabled)") ?? [])];
    const now = lines.indexOf(document.activeElement as HTMLElement);
    lines[(now + (e.key === "ArrowDown" ? 1 : -1) + lines.length) % lines.length]?.focus();
  };

  // It is drawn at the end of the page, so that nothing it was opened in can clip or move it. What happens in
  // it stays in it: the card or column under the pointer must not take a click on the menu for its own.
  return createPortal(
    <div
      ref={ref}
      role="menu"
      aria-label={label}
      onKeyDown={onKey}
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => e.stopPropagation()}
      onContextMenu={(e) => {
        e.preventDefault();
        e.stopPropagation();
      }}
      className={cn(
        "quiet-scroll fixed z-(--z-overlay) max-h-[calc(100dvh-1rem)] animate-pop-in overflow-y-auto rounded-lg border border-line bg-surface p-1 shadow-pop",
        width,
      )}
      style={{ left: at.x, top: at.y }}
    >
      <MenuItems heading={heading} items={items} onPick={onClose} />
    </div>,
    document.body,
  );
}
