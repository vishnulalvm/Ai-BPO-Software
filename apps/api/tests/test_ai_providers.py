"""The three provider adapters, against what each provider's API sends over the wire.

Nothing here reaches a provider: the HTTP layer of each SDK is replaced, so a test reads the exact request
the SDK would have sent and answers with a response in the provider's own format.
"""

import base64
import json
from collections.abc import Iterator
from typing import Any

import anthropic
import httpx2
import openai
import pytest

from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.runtime.chat import (
    BadRequestError,
    BusyError,
    ChatModel,
    ChatRequest,
    KeyRejectedError,
    ModelError,
    ModelUnavailableError,
    Seen,
    ToolCall,
    ToolResult,
    ToolSpec,
    Turn,
)
from opsdesk_api.runtime.providers import claude, make_model
from opsdesk_api.runtime.registry import Spent

Answer = tuple[int, dict[str, Any]] | tuple[int, dict[str, Any], dict[str, str]] | Exception | httpx2.Response

LOOKUP = ToolSpec(
    "find_tasks",
    "Search the company's tasks.",
    {
        "type": "object",
        "properties": {"words": {"type": "string"}},
        "required": ["words"],
        "additionalProperties": False,
    },
)
SHAPE = {
    "type": "object",
    "properties": {"done": {"type": "boolean"}},
    "required": ["done"],
    "additionalProperties": False,
}


class Wire:
    """Stands in for a provider's server: keeps what was sent and answers from a list."""

    def __init__(self, *answers: Answer) -> None:
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx2.Response):
            return answer
        status, body, *headers = answer
        return httpx2.Response(status, json=body, headers=headers[0] if headers else None)

    def sent(self, index: int = -1) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[index].content)
        return body


def streamed(*events: dict[str, Any], named: bool = True, headers: dict[str, str] | None = None) -> httpx2.Response:
    """An answer that comes as server-sent events. ``named``: each event is announced by its type, as
    Anthropic and OpenAI do; Gemini sends the data alone."""
    lines = [(f"event: {event['type']}\n" if named else "") + f"data: {json.dumps(event)}\n\n" for event in events]
    return httpx2.Response(200, content="".join(lines), headers={"content-type": "text/event-stream"} | (headers or {}))


class Heard:
    """Keeps the pieces of an answer as they arrive."""

    def __init__(self) -> None:
        self.pieces: list[str] = []

    def __call__(self, piece: str) -> None:
        self.pieces.append(piece)


def model_on(provider: ModelProvider, wire: Wire, base_url: str | None = None) -> ChatModel:
    transport = httpx2.MockTransport(wire)
    client: Any
    if provider is ModelProvider.CLAUDE:
        client = anthropic.DefaultAsyncHttpxClient(transport=transport)
    elif provider is ModelProvider.OPENAI:
        client = openai.DefaultAsyncHttpxClient(transport=transport)
    else:
        client = httpx2.AsyncClient(transport=transport)
    return make_model(provider, "the-key", timeout=5, base_url=base_url, http_client=client)


def request(model: str, *turns: Turn, tools: bool = True, answer: bool = True) -> ChatRequest:
    return ChatRequest(
        system="You are the Accounts Agent.",
        turns=turns or (Turn("user", "Read the invoice."),),
        tools=(LOOKUP,) if tools else (),
        answer=SHAPE if answer else None,
        answer_name="ActionAnswer",
        model=model,
        max_tokens=4000,
        effort="low",
    )


# Claude

CLAUDE_THINKING = {"type": "thinking", "thinking": "The task names an invoice.", "signature": "c2lnbmVk"}


def claude_message(*content: dict[str, Any], stop: str = "end_turn", **usage: int) -> dict[str, Any]:
    return {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": list(content),
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 120, "output_tokens": 40} | usage,
    }


async def test_claude_is_asked_in_the_form_its_current_models_take() -> None:
    wire = Wire((200, claude_message({"type": "text", "text": '{"done": true}'})))
    model = model_on(ModelProvider.CLAUDE, wire)

    await model.complete(request("claude-sonnet-5-5"))
    await model.close()

    sent = wire.requests[0]
    assert sent.url.path == "/v1/messages"
    assert sent.headers["authorization"] == "Bearer the-key"
    assert wire.sent() == {
        "model": "claude-sonnet-5-5",
        "max_tokens": 4000,
        "system": "You are the Accounts Agent.",
        "messages": [{"role": "user", "content": "Read the invoice."}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SHAPE}},
        "cache_control": {"type": "ephemeral"},
        "tools": [
            {
                "name": "find_tasks",
                "description": "Search the company's tasks.",
                "input_schema": LOOKUP.schema,
                "strict": True,
            }
        ],
    }  # and nothing else: these models refuse sampling settings, a thinking budget and a forced tool


def lookup(name: str, fields: int = 1, either: int = 0) -> ToolSpec:
    """A tool with so many fields, of which so many are either a word or nothing."""
    properties: dict[str, Any] = {f"field_{n}": {"type": "string"} for n in range(fields)}
    properties |= {f"maybe_{n}": {"anyOf": [{"type": "string"}, {"type": "null"}]} for n in range(either)}
    schema = {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}
    return ToolSpec(name, f"Look up {name}.", schema)


