"""Evaluation pipeline on a small slice: outputs, replay reproduces exactly, re-verification catches forgeries."""

import csv
import json
import shutil
import subprocess
import sys

import pytest

from nexus import evaluate
from nexus.evaluate import ARMS, TIMING_COLUMNS, Row, reverify
from nexus.judge import REPO
from nexus.llm.cache import CacheMiss, CachingProvider
from nexus.llm.fake import FakeProvider, heuristic_responder
from tests.problem_set import suite_problems

SLICE = "maxsub/overflow,maxsub/hybrid_all_negative,lis/inf_sentinel"


class Boom:
    name, model = "fake", "scripted-v1"

    def complete(self, *a, **k):
        raise AssertionError("replay called the provider")


def _rows(path):
    return [{k: v for k, v in r.items() if k not in TIMING_COLUMNS} for r in csv.DictReader(open(path))]


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    d = tmp_path_factory.mktemp("eval")
    prov = CachingProvider(FakeProvider(heuristic_responder), cache_dir=d / "cache", mode="record")
    rows = evaluate.evaluate(d / "run1", prov, bugs=SLICE, stress_repeats=2, llm_repeats=2, log=lambda s: None)
    return d, rows


def test_outputs_and_tables(recorded):
    d, rows = recorded
    assert len(rows) == 3 * (2 + 2 + 2 + 2 + 2)
    assert {r.arm for r in rows} == set(ARMS)
    s = (d / "run1" / "summary.md").read_text()
    for title in ("Detection rate by category × arm", "Detection rate by origin × arm", "Per bug",
                  "Executions to first finding", "LLM calls and tokens", "Re-verification and stability"):
        assert f"## {title}" in s, title
    assert "No human bugs" in s and "| **all** |" in s
    found = [r for r in rows if r.found]
    assert found and all(r.reverified == "yes" for r in found)
    assert all(r.executions <= 1000 for r in rows)
    assert all(r.llm_calls <= 15 for r in rows if r.arm.startswith("llm"))
    lines = (d / "run1" / "findings.jsonl").read_text().splitlines()
    assert len(lines) == len(found) and all(json.loads(x)["finder"] in ("stress", "llm") for x in lines)
    # The fake finds the size-dependent bug only with generator params (direct inputs can't reach n > 3000).
    hyb = {r.arm: r.found for r in rows if r.bug == "hybrid_all_negative" and r.rep == 0}
    assert hyb == {"random-tiny": False, "random-mixed": False, "random-max": False, "llm-direct": False,
                   "llm-params": True}


def test_replay_reproduces_exactly(recorded):
    d, _ = recorded
    prov = CachingProvider(Boom(), cache_dir=d / "cache", mode="replay")
    evaluate.evaluate(d / "run2", prov, bugs=SLICE, stress_repeats=2, llm_repeats=2, log=lambda s: None)
    assert _rows(d / "run1" / "results.csv") == _rows(d / "run2" / "results.csv")
    assert prov.hits > 0 and prov.misses == 0
    with pytest.raises(CacheMiss):  # a different run (seed 5) isn't cached: replay refuses to go online
        evaluate.evaluate(d / "run3", prov, bugs="lis/inf_sentinel", arms=("llm-direct",), llm_repeats=6,
                          log=lambda s: None)


def test_reverify_catches_a_forged_finding(problems):
    row = Row(problem="maxsub", bug="overflow", origin="claude", category="overflow", stress_label="small",
              subset="-", arm="llm-direct", rep=0, found=True, verdict="WA", executions=1, llm_calls=1,
              explain_calls=0, tokens_in=0, tokens_out=0, invalid=0, bad_replies=0, input_bytes=0,
              minimized_bytes=0, minimized_items=0, hack_bytes=0, reverified="-", seconds=0.0)
    forged = {"finding": {"submission": "bugs/overflow.cpp", "input": "1\n5\n", "minimized_input": "1\n5\n",
                          "verdict": "WA"}}
    assert reverify([(row, forged)]) == 1 and row.reverified == "no"


