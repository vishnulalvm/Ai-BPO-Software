import { Check } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "../../lib/format";

/** Closes a popover on outside click or Escape. */
export function useDismiss(open: boolean, onClose: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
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
          {heading && <p className="px-2 pt-1 pb-1.5 text-caption text-ink-3">{heading}</p>}
          {items.map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              disabled={item.disabled}
              onClick={() => {
                setOpen(false);
                item.onSelect();
              }}
              className={cn(
                "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-start text-label transition-colors hover:bg-paper-2 disabled:pointer-events-none disabled:opacity-45",
                item.danger ? "text-bad" : "text-ink",
              )}
            >
              {item.icon && <span className="text-ink-2 [&>svg]:size-4">{item.icon}</span>}
              <span className="min-w-0 flex-1">
                {item.label}
                {item.hint && <span className="block text-caption font-normal text-ink-2">{item.hint}</span>}
              </span>
              {item.selected && <Check className="size-4 shrink-0 text-accent" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
