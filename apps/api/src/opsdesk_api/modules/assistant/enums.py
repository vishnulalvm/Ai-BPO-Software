from enum import StrEnum


class ChangeKind(StrEnum):
    """What a proposed change would do. Each kind is prepared and applied in ``changes.py``."""

    AGENT_CREATE = "agent.create"
    AGENT_UPDATE = "agent.update"
    AGENT_WORKFLOW = "agent.workflow"
    HIERARCHY_SAVE = "hierarchy.save"
    COMPANY_UPDATE = "company.update"
    # Connecting needs the person's own sign-in at the provider: the card carries the button, and nothing
    # is applied on the server.
    CONNECTION_CONNECT = "connection.connect"
    CONNECTION_DISCONNECT = "connection.disconnect"
    TASK_CREATE = "task.create"
    TASK_ACT = "task.act"
    TASK_AGAIN = "task.again"
    NOTE_CREATE = "note.create"
    NOTE_UPDATE = "note.update"
    NOTE_DECIDE = "note.decide"


class ChangeStatus(StrEnum):
    # The assistant proposed it. Nothing has changed.
    PROPOSED = "proposed"
    # The person confirmed it and it was done, as them.
    DONE = "done"
    # The person said no. It can no longer be confirmed.
    DISMISSED = "dismissed"
