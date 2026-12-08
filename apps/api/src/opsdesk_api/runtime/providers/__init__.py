"""The adapters: one per provider, each behind ``chat.ChatModel``.

Each uses the provider's own SDK with its retries switched off. The router does the retrying, the same way
for all three, and writes every try down.
"""

from typing import Any

from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.runtime.chat import ChatModel


def make_model(
    provider: ModelProvider, key: str, *, timeout: float, base_url: str | None = None, http_client: Any = None
) -> ChatModel:
    """A client for the provider that calls it with this key. ``base_url``: a gateway in front of the
    provider, in place of its own address. ``http_client``: for tests, in place of the network."""
    # Imported here: a worker that only ever uses one provider does not load the other two SDKs.
    if provider is ModelProvider.CLAUDE:
        from .claude import ClaudeModel

        return ClaudeModel(key, timeout=timeout, base_url=base_url, http_client=http_client)
    if provider is ModelProvider.OPENAI:
        from .openai import OpenAIModel

        return OpenAIModel(key, timeout=timeout, base_url=base_url, http_client=http_client)
    from .gemini import GeminiModel

    return GeminiModel(key, timeout=timeout, base_url=base_url, http_client=http_client)
