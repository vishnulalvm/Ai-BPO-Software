import { useQuery } from "@tanstack/react-query";
import { Download, X } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { filePreview } from "../api/writes";
import { ApiError, errorMessage, type Schemas } from "../lib/api";
import { fileBytes, fileWhat } from "../lib/files";
import { useDownload } from "../lib/useDownload";
import { useStore } from "../store/useStore";
import type { Attachment } from "../types";
import { FileAbout, FileMark } from "./Files";
import { Button, IconButton } from "./ui/Button";
import { useOverlay } from "./ui/Overlay";
import { DocumentViewer } from "./viewers/DocumentViewer";
import { ImageViewer } from "./viewers/ImageViewer";
import { PdfViewer } from "./viewers/PdfViewer";
import { SheetViewer } from "./viewers/SheetViewer";
import { TextViewer } from "./viewers/TextViewer";
import { Problem, Waiting } from "./viewers/parts";

/** What there is to show: the file's own bytes, or what the server read in it. */
type Content = { bytes: Blob } | { preview: Schemas["FilePreview"] };

/** The browser draws a PDF and an image itself. What the others hold, the server says. */
const isDrawn = (file: Attachment) => file.kind === "pdf" || file.kind === "image";

async function read(file: Attachment, signal: AbortSignal): Promise<Content> {
  return isDrawn(file) ? { bytes: await fileBytes(file, signal) } : { preview: await filePreview(file.id, signal) };
}

function Shown({ file, content, onDownload }: { file: Attachment; content: Content; onDownload: () => void }) {
  const { name } = file;
  if ("bytes" in content) {
    const Viewer = file.kind === "pdf" ? PdfViewer : ImageViewer;
    return <Viewer name={name} bytes={content.bytes} onDownload={onDownload} />;
  }
  const { kind, sheets, blocks, text, more } = content.preview;
  if (kind === "sheet") return <SheetViewer name={name} sheets={sheets} more={more} />;
  if (kind === "document") return <DocumentViewer name={name} blocks={blocks} more={more} />;
  return <TextViewer name={name} text={text ?? ""} more={more} />;
}

/**
 * One file, over whatever is open: the whole screen on a phone, a large window on a computer. To look at and to
 * download. Nothing is changed here.
 */
export default function FileViewer({ file }: { file: Attachment }) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const close = useStore((s) => s.closeFile);
  const { download } = useDownload(file);
  useOverlay(ref, close);

  const kept = file.status === "ready";
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ["file-content", file.id],
    queryFn: ({ signal }) => read(file, signal),
    enabled: kept,
    // Read anew each time the file is opened, and out of memory as soon as it is closed.
    staleTime: Infinity,
    gcTime: 0,
  });
  const failure = data || isFetching ? null : error;
  // Taken away since the list was read: there is nothing to try again or to download.
  const gone = !kept || (failure instanceof ApiError && failure.outOfDate);

  useEffect(() => {
    // A button that had the focus can go away with what it belonged to. Escape is only heard inside the viewer.
    if (document.activeElement === document.body) ref.current?.focus({ preventScroll: true });
  });

  return (
    <div className="fixed inset-0 z-(--z-modal) sm:p-6">
      <div className="absolute inset-0 animate-fade-in bg-ink/30" onClick={close} aria-hidden="true" />
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="relative mx-auto flex h-full max-w-6xl animate-pop-in flex-col overflow-hidden bg-surface outline-none motion-reduce:animate-none sm:rounded-xl sm:border sm:border-line sm:shadow-pop"
      >
        <header className="flex shrink-0 items-center gap-3 border-b border-line py-2.5 ps-4 pe-3">
          <FileMark file={file} />
          <div className="min-w-0 flex-1">
            <h2 id={titleId} title={file.name} className="truncate text-heading">
              {file.name}
            </h2>
            <p className="truncate text-caption text-ink-2">
              <FileAbout file={file} what={fileWhat(file)} />
            </p>
          </div>
          {!gone && (
            <Button icon={<Download className="size-4" aria-hidden="true" />} onClick={() => void download()}>
              Download
            </Button>
          )}
          <IconButton label="Close file" onClick={close}>
            <X className="size-4" />
          </IconButton>
        </header>
        {!kept ? (
          <Problem message="This file is no longer kept, so it can't be opened." />
        ) : data ? (
          <Shown file={file} content={data} onDownload={() => void download()} />
        ) : failure ? (
          <Problem
            message={errorMessage(failure)}
            onRetry={gone ? undefined : () => void refetch()}
            onDownload={gone ? undefined : () => void download()}
          />
        ) : (
          <Waiting />
        )}
      </div>
    </div>
  );
}
