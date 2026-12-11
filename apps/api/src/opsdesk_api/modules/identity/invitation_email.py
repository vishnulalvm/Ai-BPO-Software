"""Tells an invited person that they were invited.

The identity provider sends the email, not Opsdesk's own mail (``modules/notifications``): Clerk's invitation
carries a sign-up link that only Clerk can make. Without a Clerk secret key nothing is sent, and the inviter
passes the app's address on by hand.
"""

from typing import Protocol

import httpx
import structlog

from opsdesk_api.core.config import Settings

log = structlog.get_logger("opsdesk.identity")
CLERK_INVITATIONS_URL = "https://api.clerk.com/v1/invitations"


class InvitationMailer(Protocol):
    async def send(self, email: str) -> bool:
        """True when an email went out."""


class NoInvitationMailer:
    async def send(self, email: str) -> bool:
        return False


class ClerkInvitationMailer:
    def __init__(self, secret_key: str, redirect_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._secret_key = secret_key
        self._redirect_url = redirect_url
        self._transport = transport

    async def send(self, email: str) -> bool:
        """Never raises: the invitation exists either way, and a failed email must not undo it.

        Clerk answers with an error when the address already has an account or an open Clerk invitation.
        That person can simply sign in, so it is reported as "not sent", not as a failure.
        """
        try:
            async with httpx.AsyncClient(timeout=5.0, transport=self._transport) as client:
                response = await client.post(
                    CLERK_INVITATIONS_URL,
                    headers={"Authorization": f"Bearer {self._secret_key}"},
                    json={"email_address": email, "redirect_url": self._redirect_url},
                )
        except httpx.HTTPError:
            log.warning("invitation_email_failed", exc_info=True)
            return False
        if response.is_success:
            return True
        log.info("invitation_email_not_sent", status=response.status_code)
        return False


def invitation_mailer(settings: Settings) -> InvitationMailer:
    if settings.clerk_secret_key is None:
        return NoInvitationMailer()
    return ClerkInvitationMailer(settings.clerk_secret_key.get_secret_value(), settings.app_url)