async def test_claude_guarantees_the_arguments_of_as_many_tools_as_a_request_may_hold() -> None:
    # Claude refuses a request with more than 20 guaranteed tools outright. The assistant has 21.
    tools = [lookup(f"tool_{n:02}", fields=1 + n) for n in range(23)]
    wire = Wire((200, claude_message({"type": "text", "text": "Hello"})))
    asked = ChatRequest(
        model="claude-sonnet-5-5",
        system="You are Opsdesk.",
        turns=(Turn("user", "Hello"),),
        tools=tuple(tools),
        max_tokens=4000,
    )

    await model_on(ModelProvider.CLAUDE, wire).complete(asked)

    sent = wire.sent()["tools"]
    assert [tool["name"] for tool in sent] == [tool.name for tool in tools]  # every tool is still offered, in order
    assert all(tool["input_schema"] == spec.schema for tool, spec in zip(sent, tools, strict=True))
    guaranteed = [tool["name"] for tool in sent if tool.get("strict")]
    assert len(guaranteed) == claude.STRICT_TOOLS
    # The three left out are the ones with the least to get wrong, and they say nothing about it.
    assert [tool["name"] for tool in sent if "strict" not in tool] == ["tool_00", "tool_01", "tool_02"]


def test_claudes_guarantee_also_stops_at_the_either_or_fields_a_request_may_hold() -> None:
    few = [lookup("find", fields=2), lookup("change", fields=3, either=5)]
    assert claude.held_to_schema(few) == {"find", "change"}

    # 5 + 5 + 5 fit under 16; a fourth such tool does not, and a plain one after it still does.
    many = [lookup(f"change_{n}", fields=9 - n, either=5) for n in range(4)] + [lookup("find")]
    assert claude.held_to_schema(many) == {"change_0", "change_1", "change_2", "find"}

    # The answer's own shape counts: with 12 such fields of its own it leaves room for no tool that has 5.
    answer = lookup("answer", either=12).schema
    assert claude.held_to_schema(many, answer) == {"find"}
    assert claude.held_to_schema(many) == claude.held_to_schema(list(reversed(many)))  # whatever the order


TOO_LARGE = {
    "type": "error",
    "error": {"type": "invalid_request_error", "message": "The compiled grammar is too large."},
}


@pytest.fixture(autouse=True)
def nothing_remembered() -> Iterator[None]:
    """What Claude refused to guarantee in one test is not known in the next."""
    claude.TOO_MUCH.clear()
    yield
    claude.TOO_MUCH.clear()


@pytest.mark.parametrize("heard", [False, True])
async def test_tools_claude_will_not_guarantee_together_are_sent_again_without_the_guarantee(heard: bool) -> None:
    # Under every limit that can be counted, Claude still refused the assistant's tools: too much to guarantee.
    hello = claude_message({"type": "text", "text": "Hello"})
    again = streamed(*claude_stream({"type": "text", "text": "Hello"})) if heard else (200, hello)
    later = streamed(*claude_stream({"type": "text", "text": "Hello"})) if heard else (200, hello)
    wire = Wire((400, TOO_LARGE), again, later)
    model = model_on(ModelProvider.CLAUDE, wire)
    asked = request("claude-sonnet-5-5", answer=False)
    words: list[str] = []
    hear = words.append if heard else None

    reply = await model.complete(asked, hear)

    assert reply.text == "Hello"
    first, second = wire.sent(0), wire.sent(1)
    assert first["tools"][0]["strict"] is True
    assert second["tools"] == [
        {"name": "find_tasks", "description": "Search the company's tasks.", "input_schema": LOOKUP.schema}
    ]
    assert {key: value for key, value in first.items() if key != "tools"} == {
        key: value for key, value in second.items() if key != "tools"
    }  # nothing else about the request changed

    # The next request with these tools is not refused first: it goes without the guarantee from the start.
    await model.complete(asked, hear)
    assert len(wire.requests) == 3
    assert "strict" not in wire.sent(2)["tools"][0]
    assert "".join(words) == ("HelloHello" if heard else "")  # nothing of the refused request was heard


async def test_a_request_claude_refuses_either_way_is_refused_and_nothing_is_remembered() -> None:
    wire = Wire((400, claude_error("invalid_request_error")), (400, claude_error("invalid_request_error")))
    model = model_on(ModelProvider.CLAUDE, wire)

    with pytest.raises(BadRequestError):
        await model.complete(request("claude-sonnet-5-5"))

    assert len(wire.requests) == 2
    assert not claude.TOO_MUCH


async def test_a_request_with_no_guaranteed_tool_is_refused_at_once() -> None:
    wire = Wire((400, claude_error("invalid_request_error")))

    with pytest.raises(BadRequestError):
        await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-sonnet-5-5", tools=False))

    assert len(wire.requests) == 1


