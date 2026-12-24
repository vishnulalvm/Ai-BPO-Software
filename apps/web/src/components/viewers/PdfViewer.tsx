import { MoveHorizontal, ZoomIn, ZoomOut } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Button, IconButton } from "../ui/Button";
import { GAP, LEAST, MOST, fitted, inView, zoomed, type Size, type View } from "./pages";
import { Pane, Problem, Waiting } from "./parts";
import type { PdfPage } from "./pdfjs";

const same = (a: View, b: View) => a.first === b.first && a.last === b.last && a.current === b.current;

/** Gives a drawing's memory back at once: phones keep little for all drawings together, and free it late. */
function release(host: HTMLElement) {
  for (const canvas of host.querySelectorAll("canvas")) canvas.width = canvas.height = 0;
}

/** The drawing of one page. While the page is drawn at another zoom, the one before is stretched. */
function Drawing({ page, scale }: { page: PdfPage; scale: number }) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const stop = new AbortController();
    page.draw(scale, stop.signal).then(
      (layers) => {
        if (stop.signal.aborted || !host.current) return;
        release(host.current);
        host.current.replaceChildren(...layers);
        setFailed(false);
      },
      () => {
        if (!stop.signal.aborted) setFailed(true);
      },
    );
    return () => stop.abort();
  }, [page, scale]);

  useEffect(() => {
    const drawn = host.current;
    return () => {
      if (drawn) release(drawn);
    };
  }, []);

  return (
    <>
      <div ref={host} className="absolute inset-0 [&>canvas]:size-full" />
      {failed && (
        <p className="absolute inset-0 flex items-center justify-center p-6 text-center text-body text-ink-2">
          This page can't be shown. Download the file to read it.
        </p>
      )}
    </>
  );
}

function Pages({ name, pages }: { name: string; pages: PdfPage[] }) {
  const pane = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState<Size>({ width: 0, height: 0 });
  const [zoom, setZoom] = useState<number | "fit">("fit");
  const scale = zoom === "fit" ? fitted(pages, room.width) : zoom;
  const [view, setView] = useState<View>({ first: 0, last: 0, current: 0 });

  const look = useCallback(() => {
    const box = pane.current;
    if (!box) return;
    const next = inView(pages, scale, box.scrollTop, box.clientHeight);
    setView((now) => (same(now, next) ? now : next));
  }, [pages, scale]);

  useEffect(() => {
    const box = pane.current;
    if (!box) return;
    const watch = new ResizeObserver(() => setRoom({ width: box.clientWidth, height: box.clientHeight }));
    watch.observe(box);
    return () => watch.disconnect();
  }, []);

  // What was in the middle of the window stays there when the pages grow or shrink.
  const before = useRef(scale);
  useLayoutEffect(() => {
    const box = pane.current;
    if (!box) return;
    const by = scale / before.current;
    before.current = scale;
    if (by !== 1) {
      box.scrollTop *= by;
      box.scrollLeft = (box.scrollLeft + box.clientWidth / 2) * by - box.clientWidth / 2;
    }
    look();
  }, [scale, look, room.height]);

  return (
    <>
      <div className="flex shrink-0 items-center gap-1 border-b border-line px-4 py-1.5">
        <p className="tnum me-auto text-caption text-ink-2">
          Page {view.current + 1} of {pages.length}
        </p>
        {/* At the end of the zoom the button stays: one that is switched off loses the keyboard's place. */}
        <IconButton label="Zoom out" size="sm" aria-disabled={scale <= LEAST} onClick={() => setZoom(zoomed(scale, -1))}>
          <ZoomOut className="size-4" />
        </IconButton>
        <span className="tnum w-11 text-center text-caption text-ink-2">{Math.round(scale * 100)}%</span>
        <IconButton label="Zoom in" size="sm" aria-disabled={scale >= MOST} onClick={() => setZoom(zoomed(scale, 1))}>
          <ZoomIn className="size-4" />
        </IconButton>
        <Button
          variant="ghost"
          size="sm"
          className="ms-1"
          icon={<MoveHorizontal className="size-3.5" aria-hidden="true" />}
          aria-pressed={zoom === "fit"}
          onClick={() => setZoom("fit")}
        >
          Fit width
        </Button>
      </div>
      <Pane label={name} ref={pane} onScroll={look} className="[scrollbar-gutter:stable]">
        <div className="flex w-max min-w-full flex-col items-center" style={{ gap: GAP, padding: GAP }}>
          {pages.map((page, i) => (
            <div
              key={i}
              role="group"
              aria-label={`Page ${i + 1}`}
              className="relative shrink-0 bg-surface shadow-card"
              style={{ width: page.width * scale, height: page.height * scale }}
            >
              {/* The pages on the screen and one on either side. The others are empty paper, and so are
                  all of them until the window has been measured. */}
              {room.width > 0 && i >= view.first - 1 && i <= view.last + 1 && <Drawing page={page} scale={scale} />}
            </div>
          ))}
        </div>
      </Pane>
    </>
  );
}

/** A PDF: its pages one below the other. */
export function PdfViewer({ name, bytes, onDownload }: { name: string; bytes: Blob; onDownload: () => void }) {
  const [pages, setPages] = useState<PdfPage[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    // The PDF stays open for as long as it is shown.
    const shown = new AbortController();
    import("./pdfjs")
      .then(({ openPdf }) => openPdf(bytes, shown.signal))
      .then(
        (opened) => {
          if (!shown.signal.aborted) setPages(opened);
        },
        (error: unknown) => {
          if (shown.signal.aborted) return;
          console.error(error);
          setFailed(true);
        },
      );
    return () => shown.abort();
  }, [bytes, attempt]);

  if (failed) {
    return (
      <Problem
        message="This PDF can't be shown here. Try again, or download it and open it in another app."
        onRetry={() => {
          setFailed(false);
          setAttempt((n) => n + 1);
        }}
        onDownload={onDownload}
      />
    );
  }
  return pages ? <Pages name={name} pages={pages} /> : <Waiting />;
}
