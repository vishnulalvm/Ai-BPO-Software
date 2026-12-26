"""OpenAI, through the Responses API (its current models need it for tool calls).

Nothing is stored at OpenAI (``store=False``). The model's reasoning therefore comes back encrypted and is
sent again with the next call of the same step, as OpenAI asks for conversations it does not keep.
"""

import base64
import json
from typing import Any

import openai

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

PROVIDER = ModelProvider.OPENAI
# Why a response that began could not be finished, when trying again can help.
PASSING = frozenset({"server_error", "rate_limit_exceeded", "vector_store_timeout"})


def _retry_after(error: openai.APIStatusError) -> float | None:
    try:
        return float(error.response.headers.get("retry-after", ""))
    except ValueError:
        return None


def _file(file: Seen) -> dict[str, Any]:
    data = f"data:{file.media_type};base64,{base64.standard_b64encode(file.data).decode()}"
    if file.media_type == "application/pdf":
        return {"type": "input_file", "filename": file.name, "file_data": data}
    return {"type": "input_image", "detail": "auto", "image_url": data}


def _items(turn: Turn) -> list[Any]:
    if turn.role == "tools":
        return [
            {"type": "function_call_output", "call_id": result.call.id, "output": result.text}
            for result in turn.results
        ]
    if turn.role == "user":
        if not turn.files:
            return [{"role": "user", "content": turn.text}]
        return [{"role": "user", "content": [*map(_file, turn.files), {"type": "input_text", "text": turn.text}]}]
    if turn.native is not None:
        return list(turn.native)
    items: list[Any] = [{"role": "assistant", "content": turn.text}] if turn.text else []
    items += [
        {"type": "function_call", "call_id": call.id, "name": call.name, "arguments": json.dumps(call.args)}
        for call in turn.calls
    ]
    return items


def _arguments(text: str | None) -> dict[str, Any]:
    """What a tool is called with. An answer that was cut off ends in the middle of it: such a call is not
    run (``chat.cut_off``), and it must not break the answer either."""
    try:
        found = json.loads(text or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


class OpenAIModel:
    def __init__(self, key: str, *, timeout: float, base_url: str | None = None, http_client: Any = None) -> None:
        self.client = openai.AsyncOpenAI(
            api_key=key, timeout=timeout, max_retries=0, base_url=base_url, http_client=http_client
        )

    async def close(self) -> None:
        await self.client.close()

    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        extra: dict[str, Any] = {}
        if request.tools:
            extra["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.schema,
                    "strict": tool.strict,
                }
                for tool in request.tools
            ]
        if request.answer is not None:
            extra["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": request.answer_name,
                    "schema": request.answer,
                    "strict": True,
                }
            }
        params: dict[str, Any] = {
            "model": request.model,
            "instructions": request.system,
            "input": [item for turn in request.turns for item in _items(turn)],
            "max_output_tokens": request.max_tokens,
            "store": False,
            "include": ["reasoning.encrypted_content"],
            **extra,
        }
        request_id: str | None
        try:
            if hear is None:
                response = await self.client.responses.create(**params)
                request_id = getattr(response, "_request_id", None)
            else:
                response, request_id = await self._streamed(params, hear)
        except (openai.AuthenticationError, openai.PermissionDeniedError) as error:
            raise KeyRejectedError(PROVIDER, str(error)) from error
        except openai.NotFoundError as error:
            raise ModelUnavailableError(PROVIDER, str(error)) from error
        except openai.RateLimitError as error:
            if error.code == "insufficient_quota":  # the account is out of credit: waiting does not help
                raise KeyRejectedError(PROVIDER, str(error)) from error
            raise BusyError(PROVIDER, str(error), _retry_after(error)) from error
        except openai.APIStatusError as error:
            raise self._status_error(error) from error
        except openai.APIConnectionError as error:  # a timeout is one of these
            raise BusyError(PROVIDER, str(error) or type(error).__name__) from error

        text: list[str] = []
        calls: list[ToolCall] = []
        refused = False
        for item in response.output:
            if item.type == "function_call":
                calls.append(ToolCall(item.call_id, item.name, _arguments(item.arguments)))
            elif item.type == "message":
                for part in item.content:
                    if part.type == "output_text":
                        text.append(part.text)
                    elif part.type == "refusal":
                        refused = True
        reason = response.incomplete_details.reason if response.incomplete_details else None
        stop: Stop = "end"
        if refused or reason == "content_filter":
            stop = "refused"
        elif reason == "max_output_tokens":
            stop = "length"
        elif calls:
            stop = "tools"
        usage = response.usage
        cached = (usage.input_tokens_details.cached_tokens if usage and usage.input_tokens_details else 0) or 0
        return ChatReply(
            text="".join(text),
            calls=calls,
            stop=stop,
            spent=Spent(
                tokens_in=max((usage.input_tokens if usage else 0) - cached, 0),
                tokens_out=usage.output_tokens if usage else 0,
                cache_read=cached,
            ),
            model=response.model,
            request_id=request_id,
            native=response.output,
        )

    async def _streamed(self, params: dict[str, Any], hear: Hear) -> tuple[Any, str | None]:
        """The same response, read as a stream: its text is passed on as it comes, and the event that ends
        the stream carries the whole response."""
        final: Any = None
        async with await self.client.responses.create(**params, stream=True) as stream:
            async for event in stream:
                if event.type == "response.output_text.delta":
                    hear(event.delta)
                elif event.type in ("response.completed", "response.incomplete"):
                    final = event.response
                elif event.type == "response.failed":
                    problem = event.response.error
                    detail = f"{problem.code}: {problem.message}" if problem else "the response failed"
                    if problem is None or problem.code in PASSING:
                        raise BusyError(PROVIDER, detail)
                    raise BadRequestError(PROVIDER, detail)
                elif event.type == "error":
                    raise BusyError(PROVIDER, f"{event.code}: {event.message}")
            request_id: str | None = stream.response.headers.get("x-request-id")
        if final is None:
            raise BusyError(PROVIDER, "the stream ended before the response was complete")
        return final, request_id

    @staticmethod
    def _status_error(error: openai.APIStatusError) -> ModelError:
        if error.status_code == 402:
            return KeyRejectedError(PROVIDER, str(error))
        if error.status_code in (408, 409) or error.status_code >= 500:
            return BusyError(PROVIDER, str(error), _retry_after(error))
        return BadRequestError(PROVIDER, str(error))
