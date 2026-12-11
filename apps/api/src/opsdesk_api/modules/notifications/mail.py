"""Sending an email. Plain SMTP: Amazon SES, Resend and a test inbox all speak it, so which one carries
Opsdesk's email is a matter of settings (``OPSDESK_SMTP_HOST`` and the ones beside it).

Only the worker's ``Postman`` sends. Nothing here knows what an email is about.
"""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from typing import Protocol

from opsdesk_api.core.config import Settings


class MailError(Exception):
    """The email did not go out. ``str()`` is a sentence for the delivery's row: what happened, with no
    address and no password in it. ``final``: trying again would give the same answer."""

    def __init__(self, message: str, *, final: bool = False) -> None:
        super().__init__(message)
        self.final = final


@dataclass(frozen=True)
class Email:
    to_name: str
    to_address: str
    subject: str
    text: str
    html: str
    # Where the person changes what Opsdesk emails them. Mail programs show it as "unsubscribe".
    preferences_url: str | None = None


class Mailer(Protocol):
    async def send(self, email: Email) -> None:
        """Hand the email to the mail server. Raises ``MailError``."""


def one_line(text: str) -> str:
    """A header's value: one line. A task's title comes from outside and must not start a header of its own."""
    return " ".join(text.split())


def compose(email: Email, sender: str) -> EmailMessage:
    """The message as it goes over the wire: plain text, and the same as HTML for programs that show it."""
    _, from_address = parseaddr(sender)
    message = EmailMessage()
    message["From"] = sender
    try:
        message["To"] = Address(display_name=one_line(email.to_name), addr_spec=email.to_address)
    except (ValueError, IndexError) as error:  # what the person signed in with is not an address mail can go to
        raise MailError("The person's email address cannot be written to.", final=True) from error
    message["Subject"] = one_line(email.subject)[:200]
    message["Message-ID"] = make_msgid(domain=from_address.rpartition("@")[2] or None)
    # Written by a program: an out-of-office reply to it helps nobody.
    message["Auto-Submitted"] = "auto-generated"
    if email.preferences_url:
        message["List-Unsubscribe"] = f"<{email.preferences_url}>"
    # Quoted-printable: every line is short and plain enough for any mail server, whatever the text holds.
    message.set_content(email.text, cte="quoted-printable")
    message.add_alternative(email.html, subtype="html", cte="quoted-printable")
    return message


class SmtpMailer:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        sender: str,
        username: str | None = None,
        password: str | None = None,
        security: str = "starttls",
        timeout: float = 20.0,
    ) -> None:
        self.host, self.port, self.sender = host, port, sender
        self.username, self.password = username, password
        self.security, self.timeout = security, timeout

    async def send(self, email: Email) -> None:
        # smtplib blocks. One email takes a second or two and the postman sends one at a time.
        await asyncio.to_thread(self._send, compose(email, self.sender))

    def _send(self, message: EmailMessage) -> None:
        try:
            with self._connect() as server:
                if self.username and self.password:
                    server.login(self.username, self.password)
                server.send_message(message)
        except smtplib.SMTPRecipientsRefused as error:
            # 5xx: the server will never take mail for this address. 4xx: not now.
            codes = [code for code, _ in error.recipients.values()]
            raise MailError(
                "The mail server refused the person's address.", final=all(code >= 500 for code in codes)
            ) from error
        except smtplib.SMTPAuthenticationError as error:
            raise MailError(
                "The mail server refused Opsdesk's sign-in. Check OPSDESK_SMTP_USERNAME and OPSDESK_SMTP_PASSWORD."
            ) from error
        except smtplib.SMTPResponseException as error:
            # 5xx: the server will not take this message. 4xx: not now.
            raise MailError(
                f"The mail server answered {error.smtp_code}.", final=500 <= error.smtp_code < 600
            ) from error
        except (smtplib.SMTPException, OSError) as error:
            raise MailError(f"The mail server could not be reached ({type(error).__name__}).") from error

    def _connect(self) -> smtplib.SMTP:
        if self.security == "tls":
            return smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ssl.create_default_context())
        server = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        if self.security == "starttls":
            try:
                server.starttls(context=ssl.create_default_context())
            except BaseException:
                server.close()
                raise
        return server


def mailer_from(settings: Settings) -> Mailer | None:
    """The server's way of sending email. None: no mail server is named, and nothing is sent."""
    if not settings.smtp_host or not settings.mail_from:
        return None
    return SmtpMailer(
        settings.smtp_host,
        settings.smtp_port,
        sender=settings.mail_from,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value() if settings.smtp_password else None,
        security=settings.smtp_security,
        timeout=settings.smtp_timeout_seconds,
    )