async def test_claude_free_text_without_tools_sends_neither() -> None:
    wire = Wire((200, claude_message({"type": "text", "text": "Hello"})))

    reply = await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-haiku-5-5", tools=False, answer=False))

    assert "tools" not in wire.sent()
    assert wire.sent()["output_config"] == {"effort": "low"}
    assert (reply.text, reply.stop, list(reply.calls)) == ("Hello", "end", [])


async def test_claudes_answer_is_read_with_what_it_used() -> None:
    answer = claude_message(
        CLAUDE_THINKING,
        {"type": "text", "text": '{"done": '},
        {"type": "text", "text": "true}"},
        cache_read_input_tokens=900,
        cache_creation_input_tokens=30,
    )
    wire = Wire((200, answer, {"request-id": "req_011"}))

    reply = await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-sonnet-5-5"))

    assert reply.text == '{"done": true}'  # the thinking is not part of the answer
    assert reply.stop == "end"
    assert reply.spent == Spent(tokens_in=120, tokens_out=40, cache_read=900, cache_write=30)
    assert (reply.model, reply.request_id) == ("claude-sonnet-5-5", "req_011")


async def test_claudes_tool_calls_come_back_and_its_turn_is_sent_again_as_it_was() -> None:
    use = {"type": "tool_use", "id": "toolu_01", "name": "find_tasks", "input": {"words": "INV-2041"}}
    wire = Wire(
        (200, claude_message(CLAUDE_THINKING, use, stop="tool_use")),
        (200, claude_message({"type": "text", "text": '{"done": true}'})),
    )
    model = model_on(ModelProvider.CLAUDE, wire)
    first = request("claude-sonnet-5-5")

    reply = await model.complete(first)
    call = ToolCall("toolu_01", "find_tasks", {"words": "INV-2041"})
    results = Turn("tools", results=[ToolResult(call, "No other task mentions it."), ToolResult(call, "No.", True)])
    await model.complete(request("claude-sonnet-5-5", *first.turns, reply.turn(), results))

    assert (reply.stop, list(reply.calls)) == ("tools", [call])
    assert wire.sent()["messages"] == [
        {"role": "user", "content": "Read the invoice."},
        # With its thinking and the signature: a turn that was rebuilt from its text would be refused.
        {"role": "assistant", "content": [CLAUDE_THINKING, use]},
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_01",
                    "content": "No other task mentions it.",
                    "is_error": False,
                },
                {"type": "tool_result", "tool_use_id": "toolu_01", "content": "No.", "is_error": True},
            ],
        },
    ]


