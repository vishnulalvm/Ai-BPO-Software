"""UUIDv7 identifiers (RFC 9562): time-ordered, so primary-key indexes stay compact and rows sort by creation.

Python gains ``uuid.uuid7`` in 3.14; replace this module with it when the minimum version moves up.
"""

import os
import time
from uuid import UUID

_VERSION = 0x7 << 76
_VARIANT = 0b10 << 62
_RANDOM_MASK = (1 << 80) - 1 - (0xF << 76) - (0b11 << 62)


def uuid7() -> UUID:
    """48-bit Unix time in milliseconds, then version and variant bits, then 74 random bits."""
    milliseconds = time.time_ns() // 1_000_000
    random_bits = int.from_bytes(os.urandom(10)) & _RANDOM_MASK
    return UUID(int=(milliseconds & 0xFFFF_FFFF_FFFF) << 80 | _VERSION | _VARIANT | random_bits)
