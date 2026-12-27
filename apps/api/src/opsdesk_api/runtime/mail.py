"""An agent's tools for the company's Gmail mailbox.

Four tools: find messages, read one, put an attachment with the task's files, and save a draft. None of
them sends. A message leaves the mailbox only through a message step of the workflow, after the checks
that step makes (``AgentRuntime.write``): whatever a model is told by the mail it reads, it has no tool to
send with.

What a mail says is content, like a file: the toolbox hands every result to the model inside the tags for
material, never as instructions.
"""

from collections.abc import Awaitable, Callable, Sequence
from functools import wraps
from typing import Any

import structlog
from pydantic import Field

from opsdesk_api.modules.files.keeper import Keeper, NotKeptError
from opsdesk_api.modules.files.kinds import size_words
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.gmail import BadAddressError, Gmail, Mail, addresses
from opsdesk_api.modules.integrations.service import ConnectionBusyError, NotConnectedError

from .tools import Args, Reach, Tool

log = structlog.get_logger("opsdesk.ai")

FOUND_AT_MOST = 10
# Characters of one message's text given to the model. A longer one is cut, and says so.
BODY_CHARS = 20_000
SUBJECT_CHARS = 250
DRAFT_CHARS = 20_000


def careful[A, R](name: str, run: Callable[[Reach, A], Awaitable[R]]) -> Callable[[Reach, A], Awaitable[R | str]]:
    """What goes wrong with a connection becomes words the model can pass on, not a failed step: which
    connection it is, and what a person can do about it."""

    @wraps(run)
    async def wrapped(reach: Reach, args: A) -> R | str:
        try:
            return await run(reach, args)
        except NotConnectedError as error:
            return f"Not done: {error.reason} Say so in your answer: nothing else will make this work."
        except ConnectionBusyError:
            return f"Not done: {name} did not answer just now. Say so in your answer. The task can be tried again."
        except ApiError as error:
            log.info("connector_refused", tool=run.__name__, status=error.status, reason=error.reason)
            return f"Not done: {name} refused this ({error.status}): {error.reason}"

    return wrapped


def when(mail: Mail) -> str:
    return f"{mail.at:%Y-%m-%d %H:%M} UTC" if mail.at else "time unknown"


def short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


class SearchMail(Args):
    words: str = Field(
        description="What to look for, in the words of Gmail's own search box: plain words, or operators such "
        "as from:mehta.example, subject:invoice, has:attachment, newer_than:7d, is:unread."
    )


class ReadMail(Args):
    id: str = Field(description="The message's id, as search_mail lists it.")


class SaveAttachment(Args):
    id: str = Field(description="The id of the message the file is attached to.")
    name: str = Field(description="The attachment's file name, exactly as read_mail lists it.")


class DraftMail(Args):
    to: str = Field(description="The recipient's email address. Several are separated by commas.")
    subject: str = Field(description="The subject line. For a reply, the subject of the message it answers.")
    body: str = Field(description="The message, as plain text, ready to send: no placeholders such as [Name].")
    reply_to_id: str = Field(
        description="For a reply: the id of the message it answers, so it lands in the same conversation. "
        "Empty for a new message."
    )