def claude_stream(*blocks: dict[str, Any], stop: str = "end_turn") -> list[dict[str, Any]]:
    """The events Anthropic sends for a message with these content blocks. Text arrives in two pieces, a
    tool's arguments as pieces of JSON."""
    start = claude_message(stop="end_turn", output_tokens=1, cache_read_input_tokens=900) | {"stop_reason": None}
    events: list[dict[str, Any]] = [{"type": "message_start", "message": start}]
    for index, block in enumerate(blocks):
        deltas: list[dict[str, Any]]
        if block["type"] == "text":
            empty, half = block | {"text": ""}, len(block["text"]) // 2
            deltas = [{"type": "text_delta", "text": piece} for piece in (block["text"][:half], block["text"][half:])]
        elif block["type"] == "thinking":
            empty = block | {"thinking": "", "signature": ""}
            deltas = [
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        else:
            empty = block | {"input": {}}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        events.append({"type": "content_block_start", "index": index, "content_block": empty})
        events += [{"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas]
        events.append({"type": "content_block_stop", "index": index})
    events.append(
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": 40},
        }
    )
    return [*events, {"type": "message_stop"}]


async def test_claudes_answer_can_be_heard_while_it_is_written() -> None:
    call = {"type": "tool_use", "id": "toolu_01", "name": "find_tasks", "input": {"words": "INV-2041"}}
    events = claude_stream(CLAUDE_THINKING, {"type": "text", "text": "Let me look."}, call, stop="tool_use")
    wire = Wire(streamed(*events, headers={"request-id": "req_012"}))
    heard = Heard()

    reply = await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-sonnet-5-5", answer=False), heard)

    assert wire.sent()["stream"] is True
    assert heard.pieces == ["Let me", " look."]  # the thinking is not passed on
    assert (reply.text, reply.stop) == ("Let me look.", "tools")
    assert reply.calls == [ToolCall("toolu_01", "find_tasks", {"words": "INV-2041"})]
    assert reply.spent == Spent(tokens_in=120, tokens_out=40, cache_read=900)
    assert (reply.model, reply.request_id) == ("claude-sonnet-5-5", "req_012")
    # The turn that goes back with the tool's result is whole: the thinking with its signature, then the rest.
    assert [block.type for block in reply.native] == ["thinking", "text", "tool_use"]
    assert reply.native[0].signature == "c2lnbmVk"


@pytest.mark.parametrize(
    ("kind", "error"),
    [
        ("overloaded_error", BusyError),
        ("billing_error", KeyRejectedError),
        ("invalid_request_error", BadRequestError),
    ],
)
async def test_claude_can_fail_after_it_began_to_answer(kind: str, error: type[ModelError]) -> None:
    events = claude_stream({"type": "text", "text": "Let me look."})[:3]
    wire = Wire(streamed(*events, {"type": "error", "error": {"type": kind, "message": "It went wrong"}}))
    heard = Heard()

    with pytest.raises(error):
        await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-sonnet-5-5", answer=False), heard)

    assert heard.pieces == ["Let me"]


async def test_a_turn_claude_did_not_make_itself_is_written_out() -> None:
    wire = Wire((200, claude_message({"type": "text", "text": "ok"})))
    said = Turn("assistant", "Let me look.", [ToolCall("call-1", "find_tasks", {"words": "x"})])

    await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-sonnet-5", Turn("user", "Go"), said))

    assert wire.sent()["messages"][1] == {
        "role": "assistant",
        "content": [
            {"type": "text", "text": "Let me look."},
            {"type": "tool_use", "id": "call-1", "name": "find_tasks", "input": {"words": "x"}},
        ],
    }


@pytest.mark.parametrize(("stop", "ours"), [("max_tokens", "length"), ("refusal", "refused"), ("end_turn", "end")])
async def test_why_claude_stopped(stop: str, ours: str) -> None:
    wire = Wire((200, claude_message({"type": "text", "text": "…"}, stop=stop)))

    assert (await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-sonnet-5-5"))).stop == ours


def claude_error(kind: str) -> dict[str, Any]:
    return {"type": "error", "error": {"type": kind, "message": "No."}}


@pytest.mark.parametrize(
    ("status", "kind", "error"),
    [
        (401, "authentication_error", KeyRejectedError),
        (403, "permission_error", KeyRejectedError),
        (402, "billing_error", KeyRejectedError),
        (404, "not_found_error", ModelUnavailableError),
        (400, "invalid_request_error", BadRequestError),
        (413, "request_too_large", BadRequestError),
        (429, "rate_limit_error", BusyError),
        (500, "api_error", BusyError),
        (529, "overloaded_error", BusyError),
    ],
)
async def test_what_claude_refuses(status: int, kind: str, error: type[ModelError]) -> None:
    wire = Wire((status, claude_error(kind)))

    with pytest.raises(error) as raised:
        # Without tools: a 400 for a request with guaranteed tools is tried once more without the guarantee.
        await model_on(ModelProvider.CLAUDE, wire).complete(request("claude-sonnet-5-5", tools=False))

    assert raised.value.provider is ModelProvider.CLAUDE
    assert len(wire.requests) == 1  # the SDK does not try again by itself: the router does, and counts
    assert "the-key" not in str(raised.value)


async def test_claude_says_how_long_to_wait() -> None:
    wire = Wire((429, claude_error("rate_limit_error"), {"retry-after": "7"}), (529, claude_error("overloaded_error")))
    model = model_on(ModelProvider.CLAUDE, wire)

    with pytest.raises(BusyError) as limited:
        await model.complete(request("claude-sonnet-5-5"))
    with pytest.raises(BusyError) as overloaded:
        await model.complete(request("claude-sonnet-5-5"))

    assert (limited.value.retry_after, overloaded.value.retry_after) == (7.0, None)


@pytest.mark.parametrize("provider", list(ModelProvider))
@pytest.mark.parametrize("failure", [httpx2.ConnectError("no route"), httpx2.ReadTimeout("too slow")])
async def test_a_provider_that_cannot_be_reached_is_busy(provider: ModelProvider, failure: Exception) -> None:
    with pytest.raises(BusyError):
        await model_on(provider, Wire(failure)).complete(request("a-model"))


async def test_a_deployment_can_put_a_gateway_in_front_of_a_provider() -> None:
    answers = {
        ModelProvider.CLAUDE: claude_message({"type": "text", "text": "ok"}),
        ModelProvider.OPENAI: openai_response(openai_message("ok")),
        ModelProvider.GEMINI: gemini_response({"text": "ok"}),
    }
    paths = {}
    for provider, answer in answers.items():
        wire = Wire((200, answer))
        reply = await model_on(provider, wire, f"https://gateway.internal/{provider.value}").complete(
            request("a-model")
        )
        assert reply.text == "ok"
        assert wire.requests[0].url.host == "gateway.internal"
        paths[provider] = wire.requests[0].url.path

    assert paths[ModelProvider.CLAUDE] == "/claude/v1/messages"
    assert paths[ModelProvider.OPENAI] == "/openai/responses"
    assert paths[ModelProvider.GEMINI].startswith("/gemini/")
    assert paths[ModelProvider.GEMINI].endswith(":generateContent")


# OpenAI

REASONING = {"type": "reasoning", "id": "rs_01", "summary": [], "encrypted_content": "gAAAAAB-encrypted"}


def openai_message(text: str, kind: str = "output_text") -> dict[str, Any]:
    part = (
        {"type": "output_text", "text": text, "annotations": []}
        if kind == "output_text"
        else {"type": "refusal", "refusal": text}
    )
    return {"type": "message", "id": "msg_01", "role": "assistant", "status": "completed", "content": [part]}


def openai_response(*output: dict[str, Any], incomplete: str | None = None) -> dict[str, Any]:
    return {
        "id": "resp_01",
        "object": "response",
        "created_at": 1765152000,
        "status": "incomplete" if incomplete else "completed",
        "model": "gpt-6.2-sol-2026-11-02",
        "output": list(output),
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "incomplete_details": {"reason": incomplete} if incomplete else None,
        "usage": {
            "input_tokens": 1000,
            "input_tokens_details": {"cached_tokens": 800},
            "output_tokens": 90,
            "output_tokens_details": {"reasoning_tokens": 40},
            "total_tokens": 1090,
        },
    }


async def test_openai_is_asked_through_the_responses_api_and_keeps_nothing() -> None:
    wire = Wire((200, openai_response(REASONING, openai_message('{"done": true}')), {"x-request-id": "req_o1"}))
    model = model_on(ModelProvider.OPENAI, wire)

    reply = await model.complete(request("gpt-6.2-sol"))
    await model.close()

    sent = wire.requests[0]
    assert sent.url.path == "/v1/responses"
    assert sent.headers["authorization"] == "Bearer the-key"
    assert wire.sent() == {
        "model": "gpt-6.2-sol",
        "instructions": "You are the Accounts Agent.",
        "input": [{"role": "user", "content": "Read the invoice."}],
        "max_output_tokens": 4000,
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "tools": [
            {
                "type": "function",
                "name": "find_tasks",
                "description": "Search the company's tasks.",
                "parameters": LOOKUP.schema,
                "strict": True,
            }
        ],
        "text": {"format": {"type": "json_schema", "name": "ActionAnswer", "schema": SHAPE, "strict": True}},
    }
    assert (reply.text, reply.stop) == ('{"done": true}', "end")
    # Cached input is billed apart: it is not counted twice.
    assert reply.spent == Spent(tokens_in=200, tokens_out=90, cache_read=800)
    assert (reply.model, reply.request_id) == ("gpt-6.2-sol-2026-11-02", "req_o1")


async def test_openais_tool_calls_come_back_and_its_reasoning_is_sent_again() -> None:
    asked = {
        "type": "function_call",
        "id": "fc_01",
        "call_id": "call_abc",
        "name": "find_tasks",
        "arguments": '{"words": "INV-2041"}',
        "status": "completed",
    }
    wire = Wire((200, openai_response(REASONING, asked)), (200, openai_response(openai_message('{"done": true}'))))
    model = model_on(ModelProvider.OPENAI, wire)
    first = request("gpt-6.2-sol", answer=False, tools=False)

    reply = await model.complete(first)
    call = ToolCall("call_abc", "find_tasks", {"words": "INV-2041"})
    results = Turn("tools", results=[ToolResult(call, "No other task mentions it.")])
    await model.complete(request("gpt-6.2-sol", *first.turns, reply.turn(), results, answer=False, tools=False))

    assert (reply.stop, list(reply.calls)) == ("tools", [call])
    assert "tools" not in wire.sent(0)
    assert "text" not in wire.sent(0)
    again = wire.sent()["input"]
    assert again[0] == {"role": "user", "content": "Read the invoice."}
    assert again[1]["type"] == "reasoning"
    assert again[1]["encrypted_content"] == "gAAAAAB-encrypted"  # nothing is stored there, so it travels with us
    assert (again[2]["type"], again[2]["call_id"], again[2]["arguments"]) == (
        "function_call",
        "call_abc",
        '{"words": "INV-2041"}',
    )
    assert again[3] == {"type": "function_call_output", "call_id": "call_abc", "output": "No other task mentions it."}


def openai_stream(response: dict[str, Any], *pieces: str, ends: str = "response.completed") -> list[dict[str, Any]]:
    began = response | {"status": "in_progress", "output": [], "usage": None}
    deltas = [
        {
            "type": "response.output_text.delta",
            "sequence_number": number,
            "item_id": "msg_01",
            "output_index": 0,
            "content_index": 0,
            "delta": piece,
            "logprobs": [],
        }
        for number, piece in enumerate(pieces, start=1)
    ]
    return [
        {"type": "response.created", "sequence_number": 0, "response": began},
        *deltas,
        {"type": ends, "sequence_number": len(pieces) + 1, "response": response},
    ]


async def test_openais_answer_can_be_heard_while_it_is_written() -> None:
    call = {"type": "function_call", "id": "fc_01", "call_id": "call_9", "name": "find_tasks", "arguments": "{}"}
    whole = openai_response(openai_message("Let me look."), call)
    wire = Wire(streamed(*openai_stream(whole, "Let me", " look."), headers={"x-request-id": "req_o2"}))
    heard = Heard()

    reply = await model_on(ModelProvider.OPENAI, wire).complete(request("gpt-6.2-sol", answer=False), heard)

    assert wire.sent()["stream"] is True
    assert heard.pieces == ["Let me", " look."]
    assert (reply.text, reply.stop, reply.request_id) == ("Let me look.", "tools", "req_o2")
    assert reply.calls == [ToolCall("call_9", "find_tasks", {})]
    assert reply.spent == Spent(tokens_in=200, tokens_out=90, cache_read=800)
    assert [item.type for item in reply.native] == ["message", "function_call"]


async def test_an_openai_answer_that_was_cut_off_is_still_read_from_the_stream() -> None:
    whole = openai_response(openai_message("The invoice is"), incomplete="max_output_tokens")
    wire = Wire(streamed(*openai_stream(whole, "The invoice is", ends="response.incomplete")))

    reply = await model_on(ModelProvider.OPENAI, wire).complete(request("gpt-6.2-sol", answer=False), Heard())

    assert (reply.text, reply.stop) == ("The invoice is", "length")


@pytest.mark.parametrize(
    ("last", "error"),
    [
        ({"type": "response.failed", "response": {"error": {"code": "server_error", "message": "Later"}}}, BusyError),
        ({"type": "response.failed", "response": {"error": None}}, BusyError),
        (
            {"type": "response.failed", "response": {"error": {"code": "invalid_prompt", "message": "No"}}},
            BadRequestError,
        ),
        ({"type": "error", "code": "server_error", "message": "Try again", "param": None}, BusyError),
        (None, BusyError),  # the connection closed before the response was complete
    ],
)
async def test_openai_can_fail_after_it_began_to_answer(last: dict[str, Any] | None, error: type[ModelError]) -> None:
    began = openai_stream(openai_response(openai_message("Let me look.")), "Let me")[:2]
    if last is not None:
        failed = {"sequence_number": 2} | last
        if "response" in failed:
            failed["response"] = openai_response() | {"status": "failed"} | failed["response"]
        began.append(failed)
    wire = Wire(streamed(*began))
    heard = Heard()

    with pytest.raises(error):
        await model_on(ModelProvider.OPENAI, wire).complete(request("gpt-6.2-sol", answer=False), heard)

    assert heard.pieces == ["Let me"]


async def test_a_turn_openai_did_not_make_itself_is_written_out() -> None:
    wire = Wire((200, openai_response(openai_message("ok"))))
    said = Turn("assistant", "Let me look.", [ToolCall("call-1", "find_tasks", {"words": "x"})])

    await model_on(ModelProvider.OPENAI, wire).complete(request("gpt-6-luna", Turn("user", "Go"), said))

    assert wire.sent()["input"][1:] == [
        {"role": "assistant", "content": "Let me look."},
        {"type": "function_call", "call_id": "call-1", "name": "find_tasks", "arguments": '{"words": "x"}'},
    ]


async def test_why_openai_stopped() -> None:
    wire = Wire(
        (200, openai_response(openai_message("I can't help with that.", "refusal"))),
        (200, openai_response(incomplete="content_filter")),
        (200, openai_response(openai_message('{"done": tr'), incomplete="max_output_tokens")),
    )
    model = model_on(ModelProvider.OPENAI, wire)

    stops = [(await model.complete(request("gpt-6.2-sol"))).stop for _ in range(3)]

    assert stops == ["refused", "refused", "length"]


def openai_error(code: str | None = None) -> dict[str, Any]:
    return {"error": {"message": "No.", "type": "invalid_request_error", "param": None, "code": code}}


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (401, "invalid_api_key", KeyRejectedError),
        (403, None, KeyRejectedError),
        (402, None, KeyRejectedError),
        (404, "model_not_found", ModelUnavailableError),
        (400, None, BadRequestError),
        (429, "rate_limit_exceeded", BusyError),
        (429, "insufficient_quota", KeyRejectedError),  # out of credit: waiting does not help
        (500, None, BusyError),
        (503, None, BusyError),
    ],
)
async def test_what_openai_refuses(status: int, code: str | None, error: type[ModelError]) -> None:
    wire = Wire((status, openai_error(code)))

    with pytest.raises(error) as raised:
        await model_on(ModelProvider.OPENAI, wire).complete(request("gpt-6.2-sol"))

    assert raised.value.provider is ModelProvider.OPENAI
    assert len(wire.requests) == 1
    assert "the-key" not in str(raised.value)


async def test_openai_says_how_long_to_wait() -> None:
    wire = Wire((429, openai_error("rate_limit_exceeded"), {"retry-after": "12"}), (503, openai_error()))
    model = model_on(ModelProvider.OPENAI, wire)

    with pytest.raises(BusyError) as limited:
        await model.complete(request("gpt-6.2-sol"))
    with pytest.raises(BusyError) as down:
        await model.complete(request("gpt-6.2-sol"))

    assert (limited.value.retry_after, down.value.retry_after) == (12.0, None)


# Gemini


def gemini_response(*parts: dict[str, Any], finish: str = "STOP") -> dict[str, Any]:
    return {
        "candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": finish, "index": 0}],
        "usageMetadata": {
            "promptTokenCount": 500,
            "cachedContentTokenCount": 100,
            "candidatesTokenCount": 30,
            "thoughtsTokenCount": 12,
            "totalTokenCount": 542,
        },
        "modelVersion": "gemini-4-hydrogen",
        "responseId": "resp-g1",
    }


