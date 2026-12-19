"""Random stress testing: gen → validate → ref vs submission → shrink → finding (contract 4).

    python -m nexus.stress problems/maxsub problems/maxsub/bugs/overflow.cpp [--sizes tiny,small]
    python -m nexus.stress --table [--out runs/stress-table.md]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from nexus import verify
from nexus.judge import REPO
from nexus.problem import Problem, ProblemError, all_problems
from nexus.shrink import ShrinkStats, shrink_input

ARMS = {  # name -> (sizes cycled through, attempt budget). Same seeds for every bug.
    "tiny": (("tiny",), 1000),
    "mixed": (("tiny", "small"), 1000),
    "max": (("max",), 20),
}
SHRINK_ITEMS_TLE_LIMIT = 1000  # TLE on a big input is size-dependent: shrinking it is slow and pointless
SHRINK_STABILITY_CHECKS = 5  # re-runs of a shrunk input: value shrinking can stop right where UB starts
                             # flipping (RE on one run, WA on the next, by ASLR layout)


@dataclass(frozen=True)
class Finding:
    problem: str
    submission: str
    finder: str
    input: str
    minimized_input: str
    expected: str
    got: str
    verdict: str
    attempts: int
    llm_calls: int
    seconds: float
    shrink_unstable: bool = False  # the shrunk input didn't reproduce the verdict (UB); minimized == input

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Outcome:
    finding: Finding | None
    attempts: int                    # executions of the submission on generated inputs
    seconds: float
    shrink: ShrinkStats | None = None
    original_items: int = 0
    minimized_items: int = 0


def stress(problem: Problem, sub_src: Path | str, *, sizes=("tiny", "small"), budget: int = 1000,
           seed: int = 0, shrink: bool = True, max_shrink_tests: int | None = 300) -> Outcome:
    sub = problem.compiled(sub_src)
    start = time.monotonic()
    for attempt in range(1, budget + 1):
        size = sizes[(attempt - 1) % len(sizes)]
        text = problem.gen(seed + attempt - 1, size)
        c = verify.check(problem, sub, text)
        if c.reason.startswith("invalid"):
            raise ProblemError(f"{problem.slug}: gen({seed + attempt - 1}, {size!r}) is invalid: {c.reason}")
        if not c.failing:
            continue

        minimized, mc, stats, unstable = shrink_failure(problem, sub, text, c, shrink, max_shrink_tests)
        seconds = round(time.monotonic() - start, 3)
        finding = Finding(problem=problem.slug, submission=submission_name(problem, sub_src), finder="stress",
                          input=text, minimized_input=minimized, expected=mc.expected, got=mc.got,
                          verdict=mc.verdict, attempts=attempt, llm_calls=0, seconds=seconds,
                          shrink_unstable=unstable)
        return Outcome(finding=finding, attempts=attempt, seconds=seconds, shrink=stats,
                       original_items=len(problem.parse(text)), minimized_items=len(problem.parse(minimized)))
    return Outcome(finding=None, attempts=budget, seconds=round(time.monotonic() - start, 3))


def shrink_failure(problem: Problem, sub, text: str, c: verify.Check, shrink: bool = True,
                   max_shrink_tests: int | None = 300) -> tuple[str, verify.Check, ShrinkStats | None, bool]:
    """Shrink a verified failing input (keeping its verdict) and re-verify the result. Shared by stress and
    the LLM agent so both finders report minimized inputs the same way.

    Returns (minimized, its check, stats, unstable). The shrunk input is re-checked SHRINK_STABILITY_CHECKS
    times. If any re-check passes or gives a different verdict (undefined behaviour can flip RE <-> WA between
    runs), the verified unshrunk input is kept as the minimized one and unstable is True: the finding is still
    valid, just not minimized. This makes most UB findings reproducible, not all: a flaky input can look
    stable for 5 runs."""
    if not shrink or (c.verdict == "TLE" and len(problem.parse(text)) > SHRINK_ITEMS_TLE_LIMIT):
        return text, c, None, False
    minimized, stats = shrink_input(problem, sub, text, max_shrink_tests)
    for _ in range(SHRINK_STABILITY_CHECKS):
        mc = verify.check(problem, sub, minimized)  # re-verify: same gate as the original
        if not (mc.failing and mc.verdict == c.verdict):
            return text, c, stats, True
    return minimized, mc, stats, False


def submission_name(problem: Problem, sub_src: Path | str) -> str:
    try:
        return str(Path(sub_src).resolve().relative_to(problem.root))
    except ValueError:
        return str(sub_src)


def fixed_test_failures(problem: Problem, sub_src: Path | str) -> list[str]:
    """Names of the problem's fixed tests the submission fails (through the same gate)."""
    sub = problem.compiled(sub_src)
    return [inp.stem for inp, _ in problem.fixed_tests()
            if verify.check(problem, sub, inp.read_text()).failing]


def _cell(o: Outcome) -> str:
    return f"{o.attempts}" if o.finding else "—"


def table(out: Path | None) -> str:
    lines = ["| problem | bug | origin | category | label | tiny | mixed | max | verdict | items orig → min "
             "| shrink tests | fixed tests failed |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for root in all_problems():
        with Problem(root) as p:
            for bug in p.bugs.values():
                res = {}
                for arm, (sizes, budget) in ARMS.items():
                    # Shrink only in the mixed arm (the one the acceptance check is about).
                    res[arm] = stress(p, bug.path, sizes=sizes, budget=budget, shrink=arm == "mixed")
                    print(f"{p.slug}/{bug.name} {arm}: {_cell(res[arm])}", file=sys.stderr)
                m = res["mixed"]
                verdict = m.finding.verdict if m.finding else (
                    res["max"].finding.verdict if res["max"].finding else "—")
                sizes_cell = f"{m.original_items} → {m.minimized_items}" if m.finding else "—"
                shrink_cell = (f"{m.shrink.tests}{' (budget)' if m.shrink.exhausted else ''}"
                               if m.shrink else "—")
                fixed = fixed_test_failures(p, bug.path)
                lines.append(f"| {p.slug} | {bug.name} | {bug.origin} | {bug.category} | {bug.stress} "
                             f"| {_cell(res['tiny'])} "
                             f"| {_cell(res['mixed'])} | {_cell(res['max'])} | {verdict} | {sizes_cell} "
                             f"| {shrink_cell} | {', '.join(fixed) or '—'} |")
    text = "\n".join(lines) + "\n"
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nexus.stress")
    ap.add_argument("problem", nargs="?")
    ap.add_argument("submission", nargs="?")
    ap.add_argument("--sizes", default="tiny,small")
    ap.add_argument("--budget", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--table", action="store_true", help="run every bug of every problem on all arms")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if a.table:
        print(table(a.out))
        return 0
    if not (a.problem and a.submission):
        ap.error("problem and submission are required (or --table)")
    with Problem(a.problem) as p:
        o = stress(p, a.submission, sizes=tuple(a.sizes.split(",")), budget=a.budget, seed=a.seed)
        if o.finding is None:
            print(json.dumps({"problem": p.slug, "finding": None, "attempts": o.attempts}))
            return 1
        print(json.dumps(o.finding.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
