from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field, StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel

Line = Annotated[str, StringConstraints(max_length=300)]
Name = Annotated[str, StringConstraints(min_length=1, max_length=120)]


# What the office computer says about itself. It is the company's own machine, but what it sends is still
# read with limits: it is shown on a screen and named to agents.


class TallyHealth(ApiInput):
    # Whether Tally answered when the connector last asked.
    reachable: bool = False
    # The company whose books the connector works in: chosen at the computer, never from here.
    company: Name | None = None
    # Every company that is open in Tally right now.
    companies: list[Name] = Field(default_factory=list, max_length=50)
    # What is wrong, in a sentence that says what to do at the computer. None: nothing.
    problem: Line | None = None


class FolderHealth(ApiInput):
    # The name the folder was shared under at the computer. Its path stays there.
    name: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    problem: Line | None = None


class Health(ApiInput):
    version: Annotated[str, StringConstraints(max_length=40)] = ""
    platform: Annotated[str, StringConstraints(max_length=120)] = ""
    # None: Tally is not set up on this computer.
    tally: TallyHealth | None = None
    folders: list[FolderHealth] = Field(default_factory=list, max_length=50)


class PairIn(ApiInput):
    code: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    # What the computer calls itself.
    name: Annotated[str, StringConstraints(max_length=120)] = ""
    version: Annotated[str, StringConstraints(max_length=40)] = ""
    platform: Annotated[str, StringConstraints(max_length=120)] = ""


class PairOut(ApiModel):
    # The computer keeps this and sends it with every request. It is shown once, here.
    token: str
    device_id: UUID
    name: str
    company: str


class PollIn(ApiInput):
    health: Health = Field(default_factory=Health)
    # How long the answer may wait for work, in seconds. The server holds the request open that long.
    wait: float = Field(default=0, ge=0, le=60)


class CommandOut(ApiModel):
    id: UUID
    adapter: str
    command: str
    payload: dict[str, Any]
    # The same for every repeat of one piece of work: the computer answers a key it has done from its record.
    key: str


class PollOut(ApiModel):
    commands: list[CommandOut]
    # The shared folders in which a new file starts work. The computer looks into these and no others.
    watch: list[str]


class ResultIn(ApiInput):
    ok: bool
    result: dict[str, Any] = Field(default_factory=dict)
    # Why it was not done, when it was not.
    error: Annotated[str, StringConstraints(max_length=2000)] = ""


# What people see


class TallyOut(ApiModel):
    reachable: bool
    company: str | None
    companies: list[str]
    problem: str | None


class FolderOut(ApiModel):
    name: str
    problem: str | None


class DeviceOut(ApiModel):
    id: UUID
    name: str
    # Whether it asked for work in the last minute or so.
    online: bool
    last_seen_at: datetime | None
    paired_at: datetime
    version: str | None
    platform: str | None
    tally: TallyOut | None
    folders: list[FolderOut]


class PairingCodeOut(ApiModel):
    # Shown to the person once. They type it into Opsdesk Connector on the office computer.
    code: str
    expires_at: datetime
