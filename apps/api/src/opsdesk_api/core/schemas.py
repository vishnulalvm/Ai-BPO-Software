"""Base for request and response bodies.

JSON uses camelCase, like the web app's types. Python uses snake_case. Responses can be built straight from
database rows (``from_attributes``).
"""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class ApiInput(ApiModel):
    """Base for request bodies: text is trimmed, and a field this API does not know is an error, not a silent no-op."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="forbid", str_strip_whitespace=True
    )
