import { useEffect, useRef, useState, type DragEvent } from "react";

/** Whether what is being dragged is files from the computer, and not text or a card from the page. */
const carriesFiles = (e: { dataTransfer: DataTransfer | null }) => Boolean(e.dataTransfer?.types.includes("Files"));

/**
 * Files dragged from the computer onto a part of the page. Spread `handlers` on the element that takes them;
 * `over` is true while files are held above it.
 *
 * While the element is on the page, a file let go beside it does nothing: the browser would otherwise leave
 * Opsdesk and show the file.
 */
export function useFileDrop(onFiles: (files: File[]) => void, enabled = true) {
  const [over, setOver] = useState(false);
  // Entering a child fires another "enter" before the parent's "leave": counted, so the mark does not flicker.
  const depth = useRef(0);

  useEffect(() => {
    const keep = (e: globalThis.DragEvent) => {
      if (carriesFiles(e)) e.preventDefault();
    };
    window.addEventListener("dragover", keep);
    window.addEventListener("drop", keep);
    return () => {
      window.removeEventListener("dragover", keep);
      window.removeEventListener("drop", keep);
    };
  }, []);

  const end = () => {
    depth.current = 0;
    setOver(false);
  };

  return {
    over: over && enabled,
    handlers: {
      onDragEnter: (e: DragEvent) => {
        if (!enabled || !carriesFiles(e)) return;
        depth.current += 1;
        setOver(true);
      },
      onDragOver: (e: DragEvent) => {
        if (!carriesFiles(e)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = enabled ? "copy" : "none";
      },
      onDragLeave: (e: DragEvent) => {
        if (!enabled || !carriesFiles(e)) return;
        depth.current = Math.max(0, depth.current - 1);
        if (depth.current === 0) setOver(false);
      },
      onDrop: (e: DragEvent) => {
        if (!carriesFiles(e)) return;
        e.preventDefault();
        end();
        if (enabled) onFiles([...e.dataTransfer.files]);
      },
    },
  };
}
