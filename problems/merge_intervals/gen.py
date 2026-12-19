import random

N_MAX = 200_000
SLUG = "merge_intervals"


def gen(seed: int, size: str) -> str:
    rng = random.Random(f"merge_intervals-{seed}-{size}")
    if size == "tiny":
        n, bound = rng.randint(1, 8), 10
    elif size == "small":
        n, bound = rng.randint(1, 50), rng.choice([10, 1000, 10**9])
    elif size == "max":
        n, bound = N_MAX, rng.choice([10**6, 10**9])
    else:
        raise ValueError(f"unknown size {size!r}")
    # Interval lengths up to ~bound/n keep a mix of overlapping and separate intervals.
    max_len = max(1, 2 * bound // n)
    lines = []
    for _ in range(n):
        l = rng.randint(0, bound)
        r = min(bound, l + rng.randint(0, max_len))
        lines.append(f"{l} {r}")
    return f"{n}\n" + "\n".join(lines) + "\n"


# --- parametric generator (nexus/params.py) -----------------------------------------------------------
from nexus.params import ParamError, enum_spec, int_spec, rng_for  # noqa: E402

PARAMS = {
    "n": int_spec(1, N_MAX, 10, "number of intervals"),
    "lo": int_spec(0, 10**9, 0, "smallest coordinate"),
    "hi": int_spec(0, 10**9, 10, "largest coordinate"),
    "max_len": int_spec(0, 10**9, 3, "largest r - l"),
    "pattern": enum_spec(("random", "all_equal", "disjoint", "nested", "touching_chain", "sorted"), "random",
                         "random: l uniform in [lo, hi], r = min(hi, l + U[0, max_len]); all_equal: one interval "
                         "repeated; disjoint: n separated intervals spread over [lo, hi]; nested: [lo+i, hi-i]; "
                         "touching_chain: each interval starts where the previous ends; sorted: random, sorted "
                         "by l. All but sorted are shuffled."),
}


def gen_params(seed: int, n: int, lo: int, hi: int, max_len: int, pattern: str) -> str:
    rng = rng_for(SLUG, seed, dict(n=n, lo=lo, hi=hi, max_len=max_len, pattern=pattern))
    if lo > hi:
        raise ParamError(f"lo={lo} > hi={hi}")
    span = hi - lo
    if pattern in ("random", "sorted"):
        iv = []
        for _ in range(n):
            l = rng.randint(lo, hi)
            iv.append((l, min(hi, l + rng.randint(0, max_len))))
        if pattern == "sorted":
            iv.sort()
    elif pattern == "all_equal":
        l = rng.randint(lo, hi)
        iv = [(l, min(hi, l + max_len))] * n
    elif pattern == "disjoint":
        step = (span + 1) // n
        if step < 2:
            raise ParamError(f"disjoint needs (hi - lo + 1) / n >= 2, got {step}")
        iv = [(lo + i * step, lo + i * step + min(max_len, step - 2)) for i in range(n)]
    elif pattern == "nested":
        if span < 2 * (n - 1):
            raise ParamError(f"nested needs hi - lo >= 2(n-1) = {2 * (n - 1)}")
        iv = [(lo + i, hi - i) for i in range(n)]
    else:  # touching_chain
        ln = max(1, min(max_len, span // n))
        if ln * n > span:
            raise ParamError(f"touching_chain needs hi - lo >= n = {n}")
        iv = [(lo + i * ln, lo + (i + 1) * ln) for i in range(n)]
    if pattern != "sorted":
        rng.shuffle(iv)
    return f"{n}\n" + "".join(f"{l} {r}\n" for l, r in iv)
