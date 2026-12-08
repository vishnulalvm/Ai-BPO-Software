from enum import StrEnum


class KeySource(StrEnum):
    """Whose account a model call was made on."""

    COMPANY = "company"  # the key the company saved ("bring your own key")
    PLATFORM = "platform"  # Opsdesk's own account


class CallStatus(StrEnum):
    OK = "ok"
    REFUSED = "refused"  # the model declined to answer
    CUT = "cut"  # the answer ran into the length limit
    ERROR = "error"  # the provider did not answer: busy, down, or it rejected the key or the request
