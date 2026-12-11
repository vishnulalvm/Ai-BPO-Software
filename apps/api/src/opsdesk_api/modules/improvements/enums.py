from enum import StrEnum


class ImprovementKind(StrEnum):
    """What an agent says should change. It decides what accepting the suggestion does."""

    # The agent's own instructions are wrong, unclear or silent about something. Accepting one that comes
    # with new instructions changes the agent.
    INSTRUCTIONS = "instructions"
    # Its steps: one is missing, one is not needed, or they are in the wrong order. A person changes the
    # workflow in the builder.
    WORKFLOW = "workflow"
    # The company has no rule for a case the agent keeps meeting. A person decides the rule and writes it down.
    PROCEDURE = "procedure"
    # Opsdesk itself cannot do something the work needs, or does it wrong. Nobody at the company can change
    # that: the report goes to whoever builds Opsdesk.
    PRODUCT = "product"


class ImprovementStatus(StrEnum):
    OPEN = "open"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
