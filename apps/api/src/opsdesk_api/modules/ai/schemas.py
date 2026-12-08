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
    # Whether agents that use this provider can work now. False: their steps say why they were not run.
    ready: bool
    # Why not, as a sentence for people. Null when ready.
    problem: str | None


class ProviderKeyIn(ApiInput):
    # The provider checks the key when an agent first uses it. Here: one unbroken run of characters.
    key: Annotated[str, StringConstraints(min_length=8, max_length=400, pattern=r"^\S+$")]
