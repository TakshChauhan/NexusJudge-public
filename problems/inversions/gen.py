import random

N_MAX = 200_000
SLUG = "inversions"


def gen(seed: int, size: str) -> str:
    rng = random.Random(f"inversions-{seed}-{size}")
    if size == "tiny":
        n, bound = rng.randint(1, 8), 10
    elif size == "small":
        n, bound = rng.randint(1, 50), rng.choice([10, 1000, 10**9])
    elif size == "max":
        n, bound = N_MAX, rng.choice([1000, 10**9])
    else:
        raise ValueError(f"unknown size {size!r}")
    a = [rng.randint(1, bound) for _ in range(n)]
    return f"{n}\n{' '.join(map(str, a))}\n"


# --- parametric generator (nexus/params.py) -----------------------------------------------------------
from nexus.params import PATTERN_DOC, array, enum_spec, int_spec, rng_for  # noqa: E402

PARAMS = {
    "n": int_spec(1, N_MAX, 10, "array length"),
    "lo": int_spec(1, 10**9, 1, "smallest value"),
    "hi": int_spec(1, 10**9, 10, "largest value"),
    # Values are >= 1 here, so zeros and all_negative can't apply.
    "pattern": enum_spec(("random", "all_equal", "sorted", "reverse", "alternating"), "random", PATTERN_DOC),
}


def gen_params(seed: int, n: int, lo: int, hi: int, pattern: str) -> str:
    rng = rng_for(SLUG, seed, dict(n=n, lo=lo, hi=hi, pattern=pattern))
    a = array(rng, n, lo, hi, pattern)
    return f"{n}\n{' '.join(map(str, a))}\n"
