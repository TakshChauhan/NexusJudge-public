"""Verdicts: pure mapping/comparator tests, then every fixture end to end."""

from dataclasses import replace

from pathlib import Path

import pytest

from nexus import judge
from nexus.judge import map_verdict, tokens_equal
from tests.conftest import FIXTURES

AB_TESTS = judge.tests_in(FIXTURES / "ab")
ONE_TEST = AB_TESTS[:1]
DEEP_TESTS = judge.tests_in(FIXTURES / "deep_recursion")


def res(status, rss_kb=1000, sig=None):
    return {"status": status, "exit_code": 0, "signal": sig, "cpu_ms": 0, "wall_ms": 0,
            "max_rss_kb": rss_kb}


BAD_ALLOC_ERR = (b"terminate called after throwing an instance of 'std::bad_alloc'\n"
                 b"  what():  std::bad_alloc\n")


# --- token comparator -------------------------------------------------------------------

@pytest.mark.parametrize("expected,got,equal", [
    (b"7\n", b"7", True),
    (b"1 2 3\n", b"1\n2\n\n3   \r\n", True),
    (b"", b"  \n", True),
    (b"7", b"07", False),
    (b"1 2", b"1 2 3", False),
    (b"1.0", b"1", False),
    (b"abc", b"ABC", False),
])
def test_tokens_equal(expected, got, equal):
    assert tokens_equal(expected, got) is equal


# --- verdict mapping --------------------------------------------------------------------

@pytest.mark.parametrize("result,kw,verdict", [
    (res("OK"), dict(outputs_match=True), "AC"),
    (res("OK"), dict(outputs_match=False), "WA"),
    (res("TLE_CPU"), {}, "TLE"),
    (res("TLE_WALL"), {}, "TLE"),
    (res("OUTPUT_LIMIT"), {}, "OLE"),
    (res("SIGNALED"), dict(rerun=res("SIGNALED", 2000)), "RE"),
    (res("NONZERO_EXIT"), dict(rerun=res("NONZERO_EXIT", 2000)), "RE"),
    (res("SIGNALED", 250_000), dict(rerun=res("SIGNALED", 500_000)), "MLE"),  # used > limit
    (res("SIGNALED", 250_000), dict(rerun=res("OK", 300_000)), "MLE"),        # survived, used > limit
    (res("SIGNALED"), dict(rerun=res("OK", 9_000)), "RE"),                   # survived by luck (UB + ASLR)
    (res("SIGNALED"), {}, "RE"),                                             # no rerun info
    (res("SIGNALED", sig=6), dict(stderr=BAD_ALLOC_ERR), "MLE"),               # bad_alloc, no rerun
    (res("SIGNALED", sig=6), dict(stderr=b"assertion failed\n"), "RE"),        # plain abort()
    (res("SIGNALED", sig=11), dict(stderr=BAD_ALLOC_ERR), "RE"),               # marker needs SIGABRT
    (res("NONZERO_EXIT"), dict(stderr=BAD_ALLOC_ERR), "RE"),                   # caught, then exit(1)
    (res("EXEC_FAILED"), {}, "IE"),
    (res("ENGINE_ERROR"), {}, "IE"),
])
def test_map_verdict(result, kw, verdict):
    assert map_verdict(result, mem_mb=256, **kw) == verdict


def test_ok_without_comparison_is_an_error():
    with pytest.raises(ValueError):
        map_verdict(res("OK"), mem_mb=256)


# --- end to end -------------------------------------------------------------------------

def test_ab_is_ac_on_10_tests():
    assert len(AB_TESTS) == 10
    rep = judge.judge(FIXTURES / "ab.cpp", AB_TESTS)
    assert [t.verdict for t in rep.tests] == ["AC"] * 10
    assert rep.verdict == "AC"


D = judge.DEFAULT_LIMITS


@pytest.mark.parametrize("name,limits,tests,verdict", [
    ("ab_wrong", D, ONE_TEST, "WA"),
    ("compile_error", D, ONE_TEST, "CE"),
    ("include_dev_zero", D, ONE_TEST, "CE"),
    ("infinite_loop", D, ONE_TEST, "TLE"),
    ("sleep_loop", D, ONE_TEST, "TLE"),
    ("memory_hog", D, ONE_TEST, "MLE"),
    ("malloc_hog", D, ONE_TEST, "MLE"),
    ("fork_bomb", D, ONE_TEST, "TLE"),
    ("output_flood", replace(D, out_mb=1), ONE_TEST, "OLE"),
    ("segfault", D, ONE_TEST, "RE"),
    ("exit3", D, ONE_TEST, "RE"),
    ("env_dump", D, ONE_TEST, "WA"),  # prints nothing
    ("deep_recursion", D, DEEP_TESTS, "AC"),
    ("huge_alloc", D, ONE_TEST, "MLE"),  # 3 GB > 4 x 256 MB: only the bad_alloc rule sees it
])
def test_fixture_verdict(name, limits, tests, verdict):
    rep = judge.judge(FIXTURES / f"{name}.cpp", tests, limits)
    assert rep.verdict == verdict, (rep.compile.result, rep.compile.log[:500],
                                    [(t.result, t.rerun) for t in rep.tests])


