import { CircleAlert, Download, FileSpreadsheet, FileText, Image as ImageIcon, Loader, Mail, X } from "lucide-react";
import { fileFacts, fileSize } from "../lib/files";
import { cn } from "../lib/format";
import { useDownload } from "../lib/useDownload";
import type { Upload } from "../lib/useUploads";
import { useStore } from "../store/useStore";
import type { Attachment, FileKind } from "../types";

const ICON: Record<FileKind, typeof FileText> = {
  pdf: FileText,
  image: ImageIcon,
  sheet: FileSpreadsheet,
  document: FileText,
  email: Mail,
};

/**
 * The files a form is about to attach: one chip per file with how far it is, and a line for each file that
 * was not attached, with the reason.
 */
export function UploadTray({ uploads, onRemove, className }: { uploads: Upload[]; onRemove: (key: string) => void; className?: string }) {
  const chips = uploads.filter((upload) => upload.state !== "failed");
  const failed = uploads.filter((upload) => upload.state === "failed");
  if (!uploads.length) return null;
  return (
    <div className={cn("space-y-1.5", className)}>
      {chips.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {chips.map((upload) => (
            <li
              key={upload.key}
              className="inline-flex h-7 max-w-full items-center gap-1.5 rounded-lg border border-line ps-2 pe-1 text-caption text-ink sm:max-w-64"
            >
              {upload.state === "ready" ? (
                <FileText className="size-3.5 shrink-0 text-accent" aria-hidden="true" />
              ) : (
                <Loader className="size-3.5 shrink-0 animate-spin text-ink-3" aria-hidden="true" />
              )}
              <span className="truncate">{upload.name}</span>
              <span className="tnum shrink-0 text-ink-3" role={upload.state === "ready" ? undefined : "status"}>
                {upload.state === "sending"
                  ? `${Math.round(upload.sent * 100)}%`
                  : upload.state === "checking"
                    ? "Checking…"
                    : fileSize(upload.size)}
              </span>
              <button
                type="button"
                aria-label={`Remove ${upload.name}`}
                onClick={() => onRemove(upload.key)}
                className="flex size-5 shrink-0 items-center justify-center rounded-full text-ink-2 hover:bg-paper-2 hover:text-ink"
              >
                <X className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {failed.length > 0 && (
        <ul role="alert" className="space-y-1">
          {failed.map((upload) => (
            <li key={upload.key} className="flex items-start gap-2 rounded-lg bg-bad-soft px-2.5 py-1.5 text-caption text-ink">
              <CircleAlert className="mt-px size-3.5 shrink-0 text-bad" aria-hidden="true" />
              <span className="min-w-0 flex-1 break-words">{upload.problem}</span>
              <button
                type="button"
                aria-label={`Dismiss ${upload.name}`}
                onClick={() => onRemove(upload.key)}
                className="flex size-5 shrink-0 items-center justify-center rounded-full text-ink-2 hover:bg-surface hover:text-ink"
              >
                <X className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The mark that says what kind of file it is. */
export function FileMark({ file }: { file: Attachment }) {
  const Icon = ICON[file.kind ?? "document"];
  return (
    <span
      className={cn(
        "flex size-8 shrink-0 items-center justify-center rounded-lg",
        file.status === "ready" ? "bg-accent-soft text-accent" : "bg-paper-2 text-ink-3",
      )}
    >
      <Icon className="size-4" aria-hidden="true" />
    </span>
  );
}

/** A file's facts in one line, and which agent created it when one did. */
export function FileAbout({ file, what }: { file: Attachment; what?: string }) {
  const agent = useStore((s) => s.agents.find((one) => one.id === file.agentId)?.name);
  if (file.status !== "ready") return <>No longer kept</>;
  // Without an agent it was the Opsdesk assistant. An agent that is not in the list was removed.
  const maker = file.made && (agent ?? (file.agentId ? "a removed agent" : "Opsdesk"));
  return (
    <>
      {maker && <>Created by {maker} · </>}
      {what && <>{what}, </>}
      {fileFacts(file)}
    </>
  );
}

/** One file. Its name opens it in the viewer. A file that is no longer kept is shown by name only. */
export function FileCard({ file, onRemove, removing }: { file: Attachment; onRemove?: () => void; removing?: boolean }) {
  const viewFile = useStore((s) => s.viewFile);
  const { downloading, download } = useDownload(file);
  const kept = file.status === "ready";

  const text = (
    <span className="min-w-0 text-start">
      <span className={cn("block truncate text-label font-normal", !kept && "text-ink-2")}>{file.name}</span>
      <span className="block truncate text-caption text-ink-3">
        <FileAbout file={file} />
      </span>
    </span>
  );

  return (
    <span className="inline-flex h-12 max-w-full items-center gap-1 rounded-xl border border-line bg-surface ps-2 pe-1.5 sm:max-w-72">
      {kept ? (
        <button
          type="button"
          onClick={() => viewFile(file)}
          title={`Open ${file.name}`}
          className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg pe-1.5 hover:[&_.text-label]:underline hover:[&_.text-label]:underline-offset-4"
        >
          <FileMark file={file} />
          {text}
        </button>
      ) : (
        <span className="flex min-w-0 flex-1 items-center gap-2.5 pe-1.5">
          <FileMark file={file} />
          {text}
        </span>
      )}
      {kept && (
        <button
          type="button"
          aria-label={`Download ${file.name}`}
          title="Download"
          onClick={() => void download()}
          disabled={downloading}
          className="flex size-7 shrink-0 items-center justify-center rounded-md text-ink-2 hover:bg-paper-2 hover:text-ink"
        >
          <Download className="size-3.5" />
        </button>
      )}
      {onRemove && (
        <button
          type="button"
          aria-label={`Remove ${file.name}`}
          title="Remove from the task"
          onClick={onRemove}
          disabled={removing}
          className="flex size-7 shrink-0 items-center justify-center rounded-md text-ink-2 hover:bg-paper-2 hover:text-ink disabled:opacity-45"
        >
          <X className="size-3.5" />
        </button>
      )}
    </span>
  );
}

export function FileCards({ files, align = "start" }: { files: Attachment[]; align?: "start" | "end" }) {
  return (
    // As wide as its column and no wider: a long name is cut short, not pushed off the screen.
    <ul className={cn("flex w-full flex-wrap gap-1.5", align === "end" && "justify-end")}>
      {files.map((file) => (
        <li key={file.id} className="max-w-full min-w-0">
          <FileCard file={file} />
        </li>
      ))}
    </ul>
  );
}
