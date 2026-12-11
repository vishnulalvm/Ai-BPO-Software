"""Mail for tests: a mailer that keeps what it is given, and a mail server on this computer that speaks
enough SMTP for ``smtplib`` to hand it a message. No test sends real email.

Run as a program it is the mail server of the end-to-end tests (``python tests/mailbox.py 8018 8020``): the
worker under test hands it the emails, and the tests read them at ``GET /e2e/mail`` on the second port.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from email import message_from_bytes, policy
from email.message import EmailMessage

from opsdesk_api.modules.notifications.mail import Email, MailError


class Sent:
    """Stands in for the mail server behind the postman. ``refuse`` it something to make the next sends fail."""

    def __init__(self) -> None:
        self.emails: list[Email] = []
        self.problems: list[Exception] = []

    def refuse(self, *problems: Exception) -> None:
        self.problems.extend(problems)

    async def send(self, email: Email) -> None:
        if self.problems:
            raise self.problems.pop(0)
        self.emails.append(email)

    @property
    def subjects(self) -> list[str]:
        return [email.subject for email in self.emails]


BUSY = MailError("The mail server answered 451.")
NEVER = MailError("The mail server refused the person's address.", final=True)


class MailServer:
    """An SMTP server that takes every message, unless told to answer something else to a command."""

    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []
        self.port = 0
        # What to answer to a command in place of "250 OK", by the command's first word.
        self.answers: dict[str, str] = {}

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def say(line: str) -> None:
            writer.write(f"{line}\r\n".encode())

        say("220 test mail server")
        try:
            while line := await reader.readline():
                command = line.decode().strip()
                word = command.split(" ", 1)[0].upper()
                if word in self.answers:
                    say(self.answers[word])
                elif word in ("EHLO", "HELO"):
                    say("250 test")
                elif word == "DATA":
                    say("354 go on")
                    body = b""
                    while (part := await reader.readline()) != b".\r\n":
                        body += part[1:] if part.startswith(b"..") else part
                    self.messages.append(message_from_bytes(body, policy=policy.default))
                    say("250 taken")
                elif word == "QUIT":
                    say("221 bye")
                    break
                else:
                    say("250 OK")
                await writer.drain()
        finally:
            writer.close()


@asynccontextmanager
async def mail_server() -> AsyncIterator[MailServer]:
    box = MailServer()
    server = await asyncio.start_server(box._serve, "127.0.0.1", 0)
    box.port = server.sockets[0].getsockname()[1]
    async with server:
        yield box


def _listed(message: EmailMessage) -> dict[str, str]:
    body = message.get_body(("plain",))
    return {"to": str(message["To"]), "subject": str(message["Subject"]), "text": body.get_content() if body else ""}


async def _inbox(box: MailServer, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """The messages as JSON, for a test to read. ``DELETE`` empties the box."""
    try:
        asked = (await reader.readline()).decode().split()
        if len(asked) < 2:
            return  # someone only looked whether the port is open
        method, path = asked[:2]
        while (await reader.readline()).strip():
            pass
        found = path == "/e2e/mail"
        if found and method == "DELETE":
            box.messages.clear()
        body = json.dumps([_listed(message) for message in box.messages] if found else []).encode()
        head = f"HTTP/1.1 {'200 OK' if found else '404 Not Found'}\r\nContent-Type: application/json\r\n"
        writer.write(f"{head}Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
        await writer.drain()
    finally:
        writer.close()


async def main(smtp_port: int, inbox_port: int) -> None:
    box = MailServer()
    mail = await asyncio.start_server(box._serve, "127.0.0.1", smtp_port)
    inbox = await asyncio.start_server(lambda reader, writer: _inbox(box, reader, writer), "127.0.0.1", inbox_port)
    async with mail, inbox:
        await asyncio.Event().wait()


if __name__ == "__main__":
    import sys

    asyncio.run(main(int(sys.argv[1]), int(sys.argv[2])))
