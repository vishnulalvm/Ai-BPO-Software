import type { RepeatRule } from "../types";

export const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

const timeFmt = new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit", hour12: true });
const dayFmt = new Intl.DateTimeFormat("en-IN", { weekday: "short", day: "numeric", month: "short" });

function ordinal(n: number) {
  const s = ["th", "st", "nd", "rd"];
  const v = n % 100;
  return `${n}${s[(v - 20) % 10] ?? s[v] ?? s[0]}`;
}

function atTime(date: Date, time: string) {
  const [h = 9, m = 0] = time.split(":").map(Number);
  const d = new Date(date);
  d.setHours(h, m, 0, 0);
  return d;
}

/** The first run strictly after `from` that matches the rule. */
export function nextRun(rule: RepeatRule, from: Date = new Date()): Date {
  // Walk forward a day at a time: simple, and at most ~31 steps for a monthly rule.
  for (let i = 0; i <= 62; i++) {
    const day = new Date(from);
    day.setDate(from.getDate() + i);
    const candidate = atTime(day, rule.time);
    if (candidate <= from) continue;
    const dow = candidate.getDay();
    if (rule.every === "day") return candidate;
    if (rule.every === "weekday" && dow >= 1 && dow <= 5) return candidate;
    if (rule.every === "week" && dow === (rule.weekday ?? 1)) return candidate;
    if (rule.every === "month" && candidate.getDate() === (rule.monthDay ?? 1)) return candidate;
  }
  return atTime(new Date(from.getTime() + 86_400_000), rule.time);
}

export function formatTime(time: string) {
  return timeFmt.format(atTime(new Date(), time)).replace("am", "AM").replace("pm", "PM");
}

/** "Every weekday at 9:00 AM" */
export function describeRule(rule: RepeatRule) {
  const at = `at ${formatTime(rule.time)}`;
  switch (rule.every) {
    case "day":
      return `Every day ${at}`;
    case "weekday":
      return `Every weekday ${at}`;
    case "week":
      return `Every ${WEEKDAYS[rule.weekday ?? 1]} ${at}`;
    case "month":
      return `Monthly on the ${ordinal(rule.monthDay ?? 1)} ${at}`;
  }
}

/** "Today, 9:00 AM", "Tomorrow, 9:00 AM" or "Mon, 8 Dec, 9:00 AM" */
export function describeWhen(iso: string, now = new Date()) {
  const d = new Date(iso);
  const time = timeFmt.format(d).replace("am", "AM").replace("pm", "PM");
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  if (d.toDateString() === now.toDateString()) return `Today, ${time}`;
  if (d.toDateString() === tomorrow.toDateString()) return `Tomorrow, ${time}`;
  return `${dayFmt.format(d)}, ${time}`;
}

/** Same as describeWhen, describeWhenInline, for use mid-sentence: "tomorrow, 9:00 AM" */
export function describeWhenInline(iso: string, now = new Date()) {
  return describeWhen(iso, now).replace(/^(Today|Tomorrow)/, (w) => w.toLowerCase());
}