async def test_gemini_is_asked_with_its_own_names_for_things() -> None:
    thought = {"text": "The task names an invoice.", "thought": True}
    wire = Wire((200, gemini_response(thought, {"text": '{"done": true}'})))
    model = model_on(ModelProvider.GEMINI, wire)

    reply = await model.complete(request("gemini-4-hydrogen"))
    await model.close()

    sent = wire.requests[0]
    assert sent.url.path.endswith("/models/gemini-4-hydrogen:generateContent")
    assert sent.headers["x-goog-api-key"] == "the-key"
    assert "the-key" not in str(sent.url)
    body = wire.sent()
    assert body["contents"] == [{"role": "user", "parts": [{"text": "Read the invoice."}]}]
    assert body["systemInstruction"] == {"parts": [{"text": "You are the Accounts Agent."}], "role": "user"}
    assert body["tools"] == [
        {
            "functionDeclarations": [
                {
                    "name": "find_tasks",
                    "description": "Search the company's tasks.",
                    "parameters_json_schema": LOOKUP.schema,  # the SDK sends this name as it is
                }
            ]
        }
    ]
    assert body["generationConfig"] == {
        "maxOutputTokens": 4000,
        "responseMimeType": "application/json",
        "responseJsonSchema": SHAPE,
    }
    assert (reply.text, reply.stop) == ('{"done": true}', "end")  # without the thinking
    # Thinking is billed as output; cached input is not counted twice.
    assert reply.spent == Spent(tokens_in=400, tokens_out=42, cache_read=100)
    assert (reply.model, reply.request_id) == ("gemini-4-hydrogen", "resp-g1")


