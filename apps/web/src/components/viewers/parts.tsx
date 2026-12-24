import { CircleAlert, Download, Loader, RotateCcw } from "lucide-react";
import { useEffect, useRef, type ReactNode, type RefObject } from "react";
import { cn } from "../../lib/format";
import { Button } from "../ui/Button";

/** What every viewer shows its file in: the part that scrolls, with the keyboard too. */
export function Pane({
  label,
  className,
  children,
  ref,
  onScroll,
}: {
  label: string;
  className?: string;
  children: ReactNode;
  ref?: RefObject<HTMLDivElement | null>;
  onScroll?: () => void;
}) {
  const own = useRef<HTMLDivElement>(null);
  const pane = ref ?? own;
  useEffect(() => {
    // The file has arrived: the arrow keys scroll it at once, unless the person has gone to a button meanwhile.
    const box = pane.current;
    if (box && document.activeElement === box.closest("[role=dialog]")) box.focus({ preventScroll: true });
  }, [pane]);
  return (
    <div
      ref={pane}
      onScroll={onScroll}
      role="region"
      aria-label={label}
      tabIndex={0}
      className={cn("quiet-scroll min-h-0 flex-1 overflow-auto bg-paper focus-visible:-outline-offset-2", className)}
    >
      {children}
    </div>
  );
}

/** The white sheet of paper a document or a text is read on. */
export function Paper({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto min-h-full max-w-3xl bg-surface px-5 py-6 text-[0.9375rem] leading-relaxed text-ink sm:my-6 sm:min-h-0 sm:rounded-lg sm:border sm:border-line sm:px-12 sm:py-10">
      {children}
    </div>
  );
}

export function Waiting() {
  return (
    <p role="status" className="flex flex-1 items-center justify-center gap-2 bg-paper p-6 text-label font-normal text-ink-2">
      <Loader className="size-4 animate-spin" aria-hidden="true" />
      Opening the file…
    </p>
  );
}

/** Why the file is not shown, and what the person can do instead. */
export function Problem({ message, onRetry, onDownload }: { message: string; onRetry?: () => void; onDownload?: () => void }) {
  return (
    <div role="alert" className="flex flex-1 flex-col items-center justify-center gap-4 bg-paper p-6 text-center">
      <CircleAlert className="size-6 text-ink-3" aria-hidden="true" />
      <p className="max-w-[48ch] text-body text-ink">{message}</p>
      {(onRetry || onDownload) && (
        <div className="flex flex-wrap justify-center gap-2">
          {onRetry && (
            <Button
              variant="primary"
              icon={<RotateCcw className="size-4" aria-hidden="true" />}
              onClick={(e) => {
                // This button goes away: the focus stays in the viewer, or Escape would not reach it.
                e.currentTarget.closest<HTMLElement>("[role=dialog]")?.focus({ preventScroll: true });
                onRetry();
              }}
            >
              Try again
            </Button>
          )}
          {onDownload && (
            <Button icon={<Download className="size-4" aria-hidden="true" />} onClick={onDownload}>
              Download instead
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

/** Said at the end of what is shown when the file holds more. */
export function MoreLine({ children }: { children: ReactNode }) {
  return <p className="border-t border-line bg-surface px-4 py-2.5 text-caption text-ink-2">{children}</p>;
}
