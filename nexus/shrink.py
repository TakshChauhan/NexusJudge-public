"""ddmin (Zeller & Hildebrandt, 2002) over a problem's input model.

ddmin returns a 1-minimal failing subsequence: removing any single item makes it pass (or invalid).
Worst case is O(n^2) tests, so a test budget is supported; on exhaustion it returns the best so far.
minimize_values then moves each integer toward 0 while the input still fails (0 first, then a binary search
on the magnitude), so 891621754 becomes the smallest value that still triggers the bug.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from nexus import verify
from nexus.judge import Compiled
from nexus.problem import Problem


class _BudgetExhausted(Exception):
    pass


@dataclass(frozen=True)
class ShrinkStats:
    tests: int        # distinct candidates actually tested
    exhausted: bool   # hit max_tests before reaching 1-minimality


def _split(items: list, n: int) -> list[list]:
    """n contiguous chunks whose sizes differ by at most one."""
    q, r = divmod(len(items), n)
    out, start = [], 0
    for i in range(n):
        end = start + q + (1 if i < r else 0)
        out.append(items[start:end])
        start = end
    return out


def ddmin(items: list, fails: Callable[[list], bool], max_tests: int | None = None) -> tuple[list, ShrinkStats]:
    """Minimize items while fails(items) stays True. Assumes fails(items) is True. Items must be hashable."""
    cache: dict[tuple, bool] = {}
    tests = 0

    def test(candidate: list) -> bool:
        nonlocal tests
        key = tuple(candidate)
        if key not in cache:
            if max_tests is not None and tests >= max_tests:
                raise _BudgetExhausted
            tests += 1
            cache[key] = fails(candidate)
        return cache[key]

    cur, n = list(items), 2
    try:
        while len(cur) >= 2:
            chunks = _split(cur, n)
            # 1. Reduce to a subset.
            subset = next((c for c in chunks if test(c)), None)
            if subset is not None:
                cur, n = subset, 2
                continue
            # 2. Reduce to a complement (identical to subsets when n == 2).
            if n > 2:
                complement = None
                for i in range(n):
                    comp = [x for j, c in enumerate(chunks) if j != i for x in c]
                    if test(comp):
                        complement = comp
                        break
                if complement is not None:
                    cur, n = complement, max(n - 1, 2)
                    continue
            # 3. Increase granularity, or stop at single items.
            if n >= len(cur):
                break
            n = min(2 * n, len(cur))
    except _BudgetExhausted:
        return cur, ShrinkStats(tests=tests, exhausted=True)
    return cur, ShrinkStats(tests=tests, exhausted=False)


def _leaves(items: list) -> list[tuple[int, int | None]]:
    """(item index, tuple index or None) of every int in items. Tags like "a" are left alone."""
    out = []
    for i, it in enumerate(items):
        if isinstance(it, int):
            out.append((i, None))
        elif isinstance(it, tuple):
            out.extend((i, j) for j, x in enumerate(it) if isinstance(x, int) and not isinstance(x, bool))
    return out


def _get(items: list, leaf: tuple[int, int | None]) -> int:
    i, j = leaf
    return items[i] if j is None else items[i][j]


def _set(items: list, leaf: tuple[int, int | None], v: int) -> list:
    i, j = leaf
    out = list(items)
    out[i] = v if j is None else items[i][:j] + (v,) + items[i][j + 1:]
    return out


def minimize_values(items: list, fails: Callable[[list], bool],
                    max_tests: int | None = None) -> tuple[list, ShrinkStats]:
    """Move each int leaf toward 0, one at a time, keeping fails(items) True. Assumes fails(items).
    Binary search assumes failure is monotone in |v|; when it isn't, the result still fails, it's just
    not the smallest value."""
    cache: dict[tuple, bool] = {}
    tests = 0

    def test(candidate: list) -> bool:
        nonlocal tests
        key = tuple(candidate)
        if key not in cache:
            if max_tests is not None and tests >= max_tests:
                raise _BudgetExhausted
            tests += 1
            cache[key] = fails(candidate)
        return cache[key]

    cur = list(items)
    try:
        for leaf in _leaves(cur):
            v = _get(cur, leaf)
            if v == 0:
                continue
            if test(_set(cur, leaf, 0)):
                cur = _set(cur, leaf, 0)
                continue
            sign, lo, hi = (1 if v > 0 else -1), 0, abs(v)  # |value| = lo passes, hi fails
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if test(_set(cur, leaf, sign * mid)):
                    hi = mid
                else:
                    lo = mid
            cur = _set(cur, leaf, sign * hi)
    except _BudgetExhausted:
        return cur, ShrinkStats(tests=tests, exhausted=True)
    return cur, ShrinkStats(tests=tests, exhausted=False)


def shrink_input(problem: Problem, sub: Compiled, text: str,
                 max_tests: int | None = 300) -> tuple[str, ShrinkStats]:
    """ddmin over problem.parse(text), then minimize_values; each pass gets max_tests. Every candidate goes
    through the full verification gate, so the validator is re-checked at each step and an invalid
    candidate (an unsorted array, l > r, ...) never counts as failing. A candidate must also keep the
    original verdict: shrinking an RE crash into a WA (an out-of-bounds write that now lands in mapped
    memory) would change what the finding shows."""
    target = verify.check(problem, sub, text).verdict

    def fails(items: list) -> bool:
        try:
            candidate = problem.render(items)
        except ValueError:  # the model can't render this subset (e.g. a required item was removed)
            return False
        c = verify.check(problem, sub, candidate)
        return c.failing and c.verdict == target

    items, stats = ddmin(problem.parse(text), fails, max_tests)
    items, vstats = minimize_values(items, fails, max_tests)
    return problem.render(items), ShrinkStats(tests=stats.tests + vstats.tests,
                                              exhausted=stats.exhausted or vstats.exhausted)