async def test_geminis_tool_calls_are_numbered_and_its_turn_is_sent_again_as_it_was() -> None:
    asked = {"functionCall": {"name": "find_tasks", "args": {"words": "INV-2041"}}, "thoughtSignature": "c2lnbmVk"}
    wire = Wire((200, gemini_response(asked)), (200, gemini_response({"text": '{"done": true}'})))
    model = model_on(ModelProvider.GEMINI, wire)
    first = request("gemini-4-hydrogen", tools=False, answer=False)

    reply = await model.complete(first)
    call = ToolCall("call-1", "find_tasks", {"words": "INV-2041"})
    results = Turn("tools", results=[ToolResult(call, "No other task mentions it."), ToolResult(call, "No.", True)])
    await model.complete(request("gemini-4-hydrogen", *first.turns, reply.turn(), results, tools=False, answer=False))

    assert (reply.stop, list(reply.calls)) == ("tools", [call])
    assert "tools" not in wire.sent(0)
    assert wire.sent(0)["generationConfig"] == {"maxOutputTokens": 4000}
    assert wire.sent()["contents"][1:] == [
        {"role": "model", "parts": [asked]},  # with the signature of its thinking
        {
            "role": "user",
            "parts": [
                {"functionResponse": {"name": "find_tasks", "response": {"result": "No other task mentions it."}}},
                {"functionResponse": {"name": "find_tasks", "response": {"error": "No."}}},
            ],
        },
    ]


