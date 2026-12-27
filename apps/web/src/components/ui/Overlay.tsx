import { X } from "lucide-react";
import { createContext, useContext, useEffect, useId, useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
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
  width?: "sm" | "md" | "lg" | "xl" | "full";
  /**
   * As tall as the window lets it be, whatever is in it, so that it does not jump when its content changes.
   * The body then lays itself out: it has no padding and does not scroll by itself.
   */
  fill?: boolean;
  /**
   * At the side of the page, its whole height, with the page still to be seen beside it: for a form a person
   * fills in while looking at what is behind it. Otherwise in the middle.
   */
  side?: boolean;
}

/** Whether something is shown inside a dialog. */
const InDialog = createContext(false);

const WIDTH = { sm: "max-w-md", md: "max-w-xl", lg: "max-w-2xl", xl: "max-w-4xl", full: "max-w-7xl" };

export function Modal({ title, description, onClose, children, footer, width = "md", side = false, fill = false }: ModalProps) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const nested = useContext(InDialog);
  useOverlay(ref, onClose);

  const dialog = (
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
          fill && (width === "full" ? "h-[92dvh]" : "h-[92dvh] sm:h-[min(46rem,92dvh)]"),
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
        <div className={cn("min-h-0 flex-1", fill ? "flex flex-col" : "quiet-scroll overflow-y-auto px-5 py-5")}>
          <InDialog.Provider value={true}>{children}</InDialog.Provider>
        </div>
        {footer && <footer className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</footer>}
      </div>
    </div>
  );
  // A dialog opened from another one is drawn at the end of the page, so that the first can neither clip nor
  // move it, and a key pressed in it is not the first one's too.
  return nested ? createPortal(dialog, document.body) : dialog;
}
