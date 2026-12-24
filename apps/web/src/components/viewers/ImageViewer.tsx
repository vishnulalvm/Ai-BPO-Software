import { useEffect, useRef, useState } from "react";
import { cn } from "../../lib/format";
import { Pane, Problem } from "./parts";

/** An image, fitted to the window. A tap shows it at its own size, and another fits it again. */
export function ImageViewer({ name, bytes, onDownload }: { name: string; bytes: Blob; onDownload: () => void }) {
  const image = useRef<HTMLImageElement>(null);
  const [own, setOwn] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    // Shown from memory. The address is this page's own, and is given back when the image goes away.
    const address = URL.createObjectURL(bytes);
    if (image.current) image.current.src = address;
    return () => URL.revokeObjectURL(address);
  }, [bytes]);

  if (failed) return <Problem message="This image can't be shown here. Download it to look at it." onDownload={onDownload} />;
  return (
    <Pane label={name} className="flex">
      <button
        type="button"
        aria-label={own ? `${name}, at its own size. Fit it to the window` : `${name}, fitted to the window. Show it at its own size`}
        title={own ? "Fit to the window" : "Show at its own size"}
        onClick={() => setOwn((now) => !now)}
        className={cn(
          "active:transform-none! focus-visible:-outline-offset-2",
          own ? "m-auto block shrink-0 cursor-zoom-out" : "flex size-full cursor-zoom-in items-center justify-center p-3 sm:p-6",
        )}
      >
        <img ref={image} alt="" onError={() => setFailed(true)} className={own ? "max-w-none" : "max-h-full max-w-full object-contain"} />
      </button>
    </Pane>
  );
}
