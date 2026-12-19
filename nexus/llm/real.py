"""Real providers. Gemini (free tier) only, implemented with the stdlib (urllib).

The key is read from ~/.config/nexusjudge/env on every call, never from the project folder (nj-runner can read
the project folder; see DECISIONS.md), and never stored on the provider or put into os.environ. It travels only
in the `x-goog-api-key` header of the one request being sent: never in the URL, which ends up in error text.
Errors are built from the HTTP status and the response body, scrubbed of the key; headers are never logged.

Free tier only (DECISIONS.md, 2026-11-04): a project's tier can't be read with an API key, so the
client refuses to call unless the key file also says GEMINI_TIER=free (your attestation after checking AI
Studio's Projects page), and it only accepts models whose pricing-page row lists a free tier.

Limits (RPM/RPD/TPM) come from the caller (AI Studio shows them; the API doesn't) and are enforced by
nexus.llm.quota before every request. A daily-quota 429 stops the eval (QuotaExhausted); per-minute 429s and
5xx/connection errors are retried a bounded number of times with backoff.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import stat
import time
import urllib.error
import urllib.request
from dataclasses import asdict
from pathlib import Path

from nexus.judge import REPO
from nexus.llm import Completion, Message, Usage
from nexus.llm.quota import RateLimiter

KEY_FILE = Path.home() / ".config" / "nexusjudge" / "env"

# Free tier per https://aistudio.google.com/docs/pricing (read 2026-11-03): "Free of charge" input and output.
# -latest aliases and -preview models are excluded (they can change under a fixed name, which breaks
# record/replay); gemini-4-argon is "not available on the Free tier".
GEMINI_FREE_MODELS = ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
THINKING_LEVEL = "MEDIUM"
# The agent's max_tokens is the budget for the visible reply. Thinking counts against maxOutputTokens too, so
# the request asks for max_tokens plus this allowance.
THINKING_ALLOWANCE = 12_000
REQUEST_TIMEOUT_S = 300
MAX_ATTEMPTS = 5            # per call, for 5xx and connection errors (so at most 4 retries)
MAX_RATE_LIMIT_RETRIES = 3  # per call, for 429s that are not a daily quota
RETRY_STATUSES = frozenset({500, 502, 503, 504})
MAX_BACKOFF_S = 60.0
MAX_RETRY_DELAY_S = 90.0


def estimate_tokens(messages: list[Message]) -> int:
    """Input tokens of a request, for the TPM window: one token per char of the JSON messages, deliberately
    pessimistic. chars/2 was not: the M3b pilot measured 1.18-3.49 chars per token, the lowest on the longest
    transcripts (101,321 real tokens were estimated at 73,838)."""
    return len(json.dumps(messages))


class KeyFileError(RuntimeError):
    pass


class ProviderError(RuntimeError):
    """The provider failed in a way that is not a quota stop (bad request, auth, repeated 5xx, ...)."""


class TransportError(OSError):
    """No HTTP status: connection failure or timeout. The message carries only the reason."""


def load_key(var: str, path: Path | str | None = None) -> str:
    """VAR=value from the key file, after checking it is outside the repo, mode 0600 (no group/other
    bits), and owned by us."""
    path = Path(path or KEY_FILE).expanduser().resolve()
    if path.is_relative_to(REPO):
        raise KeyFileError(f"{path} is inside the project folder, which nj-runner can read")
    try:
        st = path.stat()
    except FileNotFoundError:
        raise KeyFileError(f"{path} does not exist") from None
    if st.st_mode & 0o077:
        raise KeyFileError(f"{path} has mode {stat.filemode(st.st_mode)}; it must be 0600")
    if st.st_uid != os.getuid():
        raise KeyFileError(f"{path} is not owned by uid {os.getuid()}")
    for line in path.read_text().splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name.strip() == var and value.strip():
            return value.strip().strip('"').strip("'")
    raise KeyFileError(f"{var} not set in {path}")


# --- HTTP ------------------------------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib follows 301/302/303 by default and copies the request headers, the key included, to the new
    location. The API never redirects a POST; treat any redirect as an error instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def urllib_transport(url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
    """POST body; -> (HTTP status, response body). Raises TransportError when there is no status."""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        # `from None`: the chained exception would carry the Request object (and its headers) in tracebacks.
        raise TransportError(f"{type(e).__name__}: {getattr(e, 'reason', e)}") from None


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "<key>") if key else text


def _error_summary(raw: bytes) -> str:
    try:
        err = json.loads(raw).get("error", {})
        return f"{err.get('status', '')} {err.get('message', '')}".strip()[:500] or raw[:300].decode(errors="replace")
    except (ValueError, AttributeError):
        return raw[:300].decode(errors="replace")


def classify_429(raw: bytes) -> tuple[str, float | None, str]:
    """-> (kind, retry delay in s or None, detail). kind is "daily" when a QuotaFailure violation names a
    per-day quota; otherwise "rate" (per-minute, or a 429 without quota details), which is retried."""
    detail, delay, daily = _error_summary(raw), None, False
    try:
        details = json.loads(raw).get("error", {}).get("details", []) or []
    except (ValueError, AttributeError):
        details = []
    ids = []
    for d in details:
        typ = str(d.get("@type", ""))
        if typ.endswith("google.rpc.RetryInfo"):
            m = re.fullmatch(r"\s*([\d.]+)s\s*", str(d.get("retryDelay", "")))
            delay = float(m.group(1)) if m else None
        elif typ.endswith("google.rpc.QuotaFailure"):
            for v in d.get("violations", []) or []:
                names = f"{v.get('quotaId', '')} {v.get('quotaMetric', '')}"
                ids.append(f"{v.get('quotaId', '')}={v.get('quotaValue', '?')}")
                daily = daily or bool(re.search(r"per[_ ]?day|daily", names, re.I))
    if ids:
        detail += " [" + ", ".join(ids) + "]"
    return ("daily" if daily else "rate"), delay, detail


# --- providers -------------------------------------------------------------------------------------------

class _KeyedProvider:
    name = model = key_var = ""

    def __init__(self, model: str | None = None, key_file: Path | str | None = None):
        self.model = model or self.model
        self.key_file = key_file

    def key(self) -> str:
        """The API key, read (and permission-checked) on demand; never stored in os.environ."""
        return load_key(self.key_var, self.key_file)



class GeminiProvider(_KeyedProvider):
    name, key_var = "gemini", "GEMINI_API_KEY"

    def __init__(self, model: str | None = None, key_file: Path | str | None = None, *, rpm: int | None = None,
                 rpd: int | None = None, tpm: int | None = None, rpd_reserve: int = 5,
                 ledger_dir: Path | str | None = None, transport=None, clock=time.time, sleep=time.sleep,
                 rng: random.Random | None = None):
        if model not in GEMINI_FREE_MODELS:
            raise ValueError(f"gemini model must be one of the free-tier models {GEMINI_FREE_MODELS}, got {model!r}")
        super().__init__(model, key_file)
        self.limits = dict(rpm=rpm, rpd=rpd, tpm=tpm, rpd_reserve=rpd_reserve)
        self.ledger_dir, self.transport = ledger_dir, transport
        self.clock, self.sleep, self.rng = clock, sleep, rng or random.Random()
        self._limiter: RateLimiter | None = None

    @property
    def params(self) -> dict:
        """Request settings that change the reply; part of the cache key (nexus/llm/cache.py)."""
        return {"api": "v1beta:generateContent", "thinking_level": THINKING_LEVEL,
                "thinking_allowance": THINKING_ALLOWANCE}

    # --- readiness: tier attestation and limits, checked before anything is sent ----------------------
    def tier(self) -> str:
        try:
            tier = load_key("GEMINI_TIER", self.key_file)
        except KeyFileError as e:
            raise KeyFileError(f"refusing to call Gemini: {e}. Check on AI Studio's Projects page that the "
                               "project is on the Free tier with no billing account, then add GEMINI_TIER=free "
                               "to the key file") from None
        if tier.lower() != "free":
            raise KeyFileError(f"refusing to call Gemini: GEMINI_TIER={tier!r}; this project uses the free tier only")
        return tier

    def limiter(self) -> RateLimiter:
        if self._limiter is None:
            if self.limits["rpm"] is None or self.limits["rpd"] is None:
                raise ValueError("gemini needs the project's RPM and RPD (--rpm/--rpd, from AI Studio's rate-limit "
                                 "page) before it can send a request")
            self._limiter = RateLimiter(self.name, self.model, ledger_dir=self.ledger_dir, clock=self.clock,
                                        sleep=self.sleep, **self.limits)
        return self._limiter

    def check_ready(self) -> str:
        """Validate key, tier attestation and limits without sending anything; -> a line to log."""
        self.key()
        self.tier()
        lim = self.limiter()
        path = Path(self.key_file or KEY_FILE).expanduser()
        mtime = time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
        sent, exhausted = lim.used_today()
        return (f"gemini/{self.model}, tier attestation GEMINI_TIER=free (key file modified {mtime}), "
                f"rpm={lim.rpm} rpd={lim.rpd} tpm={lim.tpm} reserve={lim.reserve}; "
                f"sent today (Pacific): {sent}{' (daily quota exhausted)' if exhausted else ''}")

    # --- one call ---------------------------------------------------------------------------------------
    def body(self, messages: list[Message], max_tokens: int, seed: int) -> dict:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        b = {"contents": contents,
             "generationConfig": {"maxOutputTokens": max_tokens + THINKING_ALLOWANCE, "seed": seed,
                                  "thinkingConfig": {"thinkingLevel": THINKING_LEVEL}}}
        if system:
            b["systemInstruction"] = {"parts": [{"text": system}]}
        return b

    @staticmethod
    def parse(raw: bytes) -> Completion:
        try:
            d = json.loads(raw)
        except ValueError:
            raise ProviderError(f"gemini returned a body that is not JSON: {raw[:200]!r}") from None
        cands = d.get("candidates") or []
        if cands:
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            finish = str(cands[0].get("finishReason", ""))
        else:  # the prompt itself was blocked
            text, finish = "", "BLOCKED:" + str((d.get("promptFeedback") or {}).get("blockReason", "NO_CANDIDATES"))
        um = d.get("usageMetadata") or {}
        usage = Usage(input_tokens=int(um.get("promptTokenCount", 0)),
                      output_tokens=int(um.get("candidatesTokenCount", 0)),
                      cached_input_tokens=int(um.get("cachedContentTokenCount", 0)),
                      thinking_tokens=int(um.get("thoughtsTokenCount", 0)))
        return Completion(text=text, usage=usage, finish_reason=finish)

    def _backoff(self, failures: int) -> float:
        return min(MAX_BACKOFF_S, 2.0 * 2 ** (failures - 1) + self.rng.random())

    def complete(self, messages: list[Message], max_tokens: int, *, seed: int = 0) -> Completion:
        self.tier()                      # refuse before anything is sent
        limiter = self.limiter()
        url = GEMINI_URL.format(model=self.model)
        data = json.dumps(self.body(messages, max_tokens, seed), sort_keys=True).encode()
        body_sha = hashlib.sha256(data).hexdigest()[:16]
        est_tokens = estimate_tokens(messages)
        transport = self.transport or urllib_transport
        failures = rate_retries = 0
        while True:
            limiter.acquire(est_tokens)  # may sleep (RPM/TPM) or raise QuotaExhausted (RPD)
            key = self.key()
            try:
                status, raw = transport(url, {"x-goog-api-key": key, "content-type": "application/json"}, data,
                                        REQUEST_TIMEOUT_S)
            except TransportError as e:
                limiter.record(status=None, request_key=body_sha, note=_scrub(str(e), key))
                failures += 1
                if failures >= MAX_ATTEMPTS:
                    raise ProviderError(f"gemini: no response after {failures} attempts: {_scrub(str(e), key)}") from None
                self.sleep(self._backoff(failures))
                continue
            if status == 200:
                c = self.parse(raw)
                limiter.record(status=200, request_key=body_sha, usage=asdict(c.usage), note=c.finish_reason)
                return c
            summary = _scrub(_error_summary(raw), key)
            limiter.record(status=status, request_key=body_sha, note=summary)
            if status == 429:
                kind, delay, detail = classify_429(raw)
                detail = _scrub(detail, key)
                if kind == "daily":
                    limiter.mark_exhausted(detail)  # raises QuotaExhausted
                rate_retries += 1
                if rate_retries > MAX_RATE_LIMIT_RETRIES:
                    raise ProviderError(f"gemini: still rate-limited (429) after {MAX_RATE_LIMIT_RETRIES} retries: "
                                        f"{detail}. Completed runs are journaled; wait, then rerun with --resume.")
                self.sleep(min(MAX_RETRY_DELAY_S, delay if delay is not None else self._backoff(rate_retries)))
                continue
            if status in RETRY_STATUSES:
                failures += 1
                if failures >= MAX_ATTEMPTS:
                    raise ProviderError(f"gemini HTTP {status} after {failures} attempts: {summary}")
                self.sleep(self._backoff(failures))
                continue
            raise ProviderError(f"gemini HTTP {status}: {summary}")
