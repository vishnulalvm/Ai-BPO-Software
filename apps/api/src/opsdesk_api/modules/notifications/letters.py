"""The emails Opsdesk writes: what they say, as plain text and as HTML. Pure: no database, no clock.

An email says what happened and has one button, which opens the thing in Opsdesk. Nothing is decided from an
email: the person signs in and decides there. Every email ends with where to choose what Opsdesk sends.

Everything that comes from the company's data (a task's title, an agent's sentence) is escaped in the HTML
and is one line in the subject: such text may have come from outside, in an email an agent read.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from html import escape
from uuid import UUID

from .enums import NotificationKind

# The colours of the web app, written out: an email cannot load its stylesheet.
# The web app's colours (``apps/web/src/index.css``): ink, ink-2, line, paper and accent.
INK, INK_2, LINE, PAPER, ACCENT = "#1b1e24", "#5d6370", "#e6e8ec", "#f5f6f8", "#2f6bed"
FONT = "font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
# How many things one email lists. More than that are counted, and Opsdesk has them all.
LISTED = 10


def board_url(web: str, company_id: UUID, task_id: UUID) -> str:
    """Where a task is opened. The company is named: a person may belong to several."""
    return f"{web}/#/board?company={company_id}&task={task_id}"


def home_url(web: str, company_id: UUID) -> str:
    return f"{web}/#/board?company={company_id}"


def settings_url(web: str, company_id: UUID, section: str) -> str:
    return f"{web}/#/settings?company={company_id}&section={section}"


@dataclass(frozen=True)
class Item:
    """One thing an email tells."""

    title: str
    body: str | None
    url: str
    # What the button says.
    action: str


def item_for(
    kind: NotificationKind,
    title: str,
    body: str | None,
    *,
    web: str,
    company_id: UUID,
    task_id: UUID | None,
) -> Item:
    """A notification as an email shows it: with the place in Opsdesk it leads to."""
    if task_id is not None:
        asks = kind in (
            NotificationKind.APPROVAL_REQUESTED,
            NotificationKind.APPROVAL_REMINDER,
            NotificationKind.APPROVAL_ESCALATED,
            NotificationKind.APPROVAL_SECOND,
        )
        return Item(title, body, board_url(web, company_id, task_id), "Open the request" if asks else "Open the task")
    if kind is NotificationKind.INTEGRATION_ATTENTION:
        return Item(title, body, settings_url(web, company_id, "integrations"), "Open Integrations")
    if kind is NotificationKind.USAGE:
        return Item(title, body, settings_url(web, company_id, "billing"), "Open Usage and billing")
    return Item(title, body, home_url(web, company_id), "Open Opsdesk")


@dataclass(frozen=True)
class Letter:
    subject: str
    text: str
    html: str


def first_name(name: str) -> str:
    return name.split()[0] if name.split() and "@" not in name else ""


def _hello(name: str) -> str:
    first = first_name(name)
    return f"Hello {first}," if first else "Hello,"


def _button(url: str, words: str) -> str:
    return (
        f'<a href="{escape(url, quote=True)}" style="display:inline-block;background:{ACCENT};color:#ffffff;'
        f'text-decoration:none;font-weight:600;font-size:14px;padding:10px 16px;border-radius:8px">'
        f"{escape(words)}</a>"
    )


def _page(title: str, parts: Sequence[str], footer: str, preferences_url: str) -> str:
    """The HTML around an email's parts: one narrow column that reads the same in every mail program."""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title></head>"
        f'<body style="margin:0;padding:24px 12px;background:{PAPER};{FONT};color:{INK}">'
        f'<div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid {LINE};border-radius:12px;'
        'padding:24px">' + "".join(parts) + "</div>"
        f'<p style="max-width:560px;margin:16px auto 0;font-size:12px;line-height:18px;color:{INK_2}">'
        f"{escape(footer)} "
        f'<a href="{escape(preferences_url, quote=True)}" style="color:{INK_2}">Choose what Opsdesk emails you</a>.'
        "</p></body></html>"
    )


def _footer(company: str) -> str:
    return f"You get this email because you are a member of {company} in Opsdesk."


