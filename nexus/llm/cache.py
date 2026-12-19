"""Record/replay cache: runs/llm_cache/<sha256 of the request>.json.

The request is the provider, model, messages, max_tokens and seed, as canonical JSON, plus the provider's
request settings (`params`: generation config, thinking level, API path) when it has any. `params` is left
out when empty, so every fake key is byte-identical to the keys recorded before M3b. In replay mode a miss is
an error and the inner provider is never called, so an eval re-run is offline and exact.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from nexus.judge import REPO
from nexus.llm import Completion, Message, Provider, Usage

DEFAULT_CACHE_DIR = REPO / "runs" / "llm_cache"
MODES = ("record", "replay")


class CacheMiss(RuntimeError):
    pass


def request_key(request: dict) -> str:
    return hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class CachingProvider:
    def __init__(self, inner: Provider, *, cache_dir: Path | str | None = None, mode: str = "record"):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.inner, self.mode = inner, mode
        self.name, self.model = inner.name, inner.model
        self.dir = Path(cache_dir or DEFAULT_CACHE_DIR)
        self.hits = self.misses = 0

    def complete(self, messages: list[Message], max_tokens: int, *, seed: int = 0) -> Completion:
        request = {"provider": self.name, "model": self.model, "messages": messages,
                   "max_tokens": max_tokens, "seed": seed}
        if params := getattr(self.inner, "params", None):
            request["params"] = params
        path = self.dir / f"{request_key(request)}.json"
        if path.is_file():
            self.hits += 1
            r = json.loads(path.read_text())["response"]
            return Completion(text=r["text"], usage=Usage(**r["usage"]), cached=True,
                              finish_reason=r.get("finish_reason", ""))
        if self.mode == "replay":
            raise CacheMiss(f"replay: no cached response for request {path.name} ({self.name}/{self.model})")
        self.misses += 1
        c = self.inner.complete(messages, max_tokens, seed=seed)
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        response = {"text": c.text, "usage": asdict(c.usage)}
        if c.finish_reason:
            response["finish_reason"] = c.finish_reason
        tmp.write_text(json.dumps({"request": request, "response": response}, indent=1))
        tmp.replace(path)
        return c
