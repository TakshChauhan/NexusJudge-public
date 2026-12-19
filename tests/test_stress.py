"""Stress + shrink on every hand-written bug. Each bug's `stress` label in bugs.yaml must match reality:
small  -> the mixed arm (tiny+small, 1000 attempts) finds it
max    -> the mixed arm misses it, the max arm (20 attempts) finds it
missed -> both arms miss it, and its hand-written witness tests fail it
Any bug that names witness tests must fail every one of them, whatever its label.
"""

import pytest

from nexus import verify
from nexus.stress import ARMS, Finding, stress
from tests.problem_set import suite_problems

BUGS = [(root.name, str(b.relative_to(root / "bugs").with_suffix("")))
        for root in suite_problems() for b in sorted((root / "bugs").rglob("*.c*"))]
CONTRACT_4_KEYS = {"problem", "submission", "finder", "input", "minimized_input", "expected", "got",
                   "verdict", "attempts", "llm_calls", "seconds", "shrink_unstable"}


@pytest.mark.parametrize("slug,name", BUGS, ids=[f"{s}/{n}" for s, n in BUGS])
def test_bug_matches_label(problems, slug, name):
    p = problems[slug]
    bug = p.bugs[name]
    for stem in bug.witness:
        c = verify.check(p, p.compiled(bug.path), p.test_input(stem))
        assert c.failing, f"witness {stem} does not fail it"
    if bug.hack_input:  # CodeHacks: the human hack is a valid input and the gate marks the bug failing on it
        hack = bug.hack_input.read_text()
        p.validate(hack)
        assert verify.check(p, p.compiled(bug.path), hack).failing, "hack_input.txt doesn't fail the bug"
    sizes, budget = ARMS["mixed"]
    mixed = stress(p, bug.path, sizes=sizes, budget=budget)
    if bug.stress == "small":
        f = mixed.finding
        assert f is not None, f"label says small, but {budget} mixed attempts missed it"
        assert set(f.to_dict()) == CONTRACT_4_KEYS and f.finder == "stress" and f.llm_calls == 0
        # The finding passes the gate, on both the original and the minimized input.
        for text in (f.input, f.minimized_input):
            p.validate(text)
            assert verify.check(p, p.compiled(bug.path), text).failing
        assert mixed.minimized_items <= mixed.original_items
        assert len(f.minimized_input) <= len(f.input)
        return

    assert mixed.finding is None, f"label says {bug.stress}, but mixed found it: {mixed.finding.minimized_input!r}"
    sizes, budget = ARMS["max"]
    big = stress(p, bug.path, sizes=sizes, budget=budget, shrink=False)
    if bug.stress == "max":
        assert big.finding is not None, "label says max, but the max arm missed it"
    else:
        assert big.finding is None, "label says missed, but the max arm found it"
        assert bug.witness, "a missed bug needs a witness among the fixed tests"


def test_ub_crash_is_re_not_mle(problems):
    # Regression: this out-of-bounds read sometimes succeeds under ASLR at 4x memory.
    # "Rerun OK" used to mean MLE; now MLE needs RSS evidence.
    p = problems["inversions"]
    f = stress(p, p.bugs["bit_no_compress"].path, sizes=("tiny", "small"), budget=1000).finding
    assert f.verdict == "RE", f
    # Shrinking keeps the verdict: shrinking values toward 1e6+1 used to turn the crash into garbage output (WA).
    assert verify.check(p, p.compiled(p.bugs["bit_no_compress"].path), f.minimized_input).verdict == "RE"


def test_finding_is_json_serializable(problems):
    import json
    p = problems["maxsub"]
    f = stress(p, p.bugs["overflow"].path).finding
    assert isinstance(f, Finding)
    assert json.loads(json.dumps(f.to_dict()))["verdict"] == "WA"


def test_unstable_shrink_keeps_verified_unshrunk_finding(problems, monkeypatch):
    """UB can make the shrunk input pass or change verdict on re-check. That must not crash: the verified
    original is kept as the minimized input and the finding is marked shrink_unstable."""
    from nexus import stress as stress_mod

    p = problems["maxsub"]
    sub = p.compiled(p.bugs["overflow"].path)
    text = "3\n900000000 900000000 900000000\n"
    c = verify.check(p, sub, text)
    assert c.failing and c.verdict == "WA"
    real_check = verify.check
    monkeypatch.setattr(stress_mod, "shrink_input", lambda *a, **k: ("1\n900000000\n", None))
    monkeypatch.setattr(stress_mod.verify, "check", lambda pr, s, t: verify.Check(failing=True, verdict="RE")
                        if t == "1\n900000000\n" else real_check(pr, s, t))
    minimized, mc, _, unstable = stress_mod.shrink_failure(p, sub, text, c)
    assert unstable and minimized == text and mc is c
    monkeypatch.setattr(stress_mod.verify, "check", lambda pr, s, t: verify.Check(failing=False)
                        if t == "1\n900000000\n" else real_check(pr, s, t))
    assert stress_mod.shrink_failure(p, sub, text, c)[3]
    monkeypatch.undo()
    minimized, mc, _, unstable = stress_mod.shrink_failure(p, sub, text, c)
    assert not unstable and mc.verdict == "WA" and len(minimized) <= len(text)


def test_shrink_flaky_on_a_later_recheck_is_unstable(problems, monkeypatch):
    """A shrunk input that flips verdict only on its 3rd re-check (UB under ASLR) is still caught."""
    from nexus import stress as stress_mod

    p = problems["maxsub"]
    sub = p.compiled(p.bugs["overflow"].path)
    text = "3\n900000000 900000000 900000000\n"
    c = verify.check(p, sub, text)
    real_check, calls = verify.check, []

    def flaky(pr, s, t):
        if t != "1\n900000000\n":
            return real_check(pr, s, t)
        calls.append(t)
        return verify.Check(failing=True, verdict="RE" if len(calls) == 3 else "WA")
    monkeypatch.setattr(stress_mod, "shrink_input", lambda *a, **k: ("1\n900000000\n", None))
    monkeypatch.setattr(stress_mod.verify, "check", flaky)
    minimized, mc, _, unstable = stress_mod.shrink_failure(p, sub, text, c)
    assert unstable and minimized == text and mc is c and len(calls) == 3