def about(items: Sequence[Item], *, to: str, company: str, preferences_url: str) -> Letter:
    """The email about one thing, or about several that came close together."""
    assert items
    hello, footer = _hello(to), _footer(company)
    if len(items) == 1:
        item = items[0]
        subject = item.title
        text = "\n\n".join(
            part
            for part in (
                hello,
                item.title,
                item.body,
                f"{item.action}: {item.url}",
                f"{footer}\nChoose what Opsdesk emails you: {preferences_url}",
            )
            if part
        )
        parts = [
            f'<p style="margin:0 0 16px;font-size:14px;color:{INK_2}">{escape(hello)}</p>',
            f'<h1 style="margin:0 0 8px;font-size:18px;line-height:26px;font-weight:600">{escape(item.title)}</h1>',
            f'<p style="margin:0 0 20px;font-size:14px;line-height:22px;color:{INK_2}">{escape(item.body)}</p>'
            if item.body
            else '<div style="height:12px"></div>',
            _button(item.url, item.action),
        ]
        return Letter(subject, text, _page(subject, parts, footer, preferences_url))

    shown, more = items[:LISTED], len(items) - LISTED
    subject = f"{len(items)} things in Opsdesk need a look at {company}"
    lines = [hello, f"{len(items)} things happened at {company}:"]
    parts = [
        f'<p style="margin:0 0 16px;font-size:14px;color:{INK_2}">{escape(hello)}</p>',
        f'<h1 style="margin:0 0 16px;font-size:18px;line-height:26px;font-weight:600">'
        f"{len(items)} things happened at {escape(company)}</h1>",
    ]
    for item in shown:
        lines.append("\n".join(part for part in (f"- {item.title}", item.body, f"  {item.action}: {item.url}") if part))
        parts.append(
            f'<div style="border-top:1px solid {LINE};padding:14px 0">'
            f'<p style="margin:0 0 4px;font-size:14px;line-height:22px;font-weight:600">{escape(item.title)}</p>'
            + (
                f'<p style="margin:0 0 6px;font-size:13px;line-height:20px;color:{INK_2}">{escape(item.body)}</p>'
                if item.body
                else ""
            )
            + f'<a href="{escape(item.url, quote=True)}" style="font-size:13px;font-weight:600;color:{ACCENT};'
            f'text-decoration:none">{escape(item.action)}</a></div>'
        )
    if more > 0:
        rest = f"And {more} more. Opsdesk has them all under the bell."
        lines.append(rest)
        parts.append(
            f'<p style="border-top:1px solid {LINE};margin:0;padding-top:14px;font-size:13px;color:{INK_2}">'
            f"{escape(rest)}</p>"
        )
    lines.append(f"{footer}\nChoose what Opsdesk emails you: {preferences_url}")
    return Letter(subject, "\n\n".join(lines), _page(subject, parts, footer, preferences_url))


@dataclass(frozen=True)
class Listed:
    """A task as a summary names it."""

    ref: str
    title: str
    url: str


@dataclass(frozen=True)
class Day:
    """What a day's summary says. Lists are the first few; the counts are of all."""

    day: date
    finished: int = 0
    failed: int = 0
    waiting: int = 0
    failed_tasks: list[Listed] = field(default_factory=list)
    waiting_tasks: list[Listed] = field(default_factory=list)
    # Connections that need attention now, by name.
    connections: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        """Nothing happened and nothing waits: no email is worth sending."""
        return not (self.finished or self.failed or self.waiting or self.connections)


def many(number: int, one: str, several: str) -> str:
    return f"{number} {one if number == 1 else several}"


def summary(day: Day, *, to: str, company: str, board: str, preferences_url: str) -> Letter:
    """The day's summary: what the agents finished, what failed and still is, and what waits for a person."""
    hello, footer = _hello(to), _footer(company)
    date_words = f"{day.day.day} {day.day:%B}"
    subject = f"{company} in Opsdesk, {date_words}"
    counts = [
        many(day.finished, "task was finished", "tasks were finished"),
        many(day.failed, "task stopped and waits for a person", "tasks stopped and wait for a person"),
        many(day.waiting, "request waits for a decision", "requests wait for a decision"),
    ]
    lines = [hello, f"Today at {company}:", "\n".join(f"- {count}" for count in counts)]
    parts = [
        f'<p style="margin:0 0 16px;font-size:14px;color:{INK_2}">{escape(hello)}</p>',
        f'<h1 style="margin:0 0 12px;font-size:18px;line-height:26px;font-weight:600">'
        f"{escape(company)}, {escape(date_words)}</h1>",
        '<ul style="margin:0 0 8px;padding:0 0 0 18px;font-size:14px;line-height:24px">'
        + "".join(f"<li>{escape(count)}</li>" for count in counts)
        + "</ul>",
    ]
    for heading, tasks in (("Waiting for a decision", day.waiting_tasks), ("Stopped", day.failed_tasks)):
        if not tasks:
            continue
        lines.append(f"{heading}:\n" + "\n".join(f"- {task.ref} {task.title}: {task.url}" for task in tasks))
        parts.append(
            f'<p style="margin:16px 0 4px;font-size:13px;font-weight:600;color:{INK_2}">{escape(heading)}</p>'
            + "".join(
                f'<p style="margin:0;font-size:14px;line-height:24px">'
                f'<a href="{escape(task.url, quote=True)}" style="color:{ACCENT};text-decoration:none">'
                f"{escape(task.ref)}</a> {escape(task.title)}</p>"
                for task in tasks
            )
        )
    if day.connections:
        names = ", ".join(day.connections)
        words = f"{many(len(day.connections), 'connection needs', 'connections need')} attention: {names}."
        lines.append(words)
        parts.append(f'<p style="margin:16px 0 0;font-size:14px;line-height:22px">{escape(words)}</p>')
    lines.append(f"Open the board: {board}")
    parts.append(f'<div style="margin-top:20px">{_button(board, "Open the board")}</div>')
    lines.append(f"{footer}\nChoose what Opsdesk emails you: {preferences_url}")
    return Letter(subject, "\n\n".join(lines), _page(subject, parts, footer, preferences_url))
