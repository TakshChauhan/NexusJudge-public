"""python -m nexus debug, both finders (the llm finder runs offline on the FakeProvider)."""

import json
import subprocess
import sys

from nexus.judge import REPO


def _debug(*args):
    p = subprocess.run([sys.executable, "-m", "nexus", "debug", *args], cwd=REPO, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def test_debug_stress():
    rc, out, err = _debug("problems/maxsub", "problems/maxsub/bugs/overflow.cpp")
    assert rc == 0, err
    body, _, explanation = out.partition("\nExplanation: ")
    f = json.loads(body)
    assert f["finder"] == "stress" and f["verdict"] == "WA" and "2147483648" in explanation


def test_debug_llm_fake(tmp_path):
    rc, out, err = _debug("problems/lis", "problems/lis/bugs/inf_sentinel.cpp", "--finder", "llm",
                          "--cache-dir", str(tmp_path))
    assert rc == 0, err
    body, _, explanation = out.partition("\nExplanation: ")
    f = json.loads(body)
    assert f["finder"] == "llm" and f["llm_calls"] >= 1 and f["minimized_input"] == "1\n1000000000\n"
    assert explanation.strip()
    # Same command, replayed offline, prints the same finding.
    rc2, out2, _ = _debug("problems/lis", "problems/lis/bugs/inf_sentinel.cpp", "--finder", "llm",
                          "--cache-dir", str(tmp_path), "--replay")
    strip = lambda s: {k: v for k, v in json.loads(s.partition("\nExplanation: ")[0]).items() if k != "seconds"}
    assert rc2 == 0 and strip(out2) == strip(out)


def test_debug_nothing_found_exits_1():
    rc, out, _ = _debug("problems/pairs_sum_k", "problems/pairs_sum_k/bugs/count_int.cpp", "--budget", "50")
    assert rc == 1 and json.loads(out)["finding"] is None


def test_debug_gemini_in_process_with_a_fake_transport(tmp_path, monkeypatch, capsys):
    """In-process (the conftest network guard covers it; a subprocess would not be guarded)."""
    import pytest

    from nexus import __main__ as cli
    from tests.test_evaluate import OVERFLOW_REPLY, _gemini_cli
    from tests.test_gemini import KEY, Transport, ok
    t = Transport(ok(OVERFLOW_REPLY))
    _gemini_cli(tmp_path, monkeypatch, t, KEY)   # key file, transport and quota ledger patched
    base = ["debug", "problems/maxsub", "problems/maxsub/bugs/overflow.cpp", "--finder", "llm", "--provider", "gemini",
            "--mode", "direct", "--cache-dir", str(tmp_path / "cache")]
    for missing in (base, base + ["--model", "gemini-3.5-flash-lite"]):   # no model; no limits
        with pytest.raises(SystemExit):
            cli.main(missing)
    capsys.readouterr()
    assert cli.main(base + ["--model", "gemini-3.5-flash-lite", "--rpm", "5", "--rpd", "50"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out.partition("\nExplanation: ")[0])["verdict"] == "WA"
    assert "provider: gemini/gemini-3.5-flash-lite, tier attestation GEMINI_TIER=free" in err
    assert len(t.calls) == 2 and KEY not in out + err                     # search + explanation