async def test_geminis_answer_can_be_heard_while_it_is_written() -> None:
    thought = {"text": "The task names an invoice.", "thought": True}
    call = {"functionCall": {"name": "find_tasks", "args": {"words": "INV-2041"}}, "thoughtSignature": "c2lnbmVk"}
    chunks = [
        gemini_response(thought, {"text": "Let me"}) | {"usageMetadata": {"promptTokenCount": 500}},
        gemini_response({"text": " look."}) | {"usageMetadata": {"promptTokenCount": 500}},
        gemini_response(call),
    ]
    for chunk in chunks[:2]:
        del chunk["candidates"][0]["finishReason"]
    wire = Wire(streamed(*chunks, named=False))
    heard = Heard()

    reply = await model_on(ModelProvider.GEMINI, wire).complete(request("gemini-4-hydrogen", answer=False), heard)

    assert wire.requests[-1].url.path.endswith("/models/gemini-4-hydrogen:streamGenerateContent")
    assert heard.pieces == ["Let me", " look."]  # the thinking is not passed on
    assert (reply.text, reply.stop) == ("Let me look.", "tools")
    assert reply.calls == [ToolCall("call-4", "find_tasks", {"words": "INV-2041"})]  # numbered by its part
    assert reply.spent == Spent(tokens_in=400, tokens_out=42, cache_read=100)  # as the last chunk counts it
    assert (reply.model, reply.request_id) == ("gemini-4-hydrogen", "resp-g1")
    # The turn that goes back is whole: every part of every chunk, with the signature of the thinking.
    assert [bool(part.thought) for part in reply.native.parts] == [True, False, False, False]
    assert reply.native.parts[-1].thought_signature == b"signed"


async def test_a_gemini_stream_that_ends_at_once_gave_no_answer() -> None:
    wire = Wire(streamed(named=False))

    with pytest.raises(BusyError):
        await model_on(ModelProvider.GEMINI, wire).complete(request("gemini-4-hydrogen", answer=False), Heard())


