import { useState } from "react";
import { cn } from "../lib/format";

/**
 * Text that can be long: a few lines of it, and a button for the rest. The lines of a drafted message or of a
 * pasted request are kept.
 */
export function Folded({ text, lines, className }: { text: string; lines: number; className?: string }) {
  const [open, setOpen] = useState(false);
  const long = text.split("\n").length > lines || text.length > lines * 85;
  return (
    <div>
      <p
        className={cn("break-words whitespace-pre-wrap", className)}
        style={
          long && !open ? { display: "-webkit-box", WebkitBoxOrient: "vertical", WebkitLineClamp: lines, overflow: "hidden" } : undefined
        }
      >
        {text}
      </p>
      {long && (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((now) => !now)}
          className="mt-1.5 rounded text-caption font-medium text-accent hover:underline hover:underline-offset-4"
        >
          {open ? "Show less" : "Show all of it"}
        </button>
      )}
    </div>
  );
}
