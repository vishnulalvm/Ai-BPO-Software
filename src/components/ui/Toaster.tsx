import { CircleAlert, CircleCheck, Info, X } from "lucide-react";
import { useEffect } from "react";
import { useStore, type Toast } from "../../store/useStore";

const ICON = {
  success: <CircleCheck className="size-4 text-ok" />,
  info: <Info className="size-4 text-accent" />,
  warning: <CircleAlert className="size-4 text-warn" />,
  failure: <CircleAlert className="size-4 text-bad" />,
};

function ToastItem({ toast }: { toast: Toast }) {
  const dismiss = useStore((s) => s.dismissToast);
  useEffect(() => {
    const timer = window.setTimeout(() => dismiss(toast.id), 4500);
    return () => window.clearTimeout(timer);
  }, [toast.id, dismiss]);

  return (
    <div className="pointer-events-auto flex w-full animate-pop-in items-start gap-2.5 rounded-lg border border-line bg-surface py-2.5 ps-3 pe-2 shadow-pop">
      <span className="mt-0.5 shrink-0">{ICON[toast.tone]}</span>
      <p className="min-w-0 flex-1 text-label text-ink">{toast.message}</p>
      <button
        type="button"
        aria-label="Dismiss notification"
        onClick={() => dismiss(toast.id)}
        className="flex size-6 shrink-0 items-center justify-center rounded text-ink-2 hover:bg-paper-2 hover:text-ink"
      >
        <X className="size-3.5" />
      </button>
    </div>
  );
}

export function Toaster() {
  const toasts = useStore((s) => s.toasts);
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed inset-x-4 bottom-4 z-(--z-toast) flex flex-col items-center gap-2 sm:inset-x-auto sm:end-6 sm:bottom-20 sm:w-88 sm:items-end"
    >
      {toasts.map((t) => (
        <ToastItem key={t.id} toast={t} />
      ))}
    </div>
  );
}
