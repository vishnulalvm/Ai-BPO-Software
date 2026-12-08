"""Base for request and response bodies.

JSON uses camelCase, like the web app's types. Python uses snake_case. Responses can be built straight from
database rows (``from_attributes``).
"""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)
