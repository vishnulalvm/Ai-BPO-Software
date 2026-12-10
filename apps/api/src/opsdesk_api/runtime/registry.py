"""Which model does which kind of work, and what it costs.

Model ids are data, not code: a deployment replaces any of them with ``OPSDESK_AI_MODELS``
(``{"claude.standard": "..."}``). Prices are the providers' list prices in US dollars per million tokens,
read from their price lists on 2026-12-08. Check them when a model id changes: a model without a price
here is used all the same, and its calls are recorded without a cost. A price that changes on a known day
goes into ``LATER`` with that day, so a call is priced as its own day was.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum

from opsdesk_api.modules.agents.enums import ModelProvider


class Tier(StrEnum):
    """A kind of work, by how much thinking it needs."""

    FAST = "fast"  # short decisions: which branch a condition takes
    STANDARD = "standard"  # the work itself: actions and messages


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float


def _claude(input_: float, output: float, cache_read: float | None = None) -> Price:
    # Writing to the five-minute cache costs 1.25 times the input price. Reading costs a tenth of it,
    # unless the price list names a lower price.
    return Price(input_, output, cache_read if cache_read is not None else input_ / 10, input_ * 1.25)


def _other(input_: float, output: float, cached: float) -> Price:
    # OpenAI and Gemini cache by themselves and do not bill for the write.
    return Price(input_, output, cached, input_)


PRICES: Mapping[str, Price] = {
    # Up to 100,000 tokens of prompt, which is far above what a step sends.
    "claude-haiku-5-5": _claude(0.10, 0.50),
    "claude-sonnet-5-5": _claude(2.00, 10.00, 0.10),
    "claude-sonnet-5": _claude(2.00, 10.00),
    "gpt-6-luna": _other(0.10, 0.50, 0.01),
    "gpt-6.1-terra": _other(1.00, 5.00, 0.05),
    "gpt-6.2-sol": _other(2.00, 10.00, 0.10),
    "gemini-3.5-flash-lite": _other(0.30, 2.50, 0.03),
    "gemini-3.8-flash": _other(0.75, 3.75, 0.075),
    "gemini-4-hydrogen": _other(1.50, 7.50, 0.075),
}

# Prices that take the place of the ones above from a day on (UTC), earliest first.
LATER: Mapping[str, Sequence[tuple[date, Price]]] = {
    "gemini-3.8-flash": [(date(2027, 1, 1), _other(1.50, 7.50, 0.15))],
}


def price_of(model: str, on: date) -> Price | None:
    """What the model cost on that day. None: it has no price here."""
    price = PRICES.get(model)
    for since, later in LATER.get(model, ()):
        if on >= since:
            price = later
    return price


MODELS: Mapping[ModelProvider, Mapping[Tier, str]] = {
    ModelProvider.CLAUDE: {Tier.FAST: "claude-haiku-5-5", Tier.STANDARD: "claude-sonnet-5-5"},
    ModelProvider.OPENAI: {Tier.FAST: "gpt-6-luna", Tier.STANDARD: "gpt-6.2-sol"},
    ModelProvider.GEMINI: {Tier.FAST: "gemini-3.5-flash-lite", Tier.STANDARD: "gemini-4-hydrogen"},
}

# The model that is tried when the first choice is overloaded, not open to the account, or declines to answer.
FALLBACKS: Mapping[str, str] = {
    "claude-haiku-5-5": "claude-sonnet-5-5",
    "claude-sonnet-5-5": "claude-sonnet-5",
    "gpt-6-luna": "gpt-6.1-terra",
    "gpt-6.2-sol": "gpt-6.1-terra",
    "gemini-3.5-flash-lite": "gemini-3.8-flash",
    "gemini-4-hydrogen": "gemini-3.8-flash",
}


@dataclass(frozen=True)
class Spent:
    """Tokens as the provider bills them. ``tokens_in`` is the input that was not read from its cache nor
    written to it; ``tokens_out`` includes the model's thinking."""

    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def __add__(self, other: "Spent") -> "Spent":
        return Spent(
            self.tokens_in + other.tokens_in,
            self.tokens_out + other.tokens_out,
            self.cache_read + other.cache_read,
            self.cache_write + other.cache_write,
        )

    @property
    def all_in(self) -> int:
        return self.tokens_in + self.cache_read + self.cache_write


class Registry:
    def __init__(self, replaced: Mapping[str, str] | None = None) -> None:
        models = {provider: dict(tiers) for provider, tiers in MODELS.items()}
        for name, model in (replaced or {}).items():
            provider, _, tier = name.partition(".")
            try:
                models[ModelProvider(provider)][Tier(tier)] = model
            except ValueError:
                raise ValueError(
                    f'OPSDESK_AI_MODELS: "{name}" is not a provider and a kind of work. '
                    'Use names such as "claude.standard" or "openai.fast".'
                ) from None
        self._models = models

    def candidates(self, provider: ModelProvider, tier: Tier) -> list[str]:
        """The models to try for this kind of work, first choice first."""
        first = self._models[provider][tier]
        fallback = FALLBACKS.get(first)
        return [first, fallback] if fallback else [first]

    @staticmethod
    def cost_micros(model: str, spent: Spent, at: datetime | None = None) -> int | None:
        """What a call made at ``at`` (now, when not given) cost in millionths of a US dollar. None: this
        model has no price here."""
        price = price_of(model, (at or datetime.now(UTC)).astimezone(UTC).date())
        if price is None:
            return None
        return round(
            spent.tokens_in * price.input
            + spent.tokens_out * price.output
            + spent.cache_read * price.cache_read
            + spent.cache_write * price.cache_write
        )
