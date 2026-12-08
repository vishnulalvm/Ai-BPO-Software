from datetime import datetime
from typing import Annotated

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.agents.enums import ModelProvider


class ProviderOut(ApiModel):
    """How one AI provider stands for this company. A saved key is never part of an answer."""

    provider: ModelProvider
    # Whether the company saved a key of its own, its last characters, and when it was saved.
    has_key: bool
    key_hint: str | None
    key_saved_at: datetime | None
    # Whether agents that use this provider can work now: it is switched on (the company's settings say
    # which are) and nothing is missing. False: their steps say why they were not run.
    ready: bool
    # What is missing to use it, an account or a key, as a sentence for people. It does not depend on the
    # switch, so a screen can show the switch as the person set it and this next to it. Null: nothing.
    problem: str | None


class ProviderKeyIn(ApiInput):
    # The provider checks the key when an agent first uses it. Here: one unbroken run of characters.
    key: Annotated[str, StringConstraints(min_length=8, max_length=400, pattern=r"^\S+$")]
