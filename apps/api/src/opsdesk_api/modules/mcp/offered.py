"""The tools a server offers, in the form Opsdesk keeps them and a model can be given them.

A server is somebody else's program. Its names, descriptions and schemas go into a request to a provider,
which refuses the whole request when one of them is not to its liking, and then the agent can do nothing at
all. So what a provider would refuse is put right here, once, when a person looks at the server; a tool that
cannot be put right is left out and named.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from mcp.types import Tool as McpTool
from pydantic import BaseModel, Field

from .enums import ToolUse

# How many of a server's tools are kept, and how many of them agents may be given. A model that is offered
# very many tools picks worse, and every one of them is paid for in every step.
KEPT_AT_MOST = 200
ON_AT_MOST = 40
NAME_CHARS = 64  # the providers' limit
DESCRIPTION_CHARS = 1500
SCHEMA_CHARS = 12_000
SCHEMA_DEPTH = 24
# At the top of a tool's schema providers take a plain object and nothing that chooses between shapes.
_NOT_AT_THE_TOP = ("$schema", "$id", "title", "oneOf", "anyOf", "allOf", "not", "enum", "const", "if", "then", "else")
_FIELD_NAME = re.compile(r"[a-zA-Z0-9_.-]{1,64}")


class Offered(BaseModel):
    """One tool of a server, as ``mcp_servers.tools`` keeps it."""

    # What the server calls it.
    name: str
    # What a model calls it: the server's prefix and the name, in the letters every provider takes.
    call: str
    title: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    use: ToolUse
    # The server's own word for it that the tool changes nothing. Only a hint: a person decides.
    reads: bool = False
    # The server says something else about this tool than when a person last looked at it. It is off until
    # one has.
    changed: bool = False


def prefix_of(name: str, taken: set[str]) -> str:
    """ "Linear (EU)" → "linear_eu". The start of its tools' names, unlike every other server's."""
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:18].strip("_") or "server"
    found, number = base, 2
    while found in taken:
        found, number = f"{base}_{number}", number + 1
    return found


def call_name(prefix: str, name: str, taken: set[str]) -> str:
    whole = f"{prefix}__{re.sub(r'[^a-zA-Z0-9_-]', '_', name)}"
    if len(whole) > NAME_CHARS or whole in taken:
        mark = hashlib.sha256(name.encode()).hexdigest()[:8]
        whole = f"{whole[: NAME_CHARS - 9]}_{mark}"
    return whole


class _UnusableError(ValueError):
    pass


def _checked(node: Any, depth: int = 0) -> Any:
    if depth > SCHEMA_DEPTH:
        raise _UnusableError
    if isinstance(node, list):
        return [_checked(item, depth + 1) for item in node]
    if not isinstance(node, dict):
        return node
    reference = node.get("$ref")
    if isinstance(reference, str) and not reference.startswith("#"):
        raise _UnusableError  # it is described somewhere else, and nobody will fetch that
    return {key: _checked(value, depth + 1) for key, value in node.items()}


def parameters_of(schema: Mapping[str, Any]) -> dict[str, Any] | None:
    """A tool's schema as every provider takes it. None: it cannot be used."""
    try:
        clean = _checked({key: value for key, value in schema.items() if key not in _NOT_AT_THE_TOP})
    except _UnusableError:
        return None
    if clean.get("type", "object") != "object":
        return None
    clean["type"] = "object"
    fields = clean.setdefault("properties", {})
    if not isinstance(fields, dict) or not all(_FIELD_NAME.fullmatch(name) for name in fields):
        return None
    if len(json.dumps(clean, ensure_ascii=False)) > SCHEMA_CHARS:
        return None
    return dict(clean)


def _text(value: str | None, limit: int) -> str:
    # The database keeps no zero bytes in a text.
    text = (value or "").replace("\x00", "").strip()
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def offer(tools: Sequence[McpTool], prefix: str, before: Sequence[Offered] = ()) -> tuple[list[Offered], list[str]]:
    """What a server offers now, and the names of the tools that cannot be used.

    A new tool changes things until a person says that it only looks things up: what the server says about
    that is a hint and no proof. A tool the company has seen before keeps what was said about it, as long as
    the server describes it the same way. One it now describes otherwise is off until a person has looked,
    because those words go to the agents. When agents have ``ON_AT_MOST`` tools of the server already, the
    rest are off.
    """
    known = {tool.name: tool for tool in before}
    found: list[Offered] = []
    left_out: list[str] = []
    taken: set[str] = set()
    for tool in tools:
        parameters = parameters_of(tool.input_schema)
        if parameters is None or "\\u0000" in json.dumps(parameters) or len(found) >= KEPT_AT_MOST:
            left_out.append(_text(tool.name, 80))
            continue
        hints = tool.annotations
        reads = bool(hints and hints.read_only_hint)
        call = call_name(prefix, tool.name, taken)
        taken.add(call)
        found.append(
            Offered(
                name=_text(tool.name, 200),
                call=call,
                title=_text(tool.title or (hints.title if hints else None) or tool.name, 120),
                description=_text(tool.description, DESCRIPTION_CHARS),
                parameters=parameters,
                use=ToolUse.CHANGE,
                reads=reads,
            )
        )
        if (was := known.get(found[-1].name)) is not None:
            one = found[-1]
            one.changed = was.changed or (was.description, was.parameters) != (one.description, one.parameters)
            one.use = ToolUse.OFF if one.changed else was.use
    on = 0
    for one in found:
        if one.use is not ToolUse.OFF:
            on += 1
            if on > ON_AT_MOST:
                one.use = ToolUse.OFF
    return found, left_out
