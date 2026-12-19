"""LLM providers behind one interface: complete(messages, max_tokens) -> Completion (text + token usage).

Everything a provider returns is untrusted data: the agent parses it as JSON and never executes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

Message = dict  # {"role": "system" | "user" | "assistant", "content": str}


@dataclass(frozen=True)
class Usage:
    """Token counts as the API reports them. output_tokens is the visible reply; thinking_tokens are billed and
    rate-limited like output but never shown. cached_input_tokens is the part of input_tokens served from the
    provider's prompt cache. The last two default to 0, so cache files written before M3b still load."""
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    thinking_tokens: int = 0


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage
    cached: bool = False
    finish_reason: str = ""  # provider's stop reason (e.g. STOP, MAX_TOKENS, SAFETY); "" for the fake


class Provider(Protocol):
    name: str
    model: str

    def complete(self, messages: list[Message], max_tokens: int, *, seed: int = 0) -> Completion:
        """seed separates repeated runs of the same prompt (sampling seed, and part of the cache key)."""
        ...


def get_provider(name: str, *, cache_dir=None, mode: str = "record", **options) -> Provider:
    """fake | gemini, wrapped in the record/replay cache unless mode == 'off'. options go to the real
    provider (model, rpm, rpd, ...); the fake takes none."""
    from nexus.llm.cache import CachingProvider
    from nexus.llm.fake import FakeProvider, heuristic_responder
    from nexus.llm.real import GeminiProvider

    if name == "fake":
        if options:
            raise ValueError(f"the fake provider takes no options: {sorted(options)}")
        inner = FakeProvider(heuristic_responder)
    else:
        inner = {"gemini": GeminiProvider}[name](**options)
    return inner if mode == "off" else CachingProvider(inner, cache_dir=cache_dir, mode=mode)
