"""The real Gemini client against a fake HTTP layer: request shape, parsing, rate limits, quota stops, retries,
guards, and the cache key. No test here (or anywhere in the suite) touches the network: conftest blocks it.

The 429 bodies below follow Google's google.rpc error-details model (QuotaFailure, RetryInfo). They are
synthetic: the free docs pages show no real quota-429 body, so the per-day name match in classify_429 is an
assumption until a real one is seen (it is recorded in the quota ledger when it happens).
"""

import json
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

from nexus.llm import Usage
from nexus.llm.cache import CachingProvider, request_key
from nexus.llm.quota import PACIFIC, QuotaExhausted, RateLimiter
from nexus.llm.real import (GEMINI_URL, MAX_ATTEMPTS, MAX_RATE_LIMIT_RETRIES, THINKING_ALLOWANCE, GeminiProvider,
                            KeyFileError, ProviderError, TransportError, _NoRedirect, classify_429)
from tests.conftest import NetworkBlocked

KEY = "sk-gemini-SENTINEL-4b1d9e"
MODEL = "gemini-3.5-flash-lite"
MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "find a bug"},
        {"role": "assistant", "content": "{}"}, {"role": "user", "content": "again"}]
START = datetime(2026, 11, 5, 12, 0, tzinfo=PACIFIC).timestamp()


class Clock:
    def __init__(self, t=START):
        self.t, self.slept = t, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class Transport:
    """Plays a script of (status, body) or exceptions; records every request."""

    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "body": json.loads(body), "timeout": timeout})
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        status, payload = item
        return status, payload if isinstance(payload, bytes) else json.dumps(payload).encode()


def ok(text="{\"inputs\": []}", *, prompt=120, out=30, thoughts=200, cached=0, finish="STOP"):
    return 200, {"candidates": [{"content": {"role": "model", "parts": [
        {"text": "secret reasoning", "thought": True}, {"text": text}]}, "finishReason": finish}],
        "usageMetadata": {"promptTokenCount": prompt, "candidatesTokenCount": out, "thoughtsTokenCount": thoughts,
                          "cachedContentTokenCount": cached, "totalTokenCount": prompt + out + thoughts}}


def quota_429(quota_id, delay="7s"):
    return 429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded.", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
             "quotaId": quota_id, "quotaValue": "20"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}}


