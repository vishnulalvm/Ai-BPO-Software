"""Claude, through Anthropic's Messages API.

What this adapter knows about the current models (Claude Sonnet 5.5, Claude Haiku 5.5):

- Thinking is on and is not configured here; ``output_config.effort`` says how much of it a step is worth.
- A tool call cannot be forced (``tool_choice`` stays "auto"). The final answer is held to its schema with
  ``output_config.format`` instead.
- Sampling settings (temperature and the like) are refused, so none is sent.
- An assistant turn goes back exactly as it came: its thinking blocks are signed for the conversation they
  were made in.
- Streamed, the same request gives the same message: the SDK puts it together from the events.
"""

import base64
from typing import Any

import anthropic

from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.runtime.chat import (
    BadRequestError,
    BusyError,
    ChatReply,
    ChatRequest,
    Hear,
    KeyRejectedError,
    ModelError,
    ModelUnavailableError,
    Seen,
    Stop,
    ToolCall,
    Turn,
)
from opsdesk_api.runtime.registry import Spent

PROVIDER = ModelProvider.CLAUDE
STOPS: dict[str | None, Stop] = {"tool_use": "tools", "max_tokens": "length", "refusal": "refused"}
# An error that arrives inside a stream has no HTTP status of its own (the response began with 200): its
# type says what happened.
STREAM_BUSY = frozenset({"overloaded_error", "api_error", "rate_limit_error", "timeout_error"})
STREAM_KEY = frozenset({"authentication_error", "permission_error", "billing_error"})


def _retry_after(error: anthropic.APIStatusError) -> float | None:
    try:
        return float(error.response.headers.get("retry-after", ""))
    except ValueError:
        return None


def _file(file: Seen) -> dict[str, Any]:
    source = {"type": "base64", "media_type": file.media_type, "data": base64.standard_b64encode(file.data).decode()}
    if file.media_type == "application/pdf":
        return {"type": "document", "source": source, "title": file.name}
    return {"type": "image", "source": source}


def _message(turn: Turn) -> dict[str, Any]:
    if turn.role == "tools":
        return {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": result.call.id,
                    "content": result.text,
                    "is_error": result.failed,
                }
                for result in turn.results
            ],
        }
    if turn.role == "user":
        if not turn.files:
            return {"role": "user", "content": turn.text}
        # Files first, then the words about them.
        return {"role": "user", "content": [*map(_file, turn.files), {"type": "text", "text": turn.text}]}
    if turn.native is not None:
        return {"role": "assistant", "content": turn.native}
    blocks: list[dict[str, Any]] = [{"type": "text", "text": turn.text}] if turn.text else []
    blocks += [{"type": "tool_use", "id": call.id, "name": call.name, "input": call.args} for call in turn.calls]
    return {"role": "assistant", "content": blocks}


class ClaudeModel:
    def __init__(self, key: str, *, timeout: float, base_url: str | None = None, http_client: Any = None) -> None:
        self.client = anthropic.AsyncAnthropic(
            api_key=key, timeout=timeout, max_retries=0, base_url=base_url, http_client=http_client
        )

    async def close(self) -> None:
        await self.client.close()

    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        output: dict[str, Any] = {"effort": request.effort}
        if request.answer is not None:
            output["format"] = {"type": "json_schema", "schema": request.answer}
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": request.system,
            "messages": [_message(turn) for turn in request.turns],
            "output_config": output,
            # The instructions and the tools are the same for every call of a step, and a step that uses
            # tools calls several times: from the second call on they are read from the cache.
            "cache_control": {"type": "ephemeral"},
        }
        if request.tools:
            params["tools"] = [
                {"name": tool.name, "description": tool.description, "input_schema": tool.schema, "strict": True}
                for tool in request.tools
            ]
        request_id: str | None
        try:
            if hear is None:
                message: anthropic.types.Message = await self.client.messages.create(**params)
                request_id = getattr(message, "_request_id", None)
            else:
                async with self.client.messages.stream(**params) as stream:
                    async for text in stream.text_stream:
                        hear(text)
                    message = await stream.get_final_message()
                    request_id = stream.request_id
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
            raise KeyRejectedError(PROVIDER, str(error)) from error
        except anthropic.NotFoundError as error:
            raise ModelUnavailableError(PROVIDER, str(error)) from error
        except anthropic.RateLimitError as error:
            raise BusyError(PROVIDER, str(error), _retry_after(error)) from error
        except anthropic.APIStatusError as error:
            raise self._status_error(error) from error
        except anthropic.APIConnectionError as error:  # a timeout is one of these
            raise BusyError(PROVIDER, str(error) or type(error).__name__) from error

        calls = [
            ToolCall(block.id, block.name, dict(block.input)) for block in message.content if block.type == "tool_use"
        ]
        usage = message.usage
        return ChatReply(
            text="".join(block.text for block in message.content if block.type == "text"),
            calls=calls,
            stop=STOPS.get(message.stop_reason, "end"),
            spent=Spent(
                tokens_in=usage.input_tokens,
                tokens_out=usage.output_tokens,
                cache_read=usage.cache_read_input_tokens or 0,
                cache_write=usage.cache_creation_input_tokens or 0,
            ),
            model=message.model,
            request_id=request_id,
            native=message.content,
        )

    @staticmethod
    def _status_error(error: anthropic.APIStatusError) -> ModelError:
        if error.status_code < 400:
            inner = error.body.get("error") if isinstance(error.body, dict) else None
            kind = inner.get("type") if isinstance(inner, dict) else None
            if kind in STREAM_KEY:
                return KeyRejectedError(PROVIDER, str(error))
            if kind in STREAM_BUSY or kind is None:  # an error nobody named: the stream broke
                return BusyError(PROVIDER, str(error))
            return BadRequestError(PROVIDER, str(error))
        if error.status_code == 402:  # the account cannot pay
            return KeyRejectedError(PROVIDER, str(error))
        if error.status_code in (408, 409) or error.status_code >= 500:  # 529: overloaded
            return BusyError(PROVIDER, str(error), _retry_after(error))
        return BadRequestError(PROVIDER, str(error))