async def test_a_turn_gemini_did_not_make_itself_is_written_out() -> None:
    wire = Wire((200, gemini_response({"text": "ok"})))
    said = Turn("assistant", "Let me look.", [ToolCall("call-1", "find_tasks", {"words": "x"})])

    await model_on(ModelProvider.GEMINI, wire).complete(request("gemini-3.8-flash", Turn("user", "Go"), said))

    assert wire.sent()["contents"][1] == {
        "role": "model",
        "parts": [{"text": "Let me look."}, {"functionCall": {"name": "find_tasks", "args": {"words": "x"}}}],
    }


async def test_why_gemini_stopped() -> None:
    blocked = {"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {"promptTokenCount": 80}}
    wire = Wire(
        (200, gemini_response({"text": "…"}, finish="SAFETY")),
        (200, blocked),
        (200, gemini_response({"text": '{"done": tr'}, finish="MAX_TOKENS")),
    )
    model = model_on(ModelProvider.GEMINI, wire)

    replies = [await model.complete(request("gemini-4-hydrogen")) for _ in range(3)]

    assert [reply.stop for reply in replies] == ["refused", "refused", "length"]
    assert replies[1].spent == Spent(tokens_in=80)
    assert replies[1].model == "gemini-4-hydrogen"  # the answer did not name one: the one that was asked


def gemini_error(code: int, status: str, reason: str | None = None) -> dict[str, Any]:
    details = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}] if reason else []
    return {"error": {"code": code, "message": "No.", "status": status, "details": details}}


@pytest.mark.parametrize(
    ("status", "name", "reason", "error"),
    [
        (400, "INVALID_ARGUMENT", "API_KEY_INVALID", KeyRejectedError),  # how Google answers a wrong key
        (403, "PERMISSION_DENIED", None, KeyRejectedError),
        (404, "NOT_FOUND", None, ModelUnavailableError),
        (400, "INVALID_ARGUMENT", None, BadRequestError),
        (429, "RESOURCE_EXHAUSTED", None, BusyError),
        (500, "INTERNAL", None, BusyError),
        (503, "UNAVAILABLE", None, BusyError),
    ],
)
async def test_what_gemini_refuses(status: int, name: str, reason: str | None, error: type[ModelError]) -> None:
    wire = Wire((status, gemini_error(status, name, reason)))

    with pytest.raises(error) as raised:
        await model_on(ModelProvider.GEMINI, wire).complete(request("gemini-4-hydrogen"))

    assert raised.value.provider is ModelProvider.GEMINI
    assert len(wire.requests) == 1
    assert "the-key" not in str(raised.value)


# Files


PDF = Seen("INV 204.pdf", "application/pdf", b"%PDF-1.4 the invoice")
PHOTO = Seen("receipt.jpg", "image/jpeg", b"\xff\xd8\xff the receipt")
LOOKED = Turn("user", "Note from Opsdesk: attached are the files you opened.", files=[PDF, PHOTO])


def b64(file: Seen) -> str:
    return base64.standard_b64encode(file.data).decode()


async def test_claude_is_shown_a_file_before_the_words_about_it() -> None:
    wire = Wire((200, claude_message({"type": "text", "text": '{"done": true}'})))
    model = model_on(ModelProvider.CLAUDE, wire)

    await model.complete(request("claude-sonnet-5-5", Turn("user", "Read the invoice."), LOOKED))

    assert wire.sent()["messages"][1] == {
        "role": "user",
        "content": [
            {
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": b64(PDF)},
                "title": "INV 204.pdf",
            },
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(PHOTO)}},
            {"type": "text", "text": "Note from Opsdesk: attached are the files you opened."},
        ],
    }


async def test_openai_is_shown_a_file_as_a_part_of_the_message() -> None:
    wire = Wire((200, openai_response(openai_message('{"done": true}'))))
    model = model_on(ModelProvider.OPENAI, wire)

    await model.complete(request("gpt-6.2-sol", Turn("user", "Read the invoice."), LOOKED))

    assert wire.sent()["input"][1] == {
        "role": "user",
        "content": [
            {"type": "input_file", "filename": "INV 204.pdf", "file_data": f"data:application/pdf;base64,{b64(PDF)}"},
            {"type": "input_image", "detail": "auto", "image_url": f"data:image/jpeg;base64,{b64(PHOTO)}"},
            {"type": "input_text", "text": "Note from Opsdesk: attached are the files you opened."},
        ],
    }


async def test_gemini_is_shown_a_file_as_bytes_of_its_type() -> None:
    wire = Wire((200, gemini_response({"text": '{"done": true}'})))
    model = model_on(ModelProvider.GEMINI, wire)

    await model.complete(request("gemini-4-hydrogen", Turn("user", "Read the invoice."), LOOKED))
    await model.close()

    # The SDK writes the bytes in the URL-safe alphabet and the type under its own name for it.
    def safe(file: Seen) -> str:
        return base64.urlsafe_b64encode(file.data).decode()

    assert wire.sent()["contents"][1] == {
        "role": "user",
        "parts": [
            {"inlineData": {"data": safe(PDF), "mime_type": "application/pdf"}},
            {"inlineData": {"data": safe(PHOTO), "mime_type": "image/jpeg"}},
            {"text": "Note from Opsdesk: attached are the files you opened."},
        ],
    }
