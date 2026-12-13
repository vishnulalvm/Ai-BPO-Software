const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const num = new Intl.NumberFormat("en-IN");
const timeFmt = new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit", hour12: true });
const dayFmt = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short" });
const fullFmt = new Intl.DateTimeFormat("en-IN", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});
const plural = new Intl.PluralRules("en");

export const money = (value: number) => inr.format(value);
export const count = (value: number) => num.format(value);

/** A count at a glance: 950, 8.3k, 12k, 1.2M. Below 1,000 it is the number itself. */
export function brief(value: number) {
  const one = (n: number) => (n < 10 ? n.toFixed(1).replace(/\.0$/, "") : String(Math.round(n)));
  if (value < 1000) return count(value);
  const k = value / 1000;
  if (Number(one(k)) < 1000) return `${one(k)}k`;
  return `${one(value / 1_000_000)}M`;
}

export function pluralize(n: number, one: string, many = `${one}s`) {
  return `${count(n)}\u00A0${plural.select(n) === "one" ? one : many}`;
}

export function cn(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(" ");
}

export function clock(iso: string) {
  return timeFmt.format(new Date(iso)).replace("am", "AM").replace("pm", "PM");
}

export function fullTime(iso: string) {
  return fullFmt.format(new Date(iso)).replace("am", "AM").replace("pm", "PM");
}

export function shortDate(iso: string) {
  return dayFmt.format(new Date(iso));
}

/** "2 min ago" for recent events, a date for older ones. */
export function relative(iso: string, now = Date.now()) {
  const mins = Math.round((now - new Date(iso).getTime()) / 60000);
  if (mins < 1) return "Just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} hr ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return "Yesterday";
  if (days < 7) return `${days} days ago`;
  return shortDate(iso);
}

export function isToday(iso: string) {
  return new Date(iso).toDateString() === new Date().toDateString();
}

export function initials(name: string) {
  return name
    .split(/\s+/)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() ?? "")
    .join("");
}

let seq = 0;
export function uid(prefix: string) {
  seq += 1;
  return `${prefix}-${Date.now().toString(36)}${seq.toString(36)}`;
}
