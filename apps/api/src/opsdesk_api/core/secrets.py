"""Encryption for the secrets companies give us to keep: their API keys for AI providers, and the tokens
of the accounts they connect (Gmail, Google Sheets, ...).

A stored value is a Fernet token (AES-128-CBC with an HMAC, and the time it was made). The key comes from
``OPSDESK_SECRETS_KEY``. To replace it, put the new key first and keep the old one after a comma: new values
are written with the first key and old ones can still be read.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from .config import Settings

# Local development and tests only: anyone with the source can read what it encrypts. ``Settings`` refuses
# to start in staging or production without a real key.
_DEVELOPMENT_KEY = base64.urlsafe_b64encode(hashlib.sha256(b"opsdesk local development").digest())


class UnreadableSecretError(Exception):
    """A stored secret cannot be decrypted: it was written with a key this server no longer has."""


class Vault:
    def __init__(self, keys: list[bytes]) -> None:
        self._fernet = MultiFernet([Fernet(key) for key in keys])

    @classmethod
    def from_settings(cls, settings: Settings) -> "Vault":
        if settings.secrets_key is None:
            return cls([_DEVELOPMENT_KEY])
        keys = [key.strip().encode() for key in settings.secrets_key.get_secret_value().split(",") if key.strip()]
        try:
            return cls(keys)
        except ValueError:
            # Do not repeat the value: it is a secret, even when it is malformed.
            raise ValueError(
                "OPSDESK_SECRETS_KEY is not a Fernet key. Make one with: "
                'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
            ) from None

    def seal(self, secret: str) -> str:
        return self._fernet.encrypt(secret.encode()).decode()

    def open(self, sealed: str, *, seconds: int | None = None) -> str:
        """The secret again. ``seconds``: refuse a value that was sealed longer ago than this."""
        try:
            return self._fernet.decrypt(sealed.encode(), ttl=seconds).decode()
        except InvalidToken:
            raise UnreadableSecretError from None
