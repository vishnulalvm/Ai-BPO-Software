"""Gemini, through Google's Gen AI SDK (``generate_content``).

- The SDK would run tool calls by itself; that is switched off, because the runtime decides which calls are
  allowed.
- Gemini gives a tool call no id of its own on this API, so the adapter numbers the calls. An answer goes
  back by the tool's name.
- A model turn goes back exactly as it came: it carries the signatures of the model's thinking.
"""

from typing import Any

import httpx2
from google import genai
from google.genai import errors, types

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

PROVIDER = ModelProvider.GEMINI
# Finish reasons that mean the model, or a filter in front of it, would not answer.
DECLINED = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR"})


def _content(turn: Turn) -> types.Content:
    if turn.role == "tools":
        return types.Content(
            role="user",
            parts=[
                types.Part.from_function_response(
                    name=result.call.name, response={"error" if result.failed else "result": result.text}
                )
                for result in turn.results
            ],
        )
    if turn.role == "user":
        return types.Content(role="user", parts=[types.Part(text=turn.text)])
    if turn.native is not None:
        native: types.Content = turn.native
        return native
    parts = [types.Part(text=turn.text)] if turn.text else []
    parts += [types.Part(function_call=types.FunctionCall(name=call.name, args=call.args)) for call in turn.calls]
    return types.Content(role="model", parts=parts)


class GeminiModel:
    def __init__(self, key: str, *, timeout: float, base_url: str | None = None, http_client: Any = None) -> None:
        options = types.HttpOptions(timeout=int(timeout * 1000), base_url=base_url, httpx_async_client=http_client)
        self.client = genai.Client(api_key=key, http_options=options)

    async def close(self) -> None:
        await self.client.aio.aclose()

    async def complete(self, request: ChatRequest) -> ChatReply:
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            max_output_tokens=request.max_tokens,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        if request.tools:
            config.tools = [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=tool.name, description=tool.description, parameters_json_schema=tool.schema
                        )
                        for tool in request.tools
                    ]
                )
            ]
        if request.answer is not None:
            config.response_mime_type = "application/json"
            config.response_json_schema = request.answer
        try:
            response = await self.client.aio.models.generate_content(
                model=request.model, contents=[_content(turn) for turn in request.turns], config=config
            )
        except errors.APIError as error:
            raise self._api_error(error) from error
        except httpx2.TransportError as error:  # no connection, or no answer in time
            raise BusyError(PROVIDER, str(error) or type(error).__name__) from error

        candidate = response.candidates[0] if response.candidates else None
        parts = (candidate.content.parts if candidate and candidate.content else None) or []
        calls = [
            ToolCall(f"call-{number}", part.function_call.name or "", dict(part.function_call.args or {}))
            for number, part in enumerate(parts, start=1)
            if part.function_call is not None
        ]
        finish = candidate.finish_reason.name if candidate and candidate.finish_reason else None
        stop: Stop = "end"
        if candidate is None or finish in DECLINED:
            stop = "refused"  # with no candidate at all, the prompt itself was blocked
        elif finish == "MAX_TOKENS":
            stop = "length"
        elif calls:
            stop = "tools"
        usage = response.usage_metadata
        cached = (usage.cached_content_token_count if usage else 0) or 0
        return ChatReply(
            text="".join(part.text for part in parts if part.text and not part.thought),
            calls=calls,
            stop=stop,
            spent=Spent(
                tokens_in=max(((usage.prompt_token_count if usage else 0) or 0) - cached, 0),
                # Thinking is billed as output and counted apart from the answer.
                tokens_out=((usage.candidates_token_count if usage else 0) or 0)
                + ((usage.thoughts_token_count if usage else 0) or 0),
                cache_read=cached,
            ),
            model=response.model_version or request.model,
            request_id=response.response_id,
            native=candidate.content if candidate else None,
        )

    @staticmethod
    def _api_error(error: errors.APIError) -> ModelError:
        detail = str(error)
        # Google answers a wrong key with 400 and this reason, not with 401.
        if error.code in (401, 403) or "API_KEY_INVALID" in detail:
            return KeyRejectedError(PROVIDER, detail)
        if error.code == 404:
            return ModelUnavailableError(PROVIDER, detail)
        if error.code in (408, 429) or error.code >= 500:
            return BusyError(PROVIDER, detail)
        return BadRequestError(PROVIDER, detail)
