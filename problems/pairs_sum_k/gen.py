import random

N_MAX = 200_000
K_MAX = 2 * 10**9
SLUG = "pairs_sum_k"


def gen(seed: int, size: str) -> str:
    rng = random.Random(f"pairs_sum_k-{seed}-{size}")
    if size == "tiny":
        n, bound = rng.randint(1, 8), 10
    elif size == "small":
        n, bound = rng.randint(1, 50), rng.choice([10, 1000, 10**9])
    elif size == "max":
        n, bound = N_MAX, rng.choice([1000, 10**9])
    else:
        raise ValueError(f"unknown size {size!r}")
    a = [rng.randint(-bound, bound) for _ in range(n)]
    # A uniformly random k almost never has a pair, so half the time k is the sum of two elements.
    if n >= 2 and rng.random() < 0.5:
        i, j = rng.sample(range(n), 2)
        k = a[i] + a[j]
    else:
        k = rng.randint(-min(2 * bound, K_MAX), min(2 * bound, K_MAX))
    return f"{n} {k}\n{' '.join(map(str, a))}\n"


# --- parametric generator (nexus/params.py) -----------------------------------------------------------
from nexus.params import ARRAY_PATTERNS, PATTERN_DOC, ParamError, array, enum_spec, int_spec, rng_for  # noqa: E402

PARAMS = {
    "n": int_spec(1, N_MAX, 10, "array length"),
    "lo": int_spec(-10**9, 10**9, -10, "smallest value"),
    "hi": int_spec(-10**9, 10**9, 10, "largest value"),
    "pattern": enum_spec(ARRAY_PATTERNS, "random", PATTERN_DOC),
    "k_mode": enum_spec(("given", "pair_sum", "double_first"), "pair_sum",
                        "given: use k; pair_sum: k = a_i + a_j for two random indices (needs n >= 2); "
                        "double_first: k = 2 * a_1"),
    "k": int_spec(-K_MAX, K_MAX, 0, "the target sum, used when k_mode is given"),
}


def gen_params(seed: int, n: int, lo: int, hi: int, pattern: str, k_mode: str, k: int) -> str:
    rng = rng_for(SLUG, seed, dict(n=n, lo=lo, hi=hi, pattern=pattern, k_mode=k_mode, k=k))
    a = array(rng, n, lo, hi, pattern)
    if k_mode == "pair_sum":
        if n < 2:
            raise ParamError("k_mode pair_sum needs n >= 2")
        i, j = rng.sample(range(n), 2)
        k = a[i] + a[j]
    elif k_mode == "double_first":
        k = 2 * a[0]
    return f"{n} {k}\n{' '.join(map(str, a))}\n"