def test_compile_error_log_is_captured():
    rep = judge.judge(FIXTURES / "compile_error.cpp", ONE_TEST)
    assert rep.verdict == "CE" and "error" in rep.compile.log


def test_bad_alloc_is_mle_without_rerun():
    for name in ("memory_hog", "huge_alloc"):
        t = judge.judge(FIXTURES / f"{name}.cpp", ONE_TEST).tests[0]
        assert t.verdict == "MLE" and t.result["signal"] == 6 and t.rerun is None, (name, t)


def test_mle_rerun_separates_mle_from_re():
    # malloc_hog OOMs via a NULL deref (SIGSEGV), so only the rerun can classify it.
    mle = judge.judge(FIXTURES / "malloc_hog.cpp", ONE_TEST).tests[0]
    assert mle.verdict == "MLE" and mle.result["signal"] == 11 and mle.rerun is not None
    assert mle.rerun["max_rss_kb"] > judge.DEFAULT_LIMITS.mem_mb * 1024

    re = judge.judge(FIXTURES / "segfault.cpp", ONE_TEST).tests[0]
    assert re.verdict == "RE" and re.rerun is not None
    assert re.rerun["max_rss_kb"] < judge.DEFAULT_LIMITS.mem_mb * 1024


@pytest.mark.parametrize("name,verdict", [("ab_c", "AC"), ("ab_old_c", "AC"), ("compile_error_c", "CE")])
def test_c_compile_path(name, verdict):
    """.c sources compile with gcc (C_COMPILE_FLAGS), same limits as g++, through nj-run."""
    rep = judge.judge(FIXTURES / f"{name}.c", AB_TESTS)
    assert rep.verdict == verdict, (rep.compile.result, rep.compile.log[:500])
    if verdict == "CE":
        assert "undefined_variable" in rep.compile.log


def test_c_and_cpp_use_their_own_compiler():
    # ab_c.c is not valid C++ (`class` as a name): it only passes because .c goes to gcc.
    import shutil
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="nj-test-"))
    try:
        shutil.copyfile(FIXTURES / "ab_c.c", d / "ab_c.cpp")
        c = judge.compile_cpp(d / "ab_c.cpp")
        shutil.rmtree(c.workdir)
        assert not c.ok
    finally:
        shutil.rmtree(d)
    with pytest.raises(ValueError, match="unknown source language"):
        judge.compile_cpp(FIXTURES / "ab_c.py")


def test_engine_call_retried_after_host_stall(compiled, monkeypatch):
    """A Python-side timeout means the host stalled (nj-run enforces wall time itself): retry, then EngineError."""
    import subprocess
    c = compiled("ab")
    real = subprocess.run
    calls = []

    def flaky(cmd, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        return real(cmd, **kw)

    monkeypatch.setattr(judge.subprocess, "run", flaky)
    r, out, _ = judge.run(c.exe, AB_TESTS[0][0], judge.DEFAULT_LIMITS, c.workdir)
    assert r["status"] == "OK" and len(calls) == 2
    monkeypatch.setattr(judge.subprocess, "run", lambda cmd, **kw: (_ for _ in ()).throw(
        subprocess.TimeoutExpired(cmd, kw.get("timeout"))))
    with pytest.raises(judge.EngineError, match="did not return"):
        judge.run(c.exe, AB_TESTS[0][0], judge.DEFAULT_LIMITS, c.workdir)


def test_wall_tle_with_cpu_to_spare_is_rerun(compiled, monkeypatch):
    """A host stall can push a correct run past the wall limit with almost no CPU used. That run is repeated,
    so the stall never becomes a TLE verdict; a program that really blocks (sleep_loop) stays TLE."""
    c = compiled("ab")
    real_run, calls = judge.run, []

    def stalled_once(exe, stdin, limits, workdir):
        calls.append(1)
        if len(calls) == 1:
            return {"status": "TLE_WALL", "cpu_ms": 3, "wall_ms": limits.wall_ms}, b"", b""
        return real_run(exe, stdin, limits, workdir)
    monkeypatch.setattr(judge, "run", stalled_once)
    inp, ans = ONE_TEST[0]
    assert judge.judge_test(c.exe, inp, ans, D, c.workdir).verdict == "AC" and len(calls) == 2