def test_cli_replay_one_command(recorded, tmp_path):
    d, _ = recorded
    p = subprocess.run([sys.executable, "-m", "nexus.evaluate", "--replay", "--allow-dirty", "--cache-dir", str(d / "cache"),
                        "--bugs", "lis/inf_sentinel", "--arms", "llm-direct", "--llm-repeats", "2",
                        "--out", str(tmp_path / "cli")], cwd=REPO, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    summary = (tmp_path / "cli" / "summary.md").read_text()
    assert "- commit: " in summary and "- dirty tree: " in summary


def test_subset_and_hack_tables(tmp_path, monkeypatch):
    """The headline subset table and the human-hack comparison appear when the slice has such bugs."""
    monkeypatch.setattr(evaluate, "all_problems", suite_problems)
    prov = CachingProvider(FakeProvider(heuristic_responder), cache_dir=tmp_path / "cache", mode="record")
    rows = evaluate.evaluate(tmp_path / "run", prov, bugs="synth_boxes/limit_as_eof", stress_repeats=1,
                             llm_repeats=1, log=lambda s: None)
    s = (tmp_path / "run" / "summary.md").read_text()
    assert "## Headline: the stress_resistant human subset" in s and "## Human hack vs minimized input" in s
    assert all(r.subset == "stress_resistant" and r.hack_bytes > 0 for r in rows)


def test_resume_continues_and_matches(recorded, tmp_path):
    """Kill-and-resume gives the same rows as an uninterrupted run (the journal is rows.jsonl)."""
    d, _ = recorded
    prov = CachingProvider(Boom(), cache_dir=d / "cache", mode="replay")
    out = tmp_path / "resumed"
    full = (d / "run1" / "rows.jsonl").read_text().splitlines()
    out.mkdir()
    (out / "rows.jsonl").write_text("\n".join(full[:7]) + "\n")  # as if it died after 7 runs
    evaluate.evaluate(out, prov, bugs=SLICE, stress_repeats=2, llm_repeats=2, log=lambda s: None, resume=True)
    assert _rows(d / "run1" / "results.csv") == _rows(out / "results.csv")


def test_reverify_verdict_flip_is_not_a_false_positive(problems):
    """Undefined behaviour can turn RE into WA between runs: still a real failure, marked "flip", not counted."""
    row = Row(problem="inversions", bug="bit_no_compress", origin="claude", category="bounds", stress_label="small",
              subset="-", arm="llm-params", rep=0, found=True, verdict="WA", executions=1, llm_calls=1,
              explain_calls=0, tokens_in=0, tokens_out=0, invalid=0, bad_replies=0, input_bytes=0,
              minimized_bytes=0, minimized_items=0, hack_bytes=0, reverified="-", seconds=0.0)
    rec = {"finding": {"submission": "bugs/bit_no_compress.cpp", "input": "1\n5000000\n",
                       "minimized_input": "1\n5000000\n", "verdict": "WA"}}  # really RE: far out of bounds
    assert reverify([(row, rec)]) == 0 and row.reverified == "flip"


def test_unstable_shrink_counted_for_stress_arms_too(problems, monkeypatch):
    """The stability policy is the same for every arm: a stress finding whose shrink was unstable is flagged
    in its row (and so in the per-arm stability table), exactly like an LLM finding."""
    from nexus import stress as stress_mod
    from nexus.evaluate import run_one

    monkeypatch.setattr(stress_mod, "shrink_failure", lambda pr, sub, text, c, *a, **k: (text, c, None, True))
    p = problems["maxsub"]
    row, rec = run_one(p, p.bugs["all_negative"], "random-tiny", 0, None, 1000, 15)
    assert row.found and row.shrink_unstable and rec["finding"]["shrink_unstable"]


LLM_ARMS = ("llm-direct", "llm-params")


def _llm_rows(path):
    return [r for r in _rows(path) if r["arm"] in LLM_ARMS]


def _findings(path):
    out = []
    for line in open(path):
        f = json.loads(line)
        f.pop("seconds")
        out.append(f)
    return out


def test_replay_recorded_findings_is_exact_and_never_reshrinks(recorded, tmp_path, monkeypatch):
    """Replaying recorded findings: no provider call, no shrinking, identical rows and findings (prompts
    included, since the explanation is replayed from the cache by its exact prompt)."""
    from nexus import agent

    d, _ = recorded
    monkeypatch.setattr(agent, "shrink_failure", lambda *a, **k: pytest.fail("replay shrank again"))
    prov = CachingProvider(Boom(), cache_dir=d / "cache", mode="replay")
    evaluate.evaluate(tmp_path / "rep", prov, bugs=SLICE, arms=LLM_ARMS, llm_repeats=2, log=lambda s: None,
                      recorded=evaluate.load_recorded(d / "run1"))
    assert _llm_rows(d / "run1" / "results.csv") == _llm_rows(tmp_path / "rep" / "results.csv")
    rec = [f for f in _findings(d / "run1" / "findings.jsonl") if f["arm"] in LLM_ARMS]
    assert rec and rec == _findings(tmp_path / "rep" / "findings.jsonl")
    assert prov.misses == 0


@pytest.mark.parametrize("tamper", ["input", "dropped", "not_failing", "missing_run"])
def test_replay_recorded_findings_divergence_raises(recorded, tmp_path, tamper):
    """Any divergence from the recorded run is an error, never silently accepted."""
    from nexus.agent import ReplayMismatch

    d, _ = recorded
    recs = evaluate.load_recorded(d / "run1")
    key = next(k for k, v in recs.items() if v["finding"] is not None and k[1] == "overflow")
    if tamper == "input":
        recs[key] = {"finding": {**recs[key]["finding"], "input": "1\n7\n"}}
    elif tamper == "dropped":
        recs[key] = {"finding": None}
    elif tamper == "not_failing":
        recs[key] = {"finding": {**recs[key]["finding"], "minimized_input": "1\n5\n"}}  # overflow passes this
    else:
        del recs[key]
    prov = CachingProvider(Boom(), cache_dir=d / "cache", mode="replay")
    with pytest.raises(ReplayMismatch):
        evaluate.evaluate(tmp_path / "rep", prov, bugs=f"{key[0]}/{key[1]}", arms=(key[2],), llm_repeats=key[3] + 1,
                          log=lambda s: None, recorded=recs)


def test_cli_replay_recorded_needs_replay(tmp_path):
    p = subprocess.run([sys.executable, "-m", "nexus.evaluate", "--recorded", str(tmp_path), "--out",
                        str(tmp_path / "x")], cwd=REPO, capture_output=True, text=True)
    assert p.returncode != 0 and "--recorded needs --replay" in p.stderr


def test_cli_refuses_uncommitted_code(monkeypatch, capsys):
    """A real eval must be tied to one commit: uncommitted code changes stop it before anything runs."""
    monkeypatch.setattr(evaluate, "git_state", lambda: ("abc123", ["nexus/agent.py"], ["nexus/agent.py"]))
    monkeypatch.setattr(evaluate, "evaluate", lambda *a, **k: pytest.fail("eval started on a dirty tree"))
    with pytest.raises(SystemExit):
        evaluate.main(["--bugs", "maxsub/overflow", "--arms", "random-tiny"])
    assert "commit first" in capsys.readouterr().err


def test_git_state_classifies_code_paths(monkeypatch):
    import subprocess as sp

    def fake_run(cmd, **k):
        out = "deadbeef\n" if "rev-parse" in cmd else " M nexus/agent.py\n M docs/ROADMAP.md\n?? problems/x/new.cpp\n"
        return sp.CompletedProcess(cmd, 0, stdout=out, stderr="")
    monkeypatch.setattr(evaluate.subprocess, "run", fake_run)
    head, code, changed = evaluate.git_state()
    assert head == "deadbeef" and code == ["nexus/agent.py", "problems/x/new.cpp"] and len(changed) == 3


def test_summary_caps_and_out_of_sample_tables(recorded):
    d, rows = recorded
    s = (d / "run1" / "summary.md").read_text()
    assert "## Executions used per run (caps, not equal budgets)" in s
    assert "## Detection rate by stress label × arm (out of sample: stress seed 0 excluded)" in s
    assert "## Detection rate by stress label × arm (all seeds, includes the selection seed)" in s
    oos = evaluate.out_of_sample(rows)
    assert not any(r.arm.startswith("random") and r.rep == 0 for r in oos)
    assert sum(r.arm.startswith("llm") for r in oos) == sum(r.arm.startswith("llm") for r in rows)
    # the LLM arms' effective cap is 15 calls x 8 candidates, and no run exceeds its cap
    assert "| llm-direct |" in s and "| 120 |" in s
    assert all(r.executions <= 120 for r in rows if r.arm.startswith("llm"))


def test_random_max_arm_runs_max_size_inputs_capped_at_20(problems):
    """random-max is M2's max arm: max-size inputs, at most 20 per run. It finds a `max`-labelled bug that
    random-mixed (tiny/small only) can't, and a miss uses exactly its cap."""
    from nexus.evaluate import STRESS_CAPS, STRESS_SIZES, arm_cap, run_one

    assert STRESS_SIZES["random-max"] == ("max",) and STRESS_CAPS["random-max"] == 20
    assert arm_cap("random-max", 1000, 15) == 20 and arm_cap("random-mixed", 1000, 15) == 1000
    assert arm_cap("llm-direct", 1000, 15) == 120
    p = problems["maxsub"]
    row, _ = run_one(p, p.bugs["tle_quadratic"], "random-max", 0, None, 1000, 15)
    assert row.found and row.verdict == "TLE" and row.executions <= 20
    row, _ = run_one(p, p.bugs["tle_quadratic"], "random-mixed", 0, None, 1000, 15)
    assert not row.found and row.executions == 1000
    row, _ = run_one(p, p.bugs["hybrid_all_negative"], "random-max", 0, None, 1000, 15)
    assert not row.found and row.executions == 20


def _write_run(d, rows, findings):
    d.mkdir()
    with open(d / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (d / "findings.jsonl").write_text("".join(json.dumps(x) + "\n" for x in findings))
    return d


def test_compare_runs(tmp_path, capsys):
    """--compare ignores seconds and reverified in results.csv and seconds in findings.jsonl, and flags any
    other difference; by default it compares only the arms both runs contain."""
    def row(arm, rep, **kw):
        return {**dict(problem="p", bug="b", arm=arm, rep=rep, found=True, verdict="WA", executions=3,
                       reverified="yes", seconds=1.0), **kw}

    def finding(arm, rep, **kw):
        return {**dict(arm=arm, rep=rep, problem="p", submission="bugs/b.cpp", input="1\n", minimized_input="1\n",
                       got="0", seconds=1.0), **kw}

    a = _write_run(tmp_path / "a", [row("random-tiny", 0), row("llm-direct", 0), row("llm-direct", 1)],
                   [finding("random-tiny", 0), finding("llm-direct", 0), finding("llm-direct", 1)])
    # B: the LLM arms only (like a replay), with different timings and re-verification.
    b = _write_run(tmp_path / "b", [row("llm-direct", 0, seconds=9.9, reverified="flip"), row("llm-direct", 1)],
                   [finding("llm-direct", 0, seconds=7.7), finding("llm-direct", 1)])
    assert evaluate.main(["--compare", str(a), str(b)]) == 0
    out = capsys.readouterr().out
    assert "arms: llm-direct;" in out and "identical rows: 2/2; differing rows: 0; differing findings: 0" in out

    # Explicit --arms including one B lacks: the run sets differ.
    assert evaluate.main(["--compare", str(a), str(b), "--arms", "random-tiny,llm-direct"]) == 1
    out = capsys.readouterr().out
    assert "same run set: False" in out and "row only in A: p/b random-tiny #0" in out

    # Any other field differs: reported with the field name.
    c = _write_run(tmp_path / "c", [row("llm-direct", 0, executions=4), row("llm-direct", 1)],
                   [finding("llm-direct", 0), finding("llm-direct", 1, minimized_input="2\n")])
    identical, report = evaluate.compare_runs(b, c)
    assert not identical
    assert "identical rows: 1/2; differing rows: 1; differing findings: 1" in report
    assert "row p/b llm-direct #0: executions: '3' -> '4'" in report
    assert "finding p/bugs/b.cpp llm-direct #1: minimized_input: '1\\n' -> '2\\n'" in report

    with pytest.raises(SystemExit):
        evaluate.main(["--compare", str(a), str(tmp_path / "missing")])


# --- real provider (Gemini) through the eval, against a fake HTTP layer -----------------------------------

GEMINI_SLICE = "maxsub/overflow,maxsub/hybrid_all_negative"
NO_RUN_REPLY = '{"hypothesis": "h", "inputs": ["not a valid input"]}'   # parses, but nothing executes


def _gemini_key_file(tmp_path, key):
    f = tmp_path / "env"
    f.write_text(f"GEMINI_API_KEY={key}\nGEMINI_TIER=free\n")
    f.chmod(0o600)
    return f


def test_gemini_daily_quota_stops_cleanly_and_resume_continues(tmp_path):
    from datetime import datetime

    from nexus.llm.quota import PACIFIC, QuotaExhausted
    from nexus.llm.real import GeminiProvider
    from tests.test_gemini import DAILY, KEY, MODEL, Clock, Transport, ok

    key_file, out, cache = _gemini_key_file(tmp_path, KEY), tmp_path / "run", tmp_path / "cache"
    reply = ok(NO_RUN_REPLY)

    def provider(transport, clock):
        g = GeminiProvider(MODEL, key_file, rpm=60, rpd=1000, rpd_reserve=0, ledger_dir=tmp_path / "quota",
                           transport=transport, clock=clock, sleep=clock.sleep)
        return CachingProvider(g, cache_dir=cache)

    run = lambda p, resume: evaluate.evaluate(out, p, bugs=GEMINI_SLICE, arms=("llm-direct",), llm_repeats=1,
                                              max_calls=2, log=lambda s: None, resume=resume)
    # Run 1 uses calls 1-2; run 2's first call succeeds (and is cached), its second gets the daily-quota 429.
    day1 = Transport(reply, reply, reply, DAILY)
    with pytest.raises(QuotaExhausted, match="daily quota reached, resume tomorrow"):
        run(provider(day1, Clock()), resume=False)
    journal = [json.loads(x) for x in (out / "rows.jsonl").read_text().splitlines()]
    assert len(journal) == 1 and journal[0]["row"]["llm_calls"] == 2       # only the completed run
    assert not (out / "summary.md").exists() and not (out / "results.csv").exists()
    assert len(day1.calls) == 4 and len(list(cache.glob("*.json"))) == 3   # the 429 is not cached

    next_day = Clock(datetime(2026, 11, 6, 0, 5, tzinfo=PACIFIC).timestamp())
    day2 = Transport(reply)
    rows = run(provider(day2, next_day), resume=True)
    assert len(rows) == 2 and (out / "summary.md").exists()
    assert len(day2.calls) == 1   # run 2's recorded first call came from the cache; only its second was sent
    journal = [json.loads(x) for x in (out / "rows.jsonl").read_text().splitlines()]
    assert len(journal) == 2 and journal[1]["row"]["llm_calls"] == 2


def _gemini_cli(tmp_path, monkeypatch, transport, key):
    from nexus.llm import quota, real
    monkeypatch.setattr(real, "KEY_FILE", _gemini_key_file(tmp_path, key))
    monkeypatch.setattr(real, "urllib_transport", transport)
    monkeypatch.setattr(quota, "DEFAULT_LEDGER_DIR", tmp_path / "quota")
    return ["--provider", "gemini", "--model", "gemini-3.5-flash-lite", "--rpm", "60", "--rpd", "1000",
            "--arms", "llm-direct", "--bugs", "maxsub/overflow", "--llm-repeats", "1", "--max-calls", "2",
            "--out", str(tmp_path / "run"), "--cache-dir", str(tmp_path / "cache"), "--allow-dirty"]


def test_cli_daily_quota_exits_4_with_a_clear_message(tmp_path, monkeypatch, capsys):
    from tests.test_gemini import DAILY, KEY, Transport
    argv = _gemini_cli(tmp_path, monkeypatch, Transport(DAILY), KEY)
    assert evaluate.main(argv) == evaluate.QUOTA_EXIT == 4
    err = capsys.readouterr().err
    assert "daily quota reached, resume tomorrow" in err and "--resume" in err and "rows.jsonl" in err
    assert "provider: gemini/gemini-3.5-flash-lite, tier attestation GEMINI_TIER=free" in err  # logged every run


def test_cli_real_provider_argument_checks(tmp_path, monkeypatch, capsys):
    from tests.test_gemini import KEY, Transport, ok
    argv = _gemini_cli(tmp_path, monkeypatch, Transport(ok()), KEY)
    drop = lambda flag: [x for i, x in enumerate(argv) if x != flag and (i == 0 or argv[i - 1] != flag)]
    for bad, msg in ((drop("--model"), "needs --model"), (drop("--rpd"), "--rpm and --rpd"),
                     (["--model", "gemini-3.5-flash-lite", "--arms", "llm-direct", "--allow-dirty"], "not the fake"),
                     (["--provider", "claude", "--arms", "llm-direct", "--allow-dirty"], "invalid choice")):
        with pytest.raises(SystemExit):
            evaluate.main(bad)
        assert msg in capsys.readouterr().err


OVERFLOW_REPLY = '{"hypothesis": "int sum overflows", "inputs": ["3\\n1000000000 1000000000 1000000000\\n"]}'


def test_cli_no_explain_smoke_is_exactly_one_call_and_replays_offline(tmp_path, monkeypatch, capsys):
    """Rehearses M3b P2 against the fake HTTP layer: one bug, --max-calls 1 --no-explain sends exactly one
    request even when it finds the bug; the --replay --recorded run sends none and --compare is identical."""
    from tests.test_gemini import KEY, Transport, ok
    t = Transport(ok(OVERFLOW_REPLY))
    argv = _gemini_cli(tmp_path, monkeypatch, t, KEY)
    argv = [x for x in argv if x not in ("--max-calls", "2")] + ["--max-calls", "1", "--no-explain",
                                                                  "--rpm", "1", "--rpd", "1", "--rpd-reserve", "0"]
    assert evaluate.main(argv) == 0
    assert len(t.calls) == 1
    row = next(csv.DictReader(open(tmp_path / "run" / "results.csv")))
    assert (row["found"], row["verdict"], row["llm_calls"], row["explain_calls"]) == ("True", "WA", "1", "0")
    ledger = (tmp_path / "quota" / "gemini__gemini-3.5-flash-lite.jsonl").read_text().splitlines()
    assert len(ledger) == 1
    replay = ["--provider", "gemini", "--model", "gemini-3.5-flash-lite", "--arms", "llm-direct",
              "--bugs", "maxsub/overflow", "--llm-repeats", "1", "--max-calls", "1", "--no-explain", "--replay",
              "--recorded", str(tmp_path / "run"), "--out", str(tmp_path / "replay"),
              "--cache-dir", str(tmp_path / "cache"), "--allow-dirty"]
    assert evaluate.main(replay) == 0
    assert len(t.calls) == 1 and len((tmp_path / "quota" / "gemini__gemini-3.5-flash-lite.jsonl")
                                     .read_text().splitlines()) == 1          # no provider call on replay
    capsys.readouterr()
    assert evaluate.main(["--compare", str(tmp_path / "run"), str(tmp_path / "replay")]) == 0
    assert "identical rows: 1/1; differing rows: 0; differing findings: 0" in capsys.readouterr().out
    # Without --no-explain the same finding costs a second (explanation) call.
    t2 = Transport(ok(OVERFLOW_REPLY))
    (tmp_path / "b").mkdir()
    argv2 = [x for x in _gemini_cli(tmp_path / "b", monkeypatch, t2, KEY) if x not in ("--max-calls", "2")]
    argv2 += ["--max-calls", "1"]
    assert evaluate.main(argv2) == 0 and len(t2.calls) == 2


# --- slices by origin, --remaining, one commit per out dir ----------------------------------------------

def test_select_bugs_by_origin(monkeypatch):
    assert len(evaluate.select_bugs(None)) == len(evaluate.select_bugs(None, "claude")) == 39   # as shipped
    with pytest.raises(SystemExit, match="with origin human"):
        evaluate.select_bugs(None, "human")
    monkeypatch.setattr(evaluate, "all_problems", suite_problems)   # plus the synthetic dataset-style bugs
    human, claude = evaluate.select_bugs(None, "human"), evaluate.select_bugs(None, "claude")
    assert (len(human), len(claude)) == (5, 39)
    assert set(human) | set(claude) == set(evaluate.select_bugs(None)) and not set(human) & set(claude)
    sel = evaluate.select_bugs("maxsub,synth_boxes", "human")   # maxsub's bugs are all Claude-written
    assert sel and {root.name for root, _ in sel} == {"synth_boxes"}
    with pytest.raises(SystemExit, match="with origin human"):
        evaluate.select_bugs("maxsub/overflow", "human")


def test_cli_remaining_counts_without_running(recorded, monkeypatch, capsys):
    d, _ = recorded   # 3 bugs x (3 stress arms x 2 + 2 LLM arms x 2) = 30 runs
    monkeypatch.setattr(evaluate, "evaluate", lambda *a, **k: pytest.fail("--remaining started an eval"))
    monkeypatch.setattr(evaluate, "git_state", lambda: pytest.fail("--remaining needs no git state"))
    base = ["--bugs", SLICE, "--stress-repeats", "2", "--out", str(d / "run1"), "--remaining"]
    assert evaluate.main(base + ["--llm-repeats", "2"]) == 0
    assert capsys.readouterr().out.strip() == "done 30 / total 30 / remaining 0"
    assert evaluate.main(base + ["--llm-repeats", "3"]) == 0   # one more run per bug and LLM arm
    assert capsys.readouterr().out.strip() == "done 30 / total 36 / remaining 6"
    assert evaluate.main(base + ["--llm-repeats", "2", "--arms", "llm-params", "--origin", "claude"]) == 0
    assert capsys.readouterr().out.strip() == "done 6 / total 6 / remaining 0"


def test_cli_resume_refuses_another_commit(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(evaluate, "evaluate", lambda *a, **k: calls.append(k) or [])
    out = tmp_path / "run"
    argv = ["--arms", "random-tiny", "--bugs", "maxsub/overflow", "--out", str(out)]
    head = lambda c: monkeypatch.setattr(evaluate, "git_state", lambda: (c * 40, [], []))
    head("a")
    assert evaluate.main(argv) == 0 and (out / "commit").read_text() == "a" * 40 + "\n"
    head("b")
    with pytest.raises(SystemExit) as e:
        evaluate.main(argv + ["--resume"])
    assert e.value.code == 2 and len(calls) == 1
    assert "started at commit aaaaaaaaaaaa but HEAD is bbbbbbbbbbbb" in capsys.readouterr().err
    head("a")
    assert evaluate.main(argv + ["--resume"]) == 0 and len(calls) == 2 and calls[1]["origin"] is None
    head("b")   # a fresh (not resumed) run in that dir starts over, and belongs to the new commit
    assert evaluate.main(argv + ["--origin", "claude"]) == 0 and calls[2]["origin"] == "claude"
    assert (out / "commit").read_text() == "b" * 40 + "\n"


def test_resumed_summary_shows_every_arm_in_the_journal(recorded, tmp_path):
    d, _ = recorded
    out = tmp_path / "resumed"
    out.mkdir()
    shutil.copy(d / "run1" / "rows.jsonl", out / "rows.jsonl")
    evaluate.evaluate(out, None, bugs=SLICE, arms=("random-tiny",), stress_repeats=2, log=lambda s: None,
                      resume=True)
    header = next(line for line in (out / "summary.md").read_text().splitlines() if "| random-tiny |" in line)
    assert all(f"| {a} " in header for a in ARMS)
    assert len(list(csv.DictReader(open(out / "results.csv")))) == 30
