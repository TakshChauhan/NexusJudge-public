"""Provider layer: FakeProvider, the record/replay cache, and the real providers' key handling (no network;
the Gemini client itself is tested in test_gemini.py)."""

import os

import pytest

from nexus.judge import REPO
from nexus.llm import get_provider
from nexus.llm.cache import CacheMiss, CachingProvider, request_key
from nexus.llm.fake import FakeProvider
from nexus.llm.real import GeminiProvider, KeyFileError, load_key

MSGS = [{"role": "system", "content": "s"}, {"role": "user", "content": "hello"}]


def test_fake_script_by_turn_and_usage():
    fake = FakeProvider(["one", "two"])
    assert fake.complete(MSGS, 100).text == "one"
    later = MSGS + [{"role": "assistant", "content": "one"}, {"role": "user", "content": "more"}]
    c = fake.complete(later, 100)
    assert c.text == "two" and c.usage.input_tokens > 0 and c.usage.output_tokens == 1
    deeper = later + [{"role": "assistant", "content": "two"}, {"role": "user", "content": "again"}]
    assert fake.complete(deeper, 100).text == "two"  # last reply repeats
    assert FakeProvider(lambda m, seed: f"seed={seed}").complete(MSGS, 100, seed=4).text == "seed=4"


def test_cache_record_then_replay(tmp_path):
    fake = FakeProvider(lambda m, seed: f"reply {seed}")
    rec = CachingProvider(fake, cache_dir=tmp_path, mode="record")
    a = rec.complete(MSGS, 100, seed=1)
    assert not a.cached and fake.calls == 1 and len(list(tmp_path.glob("*.json"))) == 1
    assert rec.complete(MSGS, 100, seed=1).cached and fake.calls == 1   # hit, no new call
    rec.complete(MSGS, 100, seed=2)                                      # seed is part of the key
    assert fake.calls == 2 and len(list(tmp_path.glob("*.json"))) == 2

    class Boom:
        name, model = fake.name, fake.model

        def complete(self, *a, **k):
            raise AssertionError("replay called the provider")

    rep = CachingProvider(Boom(), cache_dir=tmp_path, mode="replay")
    b = rep.complete(MSGS, 100, seed=1)
    assert b.cached and (b.text, b.usage) == (a.text, a.usage)
    with pytest.raises(CacheMiss):
        rep.complete(MSGS, 101, seed=1)


def test_request_key_is_canonical():
    r1 = {"a": 1, "b": [1, 2]}
    assert request_key(r1) == request_key({"b": [1, 2], "a": 1}) != request_key({"a": 2, "b": [1, 2]})


def test_only_fake_and_gemini_exist_and_gemini_needs_a_free_tier_model():
    with pytest.raises(KeyError):
        get_provider("claude", mode="off")
    with pytest.raises(ValueError, match="free-tier"):
        get_provider("gemini", mode="off")
    with pytest.raises(ValueError, match="no options"):
        get_provider("fake", mode="off", model="x")


def test_load_key_checks_file(tmp_path):
    f = tmp_path / "env"
    f.write_text("# keys\nGEMINI_API_KEY = 'abc123'\nOTHER=x\n")
    f.chmod(0o600)
    assert load_key("GEMINI_API_KEY", f) == "abc123"
    with pytest.raises(KeyFileError, match="not set"):
        load_key("ANTHROPIC_API_KEY", f)
    f.chmod(0o644)
    with pytest.raises(KeyFileError, match="0600"):
        load_key("GEMINI_API_KEY", f)
    with pytest.raises(KeyFileError, match="does not exist"):
        load_key("GEMINI_API_KEY", tmp_path / "missing")
    inside = REPO / "build" / "env-test"
    inside.write_text("GEMINI_API_KEY=abc\n")
    inside.chmod(0o600)
    try:
        with pytest.raises(KeyFileError, match="inside the project"):
            load_key("GEMINI_API_KEY", inside)
    finally:
        os.unlink(inside)


def test_gemini_reads_its_key_from_the_key_file(tmp_path):
    f = tmp_path / "env"
    f.write_text("GEMINI_API_KEY=g-123\nANTHROPIC_API_KEY=a-456\n")
    f.chmod(0o600)
    assert GeminiProvider("gemini-3.5-flash-lite", key_file=f).key() == "g-123"
    assert "g-123" not in os.environ.values()
