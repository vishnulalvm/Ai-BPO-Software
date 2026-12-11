import { ChevronDown, Info, Search, X } from "lucide-react";
import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { cn } from "../../lib/format";

const CONTROL =
  "w-full rounded-md border border-line-2 bg-surface px-3 text-body text-ink placeholder:text-ink-2/80 transition-colors hover:border-ink-3 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20 disabled:bg-paper disabled:text-ink-2";

interface FieldProps {
  label: string;
  hint?: string;
  optional?: boolean;
  tip?: string;
  children: (id: string) => ReactNode;
  className?: string;
}

/** Label above, control, helper text below. */
export function Field({ label, hint, optional, tip, children, className }: FieldProps) {
  const id = useId();
  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      <div className="flex items-center gap-1.5">
        <label htmlFor={id} className="text-label text-ink">
          {label}
          {optional && <span className="font-normal text-ink-2"> (optional)</span>}
        </label>
        {tip && <Tip text={tip} />}
      </div>
      {children(id)}
      {hint && <p className="text-caption text-ink-2">{hint}</p>}
    </div>
  );
}

export function TextInput({ className, ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cn(CONTROL, "h-9", className)} {...rest} />;
}

export function Textarea({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cn(CONTROL, "min-h-20 resize-y py-2", className)} {...rest} />;
}

export function Select({ className, children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <div className={cn("relative", className)}>
      <select className={cn(CONTROL, "h-9 appearance-none pe-8")} {...rest}>
        {children}
      </select>
      <ChevronDown className="pointer-events-none absolute end-2.5 top-1/2 size-4 -translate-y-1/2 text-ink-2" aria-hidden="true" />
    </div>
  );
}

interface SearchInputProps {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  label: string;
  className?: string;
}

export function SearchInput({ value, onChange, placeholder, label, className }: SearchInputProps) {
  return (
    <div className={cn("icon-host relative", className)}>
      <span className="pointer-events-none absolute start-2.5 top-1/2 flex -translate-y-1/2" aria-hidden="true">
        <Search className="icon-tilt size-4 text-ink-2" />
      </span>
      <input
        type="search"
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className={cn(CONTROL, "h-9 ps-8 pe-8 [&::-webkit-search-cancel-button]:hidden")}
      />
      {value && (
        <button
          type="button"
          aria-label="Clear search"
          onClick={() => onChange("")}
          className="absolute end-1.5 top-1/2 flex size-6 -translate-y-1/2 items-center justify-center rounded text-ink-2 hover:bg-paper-2 hover:text-ink"
        >
          <X className="size-3.5" />
        </button>
      )}
    </div>
  );
}

interface SwitchProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  disabled?: boolean;
}

export function Switch({ checked, onChange, label, disabled }: SwitchProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors disabled:opacity-45",
        checked ? "bg-accent" : "bg-line-2",
      )}
    >
      <span
        className={cn("size-4 rounded-full bg-white shadow-sm transition-transform", checked ? "translate-x-4.5" : "translate-x-0.5")}
      />
    </button>
  );
}

interface SegmentedProps<T extends string> {
  value: T;
  onChange: (value: T) => void;
  options: { value: T; label: string; count?: number }[];
  label: string;
}

export function Segmented<T extends string>({ value, onChange, options, label }: SegmentedProps<T>) {
  return (
    <div role="group" aria-label={label} className="quiet-scroll flex w-fit max-w-full gap-0.5 overflow-x-auto rounded-lg bg-paper-2 p-0.5">
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className={cn(
              "flex h-8 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-label transition-colors",
              active ? "bg-surface text-ink shadow-[0_0_0_1px_var(--color-line)]" : "text-ink-2 hover:text-ink",
            )}
          >
            {opt.label}
            {opt.count !== undefined && (
              <span className={cn("tnum text-caption font-normal", active ? "text-ink-2" : "text-ink-2")}>{opt.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

/** Small "what does this mean" bubble. Opens on hover and on keyboard focus. */
export function Tip({ text, children }: { text: string; children?: ReactNode }) {
  const id = useId();
  return (
    <span className="group/tip relative inline-flex">
      <button
        type="button"
        aria-describedby={id}
        aria-label={children ? undefined : "More information"}
        className="inline-flex items-center rounded text-ink-2 hover:text-ink"
      >
        {children ?? <Info className="size-3.5" />}
      </button>
      <span
        id={id}
        role="tooltip"
        className="pointer-events-none absolute start-1/2 top-full z-(--z-tooltip) mt-1.5 hidden w-56 -translate-x-1/2 rounded-md bg-ink px-2.5 py-2 text-start text-caption font-normal text-paper shadow-pop group-focus-within/tip:block group-hover/tip:block"
      >
        {text}
      </span>
    </span>
  );
}

export function Progress({ value, tone = "accent", label }: { value: number; tone?: "accent" | "warn" | "bad" | "ok"; label: string }) {
  const color = { accent: "bg-accent", warn: "bg-warn", bad: "bg-bad", ok: "bg-ok" }[tone];
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuenow={value}
      aria-valuemin={0}
      aria-valuemax={100}
      className="h-1 w-full overflow-hidden rounded-full bg-paper-2"
    >
      <div className={cn("h-full rounded-full transition-[width] duration-300", color)} style={{ width: `${value}%` }} />
    </div>
  );
}
