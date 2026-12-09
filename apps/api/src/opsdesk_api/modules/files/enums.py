from enum import StrEnum


class FileStatus(StrEnum):
    UPLOADING = "uploading"  # a place in storage is reserved; the bytes have not been confirmed
    CHECKING = "checking"  # the bytes are there and are being looked at
    READY = "ready"  # checked and readable: it can be attached, opened and read by agents
    REJECTED = "rejected"  # refused; ``problem`` says why
    REMOVED = "removed"  # no longer kept: taken away by a person, or by the company's retention period


class FileKind(StrEnum):
    PDF = "pdf"
    IMAGE = "image"
    SHEET = "sheet"
    DOCUMENT = "document"
    EMAIL = "email"
