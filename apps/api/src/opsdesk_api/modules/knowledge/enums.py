from enum import StrEnum


class NoteStatus(StrEnum):
    # An agent wrote it down while it worked. No agent is shown it until a person approves it.
    SUGGESTED = "suggested"
    # Agents are given it. A note a person writes starts here.
    APPROVED = "approved"
    # A person said no to a suggestion. Kept, so that the same suggestion is not made again.
    REJECTED = "rejected"
