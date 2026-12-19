"""The verification gate. A failure counts only if (docs/ARCHITECTURE.md, contract 4):
validator(input) passes, ref(input) is OK, and the submission's verdict on input is not AC.

Stress, the shrinker and (in M3) the LLM agent all go through check(); nothing else decides a finding.
"""

from __future__ import annotations

from dataclasses import dataclass

from nexus import judge
from nexus.problem import Problem, ProblemError


@dataclass(frozen=True)
class Check:
    failing: bool
    reason: str = ""          # why not failing: "invalid: ...", or "" when the submission passed
    verdict: str | None = None
    expected: str | None = None
    got: str | None = None


def check(problem: Problem, sub: judge.Compiled, text: str) -> Check:
    try:
        problem.validate(text)
    except Exception as e:  # validator reasons are free-form; any exception means invalid
        return Check(failing=False, reason=f"invalid: {e}")

    status, expected = problem.ref_output(text)
    if status != "OK":
        # A valid input the reference can't handle is a broken problem, never a finding.
        raise ProblemError(f"{problem.slug}: ref {status} on a valid input ({len(text)} bytes)")

    inp = problem.write_input(text, "check.in")
    ans = problem.scratch / "check.ans"
    ans.write_bytes(expected)
    t = judge.judge_test(sub.exe, inp, ans, problem.limits, sub.workdir)
    if t.verdict == "IE":
        raise RuntimeError(f"engine failure while checking: {t.result}")
    return Check(failing=t.verdict != "AC", verdict=t.verdict,
                 expected=expected.decode(errors="replace"),
                 got=t.stdout.decode(errors="replace"))
