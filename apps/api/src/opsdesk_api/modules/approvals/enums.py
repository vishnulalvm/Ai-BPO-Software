from enum import StrEnum


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    SENT_BACK = "sent_back"  # the work of a stage goes back, to it or to an earlier one, with what must change


class ActionKind(StrEnum):
    """What an agent is about to do outside Opsdesk. The approval rules are written in these."""

    POSTING = "posting"  # an entry in the books
    PAYMENT = "payment"  # money that goes out, or an entry that says it did
    EMAIL = "email"  # an email that is sent
    SHEET = "sheet"  # rows or cells of a spreadsheet
    FILE = "file"  # a file saved outside Opsdesk
    OTHER = "other"  # any other change outside Opsdesk


class PartyMatch(StrEnum):
    """Which other side a rule is about: the vendor or customer of an entry, the receiver of an email."""

    ANY = "any"
    NEW = "new"  # one Opsdesk has done nothing with before
    LISTED = "listed"  # one of the rule's own names
    UNLISTED = "unlisted"  # any that is not among the rule's own names


class Approver(StrEnum):
    """The least role that may decide a request. Whoever is above it may too."""

    MANAGER = "manager"
    ADMIN = "admin"
    OWNER = "owner"
