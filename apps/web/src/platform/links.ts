/**
 * Links that open the desktop app: `opsdesk://board?company=<id>&task=<id>` is the address of the web app
 * after `#/`, and `opsdesk://task/<id>` is short for a task on the board. Answers with the place in the app
 * ("/board?task=…"), or null for anything else. A link only shows something; it never does anything.
 */
const PAGES = ["chat", "board", "agents", "settings"];
const NAME = /^[A-Za-z0-9_-]{1,64}$/;

export function placeOf(link: string): string | null {
  const match = /^opsdesk:\/\/([^?#]*)(?:\?([^#]*))?/i.exec(link.trim());
  if (!match) return null;
  const parts = (match[1] ?? "").split("/").filter(Boolean);
  if (parts.length === 0 || parts.length > 2 || !parts.every((part) => NAME.test(part))) return null;
  const query = new URLSearchParams(match[2] ?? "");
  const [first = "", second] = parts;
  const page = first.toLowerCase();

  if (page === "task") {
    if (!second) return null;
    const company = query.get("company");
    const to = new URLSearchParams(company ? { company, task: second } : { task: second });
    return `/board?${to}`;
  }
  if (!PAGES.includes(page)) return null;
  const path = [page, second].filter(Boolean).join("/");
  const rest = query.toString();
  return rest ? `/${path}?${rest}` : `/${path}`;
}

/** The address of a link on a page when it leads somewhere else than the app: another site, or an email. */
export function outside(anchor: HTMLAnchorElement, page: Location): string | null {
  const href = anchor.getAttribute("href");
  if (!href || href.startsWith("#")) return null;
  let url: URL;
  try {
    url = new URL(href, page.href);
  } catch {
    return null;
  }
  if (url.protocol === "mailto:") return url.href;
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  return url.origin === page.origin ? null : url.href;
}
