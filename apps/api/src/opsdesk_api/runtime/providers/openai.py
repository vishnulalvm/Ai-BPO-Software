"""OpenAI, through the Responses API (its current models need it for tool calls).

Nothing is stored at OpenAI (``store=False``). The model's reasoning therefore comes back encrypted and is
sent again with the next call of the same step, as OpenAI asks for conversations it does not keep.
"""

import json
from typing import Any

import openai

from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.runtime.chat import (
    BadRequestError,
    BusyError,
    ChatReply,
    ChatRequest,
    KeyRejectedError,
    ModelError,
    ModelUnavailableError,
    Stop,
    ToolCall,
    Turn,
)
from opsdesk_api.runtime.registry import Spent

PROVIDER = ModelProvider.OPENAI


def _retry_after(error: openai.APIStatusError) -> float | None:
    try:
        return float(error.response.headers.get("retry-after", ""))
    except ValueError:
        return None


def _items(turn: Turn) -> list[Any]:
    if turn.role == "tools":
        return [
            {"type": "function_call_output", "call_id": result.call.id, "output": result.text}
            for result in turn.results
        ]
    if turn.role == "user":
        return [{"role": "user", "content": turn.text}]
    if turn.native is not None:
        return list(turn.native)
    items: list[Any] = [{"role": "assistant", "content": turn.text}] if turn.text else []
    items += [
        {"type": "function_call", "call_id": call.id, "name": call.name, "arguments": json.dumps(call.args)}
        for call in turn.calls
    ]
    return items


class OpenAIModel:
    def __init__(self, key: str, *, timeout: float, base_url: str | None = None, http_client: Any = None) -> None:
        self.client = openai.AsyncOpenAI(
            api_key=key, timeout=timeout, max_retries=0, base_url=base_url, http_client=http_client
        )

    async def close(self) -> None:
        await self.client.close()

    async def complete(self, request: ChatRequest) -> ChatReply:
        extra: dict[str, Any] = {}
        if request.tools:
            extra["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.schema,
                    "strict": True,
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
        try:
            response = await self.client.responses.create(
                model=request.model,
                instructions=request.system,
                input=[item for turn in request.turns for item in _items(turn)],
                max_output_tokens=request.max_tokens,
                store=False,
                include=["reasoning.encrypted_content"],
                **extra,
            )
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
                calls.append(ToolCall(item.call_id, item.name, json.loads(item.arguments or "{}")))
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
            request_id=getattr(response, "_request_id", None),
            native=response.output,
        )

    @staticmethod
    def _status_error(error: openai.APIStatusError) -> ModelError:
        if error.status_code == 402:
            return KeyRejectedError(PROVIDER, str(error))
        if error.status_code in (408, 409) or error.status_code >= 500:
            return BusyError(PROVIDER, str(error), _retry_after(error))
        return BadRequestError(PROVIDER, str(error))
