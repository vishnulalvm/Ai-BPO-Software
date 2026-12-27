from enum import StrEnum


class ServerAccess(StrEnum):
    """How Opsdesk shows a server who is asking."""

    NONE = "none"  # the server asks for nothing
    KEY = "key"  # a key or token that a person pasted
    SIGN_IN = "sign-in"  # a person signed in at the server's own page (OAuth)


class ServerStatus(StrEnum):
    CONNECTED = "connected"
    SIGN_IN = "sign-in"  # added, and waits for a person to sign in
    ATTENTION = "attention"  # it worked, and does not any more


class ToolUse(StrEnum):
    """What a person at the company said about one tool of a server."""

    LOOK = "look"  # it only looks something up: agents call it freely, also in a chat
    CHANGE = "change"  # it changes something: in tasks only, and past the approval rules
    OFF = "off"  # agents are not given it