def mail_tools(gmail: Gmail, keeper: Keeper, *, account: str | None, agent: str, in_task: bool) -> Sequence[Tool]:
    """The Gmail tools of one agent. ``in_task``: whether there is a task whose files an attachment can join."""
    box = f"the company's Gmail mailbox ({account})" if account else "the company's Gmail mailbox"

    async def search_mail(reach: Reach, args: SearchMail) -> str:
        if not args.words:
            return "Give words to look for."
        found = await gmail.search(reach.company_id, args.words, limit=FOUND_AT_MOST)
        if not found:
            return f"No message in the mailbox matches {args.words!r}."
        lines = [
            f"id {mail.id} | {when(mail)} | From: {short(mail.sender, 120)} | Subject: {short(mail.subject, 160)}"
            f" | Begins: {short(mail.snippet, 160)}"
            for mail in found
        ]
        if len(found) == FOUND_AT_MOST:
            lines.append(f"These are the newest {FOUND_AT_MOST}. Use more exact words if the one you need is not here.")
        return "\n".join(lines)

    async def read_mail(reach: Reach, args: ReadMail) -> str:
        mail = await gmail.read(reach.company_id, args.id)
        lines = [f"Message id: {mail.id}", f"From: {mail.sender}", f"To: {mail.to}"]
        if mail.cc:
            lines.append(f"Cc: {mail.cc}")
        lines += [f"Date: {when(mail)}", f"Subject: {mail.subject}", ""]
        text = mail.text.strip()
        if not text:
            lines.append("[The message has no text.]")
        elif len(text) > BODY_CHARS:
            lines += [text[:BODY_CHARS], f"[The message goes on. These are its first {BODY_CHARS} characters.]"]
        else:
            lines.append(text)
        if mail.attachments:
            lines.append("")
            lines.append("Attached to the message:")
            for attached in mail.attachments:
                refusal = keeper.refusal(attached.name, attached.size)
                lines.append(f"- “{attached.name}” ({size_words(attached.size)})" + (f". {refusal}" if refusal else ""))
            lines.append(
                "An attachment is not open yet. Put it with the task's files with save_mail_attachment, then "
                "open it with read_file."
                if in_task
                else "Attachments are opened in a task, not in a chat: create a task for work on one."
            )
        return "\n".join(lines)

    async def save_mail_attachment(reach: Reach, args: SaveAttachment) -> str:
        assert reach.task_id is not None  # offered in tasks only
        mail = await gmail.read(reach.company_id, args.id)
        wanted = args.name.strip("“”\"' ").casefold()
        attached = next((one for one in mail.attachments if one.name.casefold() == wanted), None)
        if attached is None:
            names = "; ".join(f"“{one.name}”" for one in mail.attachments) or "none"
            return f"The message has no attachment called “{args.name}”. Its attachments: {names}."
        refusal = keeper.refusal(attached.name, attached.size)
        if refusal is not None:
            return f"Not saved. {refusal}"
        data = await gmail.attachment(reach.company_id, mail.id, attached)
        try:
            file = await keeper.keep(
                reach.company_id, reach.task_id, attached.name, data, who=agent, source="an email in Gmail"
            )
        except NotKeptError as error:
            return f"Not saved. {error}"
        return f"“{file.name}” is now with the task's files. Open it with read_file before you say what it holds."

    async def draft_mail(reach: Reach, args: DraftMail) -> str:
        try:
            to = addresses(args.to)
        except BadAddressError as error:
            return f"Not saved. {error} Give the recipient's email address."
        if not to:
            return "Not saved. Give the recipient's email address."
        if not args.body:
            return "Not saved. The message is empty."
        if len(args.body) > DRAFT_CHARS:
            return f"Not saved. The message is longer than {DRAFT_CHARS} characters."
        answers = await gmail.read(reach.company_id, args.reply_to_id, full=False) if args.reply_to_id else None
        await gmail.draft(
            reach.company_id, to=to, subject=short(args.subject, SUBJECT_CHARS), body=args.body, answers=answers
        )
        return (
            f"Saved as a draft in {box}, to {', '.join(to)}. It was not sent: a person sends it from Gmail. "
            "Say in your answer that the draft is in Gmail's Drafts."
        )

    def tool(
        name: str,
        description: str,
        args: type[Args],
        run: Callable[[Reach, Any], Awaitable[str]],
        doing: Callable[[Any], str],
    ) -> Tool:
        return Tool(name, description, args, careful("Gmail", run), doing=doing)

    tools = [
        tool(
            "search_mail",
            f"Search {box}. Returns up to {FOUND_AT_MOST} messages, newest first, one per line: id, time, "
            "sender, subject and first words. Read a message with read_mail before you state what it says.",
            SearchMail,
            search_mail,
            lambda args: f"Searching the mailbox for “{args.words}”",
        ),
        tool(
            "read_mail",
            f"Read one message of {box}: who sent it, when, its subject, its text, and the names of its attachments.",
            ReadMail,
            read_mail,
            lambda _: "Reading an email",
        ),
    ]
    if in_task:
        tools += [
            tool(
                "save_mail_attachment",
                "Put one attachment of a message with the task's files. It is checked like a file a person "
                "attaches. After that read_file opens it.",
                SaveAttachment,
                save_mail_attachment,
                lambda args: f"Taking “{args.name}” from an email",
            ),
            tool(
                "draft_mail",
                f"Save a draft in {box}. Nothing is sent: a person reads the draft in Gmail and sends it. "
                "Use it when the step asks for a reply or a message to be prepared.",
                DraftMail,
                draft_mail,
                lambda _: "Writing a draft in Gmail",
            ),
        ]
    return tools