DAILY = quota_429("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "3600s")
MINUTE = quota_429("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "7s")
BARE_429 = (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Resource has been exhausted"}})


@pytest.fixture
def key_file(tmp_path):
    f = tmp_path / "env"
    f.write_text(f"GEMINI_API_KEY={KEY}\nGEMINI_TIER=free\n")
    f.chmod(0o600)
    return f


def make(key_file, tmp_path, transport, *, rpm=100, rpd=1000, tpm=None, reserve=0, clock=None):
    clock = clock or Clock()
    return GeminiProvider(MODEL, key_file, rpm=rpm, rpd=rpd, tpm=tpm, rpd_reserve=reserve,
                          ledger_dir=tmp_path / "quota", transport=transport, clock=clock, sleep=clock.sleep), clock


def ledger(tmp_path):
    p = tmp_path / "quota" / f"gemini__{MODEL}.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


# --- request and response ------------------------------------------------------------------------------

def test_request_shape(key_file, tmp_path):
    t = Transport(ok())
    g, _ = make(key_file, tmp_path, t)
    g.complete(MSGS, 4096, seed=2)
    (call,) = t.calls
    assert call["url"] == GEMINI_URL.format(model=MODEL)
    assert KEY not in call["url"] and "key=" not in call["url"]          # never in the URL
    assert call["headers"]["x-goog-api-key"] == KEY
    assert KEY not in json.dumps(call["body"])
    b = call["body"]
    assert b["systemInstruction"] == {"parts": [{"text": "sys"}]}
    assert [c["role"] for c in b["contents"]] == ["user", "model", "user"]
    assert b["generationConfig"] == {"maxOutputTokens": 4096 + THINKING_ALLOWANCE, "seed": 2,
                                     "thinkingConfig": {"thinkingLevel": "MEDIUM"}}
    assert not {"temperature", "topP", "topK"} & set(b["generationConfig"])  # ignored by Gemini 3.6+ / 4; not sent


def test_response_parsing_and_usage(key_file, tmp_path):
    g, _ = make(key_file, tmp_path, Transport(ok("hello", prompt=11, out=3, thoughts=40, cached=5)))
    c = g.complete(MSGS, 100)
    assert c.text == "hello"                                   # the thought part is skipped
    assert c.usage == Usage(input_tokens=11, output_tokens=3, cached_input_tokens=5, thinking_tokens=40)
    assert c.finish_reason == "STOP"
    blocked = (200, {"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {"promptTokenCount": 9}})
    g, _ = make(key_file, tmp_path, Transport(blocked))
    c = g.complete(MSGS, 100)
    assert c.text == "" and c.finish_reason == "BLOCKED:SAFETY" and c.usage.input_tokens == 9
    g, _ = make(key_file, tmp_path, Transport((200, b"<html>not json")))
    with pytest.raises(ProviderError, match="not JSON"):
        g.complete(MSGS, 100)


def test_usage_recorded_per_call_in_the_ledger(key_file, tmp_path):
    g, _ = make(key_file, tmp_path, Transport(ok(prompt=10, out=2, thoughts=7), ok(prompt=20, out=4, thoughts=0)))
    g.complete(MSGS, 100)
    g.complete(MSGS + [{"role": "assistant", "content": "x"}, {"role": "user", "content": "y"}], 100)
    lines = ledger(tmp_path)
    assert [(e["status"], e["usage"]["input_tokens"], e["usage"]["thinking_tokens"]) for e in lines] == \
           [(200, 10, 7), (200, 20, 0)]
    assert all(e["pacific_date"] == "2026-11-05" and e["model"] == MODEL for e in lines)


# --- guards: model allowlist, tier attestation, limits ---------------------------------------------------

def test_only_free_tier_models(key_file):
    for bad in (None, "gemini-4-argon", "gemini-3.1-pro-preview", "gemini-flash-lite-latest", "gemini-2.5-flash"):
        with pytest.raises(ValueError, match="free-tier"):
            GeminiProvider(bad, key_file)


@pytest.mark.parametrize("tier_line,match", [("", "GEMINI_TIER not set"), ("GEMINI_TIER=paid\n", "free tier only")])
def test_refuses_without_free_tier_attestation(tmp_path, tier_line, match):
    f = tmp_path / "env"
    f.write_text(f"GEMINI_API_KEY={KEY}\n{tier_line}")
    f.chmod(0o600)
    t = Transport(ok())
    g, _ = make(f, tmp_path, t)
    with pytest.raises(KeyFileError, match=match):
        g.complete(MSGS, 100)
    with pytest.raises(KeyFileError, match=match):
        g.check_ready()
    assert t.calls == []                                       # refused before anything was sent


def test_needs_limits_before_sending(key_file, tmp_path):
    t = Transport(ok())
    g = GeminiProvider(MODEL, key_file, ledger_dir=tmp_path, transport=t)   # e.g. built for a replay
    with pytest.raises(ValueError, match="RPM and RPD"):
        g.complete(MSGS, 100)
    assert t.calls == []


def test_check_ready_logs_model_tier_and_limits(key_file, tmp_path):
    g, _ = make(key_file, tmp_path, Transport(ok()), rpm=10, rpd=250, reserve=5)
    line = g.check_ready()
    assert f"gemini/{MODEL}" in line and "GEMINI_TIER=free" in line and "rpm=10 rpd=250" in line
    assert KEY not in line


# --- rate limits -----------------------------------------------------------------------------------------

def test_rpm_waits_on_a_sliding_minute(key_file, tmp_path):
    g, clock = make(key_file, tmp_path, Transport(ok()), rpm=2)
    for _ in range(3):
        g.complete(MSGS, 100)
    assert len(clock.slept) == 1 and 59 < clock.slept[0] <= 60   # the third request waited for the window
    assert len(ledger(tmp_path)) == 3


def test_tpm_waits_and_rejects_a_request_that_can_never_fit(key_file, tmp_path):
    from nexus.llm.real import estimate_tokens
    est = estimate_tokens(MSGS)
    g, clock = make(key_file, tmp_path, Transport(ok()), tpm=est + 1)
    g.complete(MSGS, 100)
    g.complete(MSGS, 100)
    assert len(clock.slept) == 1                                # second request waited for the token window
    g, _ = make(key_file, tmp_path, Transport(ok()), tpm=est - 1)
    with pytest.raises(RuntimeError, match="exceeds TPM"):
        g.complete(MSGS, 100)


def test_rpd_stops_before_sending_and_resets_at_midnight_pacific(key_file, tmp_path):
    t = Transport(ok())
    g, clock = make(key_file, tmp_path, t, rpd=4, reserve=1)
    for _ in range(3):
        g.complete(MSGS, 100)
    with pytest.raises(QuotaExhausted, match="daily quota reached, resume tomorrow") as e:
        g.complete(MSGS, 100)
    assert len(t.calls) == 3                                    # the 4th was never sent (reserve of 1)
    assert "--resume" in str(e.value) and "midnight Pacific" in str(e.value)
    clock.t = datetime(2026, 11, 6, 0, 0, 1, tzinfo=PACIFIC).timestamp()   # just after the reset
    g.complete(MSGS, 100)
    assert len(t.calls) == 4


def test_ledger_is_shared_by_processes_using_the_same_project(key_file, tmp_path):
    t = Transport(ok())
    a, clock = make(key_file, tmp_path, t, rpd=3)
    b, _ = make(key_file, tmp_path, t, rpd=3, clock=clock)
    a.complete(MSGS, 100)
    b.complete(MSGS, 100)
    a.complete(MSGS, 100)
    with pytest.raises(QuotaExhausted):
        b.complete(MSGS, 100)
    assert len(t.calls) == 3


# --- 429s and errors -------------------------------------------------------------------------------------

def test_daily_quota_429_stops_and_nothing_more_is_sent_today(key_file, tmp_path):
    t = Transport(DAILY)
    g, clock = make(key_file, tmp_path, t)
    with pytest.raises(QuotaExhausted, match="daily quota reached, resume tomorrow"):
        g.complete(MSGS, 100)
    assert len(t.calls) == 1 and clock.slept == []               # no retry at all
    other, _ = make(key_file, tmp_path, Transport(ok()), clock=clock)   # e.g. the next command, same day
    with pytest.raises(QuotaExhausted):
        other.complete(MSGS, 100)
    assert other.transport.calls == []
    assert ledger(tmp_path)[-1]["kind"] == "quota_exhausted"
    assert "PerDay" in ledger(tmp_path)[-1]["detail"]           # the quota id as Google states it is kept


@pytest.mark.parametrize("rate_429", [MINUTE, BARE_429], ids=["per-minute", "no-details"])
def test_other_429s_are_retried_a_bounded_number_of_times(key_file, tmp_path, rate_429):
    t = Transport(rate_429, rate_429, ok("fine"))
    g, clock = make(key_file, tmp_path, t)
    assert g.complete(MSGS, 100).text == "fine" and len(t.calls) == 3
    if rate_429 is MINUTE:
        assert clock.slept == [7.0, 7.0]                         # RetryInfo.retryDelay is honoured
    t = Transport(rate_429)
    g, _ = make(key_file, tmp_path, t)
    with pytest.raises(ProviderError, match="still rate-limited") as e:
        g.complete(MSGS, 100)
    assert not isinstance(e.value, QuotaExhausted)
    assert len(t.calls) == MAX_RATE_LIMIT_RETRIES + 1            # bounded, never retry-forever


def test_5xx_and_connection_errors_back_off_then_succeed_or_give_up(key_file, tmp_path):
    t = Transport((503, {"error": {"message": "overloaded"}}), TransportError("TimeoutError: timed out"),
                  (500, {"error": {}}), ok("done"))
    g, clock = make(key_file, tmp_path, t)
    assert g.complete(MSGS, 100).text == "done" and len(t.calls) == 4
    assert [int(s) for s in clock.slept] == [2, 4, 8]           # 2·2^(n-1) + jitter in [0, 1)
    assert [e["status"] for e in ledger(tmp_path)] == [503, None, 500, 200]   # failed attempts count too
    t = Transport((502, {"error": {"message": "bad gateway"}}))
    g, _ = make(key_file, tmp_path, t)
    with pytest.raises(ProviderError, match="502 after 5 attempts"):
        g.complete(MSGS, 100)
    assert len(t.calls) == MAX_ATTEMPTS


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_not_retried(key_file, tmp_path, status):
    t = Transport((status, {"error": {"status": "INVALID_ARGUMENT", "message": "nope"}}))
    g, _ = make(key_file, tmp_path, t)
    with pytest.raises(ProviderError, match=f"HTTP {status}: INVALID_ARGUMENT nope"):
        g.complete(MSGS, 100)
    assert len(t.calls) == 1


def test_classify_429():
    assert classify_429(json.dumps(DAILY[1]).encode())[0] == "daily"
    kind, delay, detail = classify_429(json.dumps(MINUTE[1]).encode())
    assert (kind, delay) == ("rate", 7.0) and "PerMinute" in detail and "=20" in detail
    assert classify_429(json.dumps(BARE_429[1]).encode())[:2] == ("rate", None)
    assert classify_429(b"not json")[0] == "rate"


def test_redirects_are_refused():
    """urllib would follow a redirect and copy the key header to the new location; the client's opener won't."""
    req = urllib.request.Request("https://generativelanguage.googleapis.com/x", data=b"{}",
                                 headers={"x-goog-api-key": KEY})
    assert _NoRedirect().redirect_request(req, None, 302, "Found", {}, "https://elsewhere.example/") is None


def test_the_suite_cannot_reach_the_network():
    import socket

    from tests.conftest import NETWORK_ATTEMPTS
    before = len(NETWORK_ATTEMPTS)
    try:
        with pytest.raises(NetworkBlocked):
            urllib.request.urlopen("https://example.com", timeout=1)
        with pytest.raises(NetworkBlocked):
            socket.getaddrinfo("generativelanguage.googleapis.com", 443)
        with pytest.raises(NetworkBlocked):
            socket.create_connection(("192.0.2.1", 443), timeout=1)   # an IP, no name resolution needed
        assert len(NETWORK_ATTEMPTS) == before + 3
    finally:
        del NETWORK_ATTEMPTS[before:]   # these were deliberate; the session check is for everything else


# --- cache key -------------------------------------------------------------------------------------------

def test_fake_cache_keys_are_unchanged():
    """Pinned before M3b: the fake's request key must stay byte-identical, or every recorded fake run stops
    replaying."""
    from nexus.llm.fake import FakeProvider
    req = {"provider": "fake", "model": "scripted-v1", "messages": [{"role": "system", "content": "s"},
                                                                     {"role": "user", "content": "hello"}],
           "max_tokens": 100, "seed": 1}
    assert request_key(req) == "b1e86aa4197f96cb802fdf7ac0478cea0374490d26ef4bf8aecb8b89707fe07f"
    assert getattr(FakeProvider(["x"]), "params", None) is None   # no params field is added for the fake


def test_gemini_cache_key_includes_provider_model_and_params(key_file, tmp_path):
    t = Transport(ok("r1"))
    g, _ = make(key_file, tmp_path, t)
    cp = CachingProvider(g, cache_dir=tmp_path / "cache")
    cp.complete(MSGS, 100, seed=0)
    (f,) = (tmp_path / "cache").glob("*.json")
    rec = json.loads(f.read_text())
    assert rec["request"]["provider"] == "gemini" and rec["request"]["model"] == MODEL
    assert rec["request"]["params"] == g.params
    assert rec["response"]["usage"]["thinking_tokens"] == 200 and rec["response"]["finish_reason"] == "STOP"
    assert f.name == request_key(rec["request"]) + ".json"
    assert KEY not in f.read_text()
    # A cache hit never reaches the provider or the quota ledger.
    assert cp.complete(MSGS, 100, seed=0).cached and len(t.calls) == 1 and len(ledger(tmp_path)) == 1
    # Another model is another key.
    other = GeminiProvider("gemini-3.1-flash-lite", key_file, rpm=100, rpd=1000, ledger_dir=tmp_path / "quota",
                           transport=Transport(ok("r2")))
    assert CachingProvider(other, cache_dir=tmp_path / "cache").complete(MSGS, 100, seed=0).text == "r2"
    assert len(list((tmp_path / "cache").glob("*.json"))) == 2


def test_old_cache_files_still_load(tmp_path):
    """Cache files written before M3b have only input/output tokens and no finish_reason."""
    from nexus.llm.fake import FakeProvider
    fake = FakeProvider(["x"])
    cp = CachingProvider(fake, cache_dir=tmp_path)
    req = {"provider": "fake", "model": fake.model, "messages": MSGS, "max_tokens": 5, "seed": 0}
    (tmp_path / f"{request_key(req)}.json").write_text(json.dumps(
        {"request": req, "response": {"text": "old", "usage": {"input_tokens": 3, "output_tokens": 1}}}))
    c = cp.complete(MSGS, 5, seed=0)
    assert c.cached and c.text == "old" and c.usage == Usage(3, 1) and fake.calls == 0
