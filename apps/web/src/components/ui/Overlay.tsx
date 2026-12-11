import { X } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { cn } from "../../lib/format";
import { IconButton } from "./Button";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Focus management shared by modals and the drawer: move focus in, trap Tab, close on Escape, restore focus. */
export function useOverlay(ref: RefObject<HTMLElement | null>, onClose: () => void) {
  const close = useRef(onClose);
  useLayoutEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const previous = document.activeElement as HTMLElement | null;
    const initial = el.querySelector<HTMLElement>("[data-autofocus]") ?? el;
    initial.focus({ preventScroll: true });

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        close.current();
        return;
      }
      if (e.key !== "Tab") return;
      const items = [...el.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((n) => n.offsetParent !== null);
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return;
      if (e.shiftKey && (document.activeElement === first || document.activeElement === el)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    el.addEventListener("keydown", onKey);
    return () => {
      el.removeEventListener("keydown", onKey);
      previous?.focus?.({ preventScroll: true });
    };
  }, [ref]);
}

interface ModalProps {
  title: string;
  description?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  width?: "sm" | "md" | "lg";
  /**
   * At the side of the page, its whole height, with the page still to be seen beside it: for a form a person
   * fills in while looking at what is behind it. Otherwise in the middle.
   */
  side?: boolean;
}

const WIDTH = { sm: "max-w-md", md: "max-w-xl", lg: "max-w-2xl" };

export function Modal({ title, description, onClose, children, footer, width = "md", side = false }: ModalProps) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useOverlay(ref, onClose);

  return (
    <div className={cn("fixed inset-0 z-(--z-modal)", !side && "flex items-end justify-center sm:items-center sm:p-6")}>
      <div className={cn("absolute inset-0 animate-fade-in", side ? "bg-ink/12" : "bg-ink/30")} onClick={onClose} aria-hidden="true" />
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={cn(
          "flex w-full flex-col bg-surface outline-none",
          side
            ? "absolute inset-y-0 end-0 max-w-130 animate-drawer-in shadow-drawer motion-reduce:animate-none"
            : cn("relative max-h-[92dvh] animate-pop-in rounded-t-xl border border-line shadow-pop sm:rounded-xl", WIDTH[width]),
        )}
      >
        <header className="flex items-start gap-4 border-b border-line px-5 py-4">
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-heading">
              {title}
            </h2>
            {description && <p className="mt-1 text-caption text-ink-2">{description}</p>}
          </div>
          <IconButton label="Close dialog" size="sm" onClick={onClose}>
            <X className="size-4" />
          </IconButton>
        </header>
        <div className="quiet-scroll min-h-0 flex-1 overflow-y-auto px-5 py-5">{children}</div>
        {footer && <footer className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</footer>}
      </div>
    </div>
  );
}
