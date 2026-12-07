import type { ReactNode } from "react";
import { cn } from "../lib/format";
import { Button } from "./ui/Button";
import { Modal } from "./ui/Overlay";

interface PageHeaderProps {
  title: string;
  summary?: ReactNode;
  actions?: ReactNode;
}

export function PageHeader({ title, summary, actions }: PageHeaderProps) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        <h1 className="text-title">{title}</h1>
        {summary && <p className="mt-1 max-w-[70ch] text-body text-ink-2">{summary}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

/** A plain bordered surface. Sections are grouped by rules, not by shadows. */
export function Panel({
  title,
  aside,
  children,
  className,
  flush,
}: {
  title?: string;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
  flush?: boolean;
}) {
  return (
    <section className={cn("rounded-lg border border-line bg-surface", className)}>
      {title && (
        <header className="flex min-h-11 items-center justify-between gap-3 border-b border-line px-4 py-2">
          <h2 className="text-heading">{title}</h2>
          {aside}
        </header>
      )}
      <div className={flush ? "" : "p-4"}>{children}</div>
    </section>
  );
}

interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  body?: string;
  action?: ReactNode;
  compact?: boolean;
}

export function EmptyState({ icon, title, body, action, compact }: EmptyStateProps) {
  return (
    <div className={cn("flex flex-col items-center text-center", compact ? "px-4 py-6" : "px-6 py-12")}>
      {icon && <div className="mb-3 flex size-9 items-center justify-center rounded-lg bg-paper-2 text-ink-2 [&>svg]:size-4.5">{icon}</div>}
      <p className="text-label text-ink">{title}</p>
      {body && <p className="mt-1 max-w-[44ch] text-caption text-ink-2">{body}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

interface ConfirmDialogProps {
  title: string;
  body: string;
  confirmLabel: string;
  onConfirm: () => void;
  onClose: () => void;
  danger?: boolean;
}

export function ConfirmDialog({ title, body, confirmLabel, onConfirm, onClose, danger }: ConfirmDialogProps) {
  return (
    <Modal
      title={title}
      onClose={onClose}
      width="sm"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            data-autofocus
            variant={danger ? "danger" : "primary"}
            onClick={() => {
              onConfirm();
              onClose();
            }}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <p className="text-body text-ink-2">{body}</p>
    </Modal>
  );
}

/** Label and value on one ruled row, used for facts in panels and the drawer. */
export function FactRow({ label, children, strong }: { label: ReactNode; children: ReactNode; strong?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-line py-2 last:border-b-0">
      <dt className="shrink-0 text-caption text-ink-2">{label}</dt>
      <dd className={cn("min-w-0 text-end text-label", strong ? "font-semibold text-ink" : "font-normal text-ink")}>{children}</dd>
    </div>
  );
}
