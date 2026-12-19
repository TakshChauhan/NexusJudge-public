import random

N_MAX = 200_000
SLUG = "lower_bound"


def gen(seed: int, size: str) -> str:
    rng = random.Random(f"lower_bound-{seed}-{size}")
    if size == "tiny":
        n, q, bound = rng.randint(1, 8), rng.randint(1, 8), 10
    elif size == "small":
        n, q, bound = rng.randint(1, 50), rng.randint(1, 50), rng.choice([10, 1000, 10**9])
    elif size == "max":
        n, q, bound = N_MAX, N_MAX, rng.choice([1000, 10**9])
    else:
        raise ValueError(f"unknown size {size!r}")
    a = sorted(rng.randint(-bound, bound) for _ in range(n))
    # Half the queries hit existing values, so equality is exercised.
    xs = [rng.choice(a) if rng.random() < 0.5 else rng.randint(-bound, bound) for _ in range(q)]
    return f"{n} {q}\n{' '.join(map(str, a))}\n{' '.join(map(str, xs))}\n"


# --- parametric generator (nexus/params.py) -----------------------------------------------------------
from nexus.params import PATTERN_DOC, ParamError, array, enum_spec, int_spec, rng_for  # noqa: E402

PARAMS = {
    "n": int_spec(1, N_MAX, 10, "array length"),
    "q": int_spec(1, N_MAX, 10, "number of queries"),
    "lo": int_spec(-10**9, 10**9, -10, "smallest array value"),
    "hi": int_spec(-10**9, 10**9, 10, "largest array value"),
    # a must be non-decreasing: every pattern is sorted afterwards, so reverse/alternating are left out.
    "pattern": enum_spec(("random", "all_equal", "zeros", "all_negative"), "random",
                         PATTERN_DOC + " (the array is always sorted afterwards)"),
    "query": enum_spec(("random", "existing", "all_qlo", "all_qhi"), "random",
                       "random: uniform in [qlo, qhi]; existing: values taken from a; all_qlo / all_qhi: every "
                       "query equals qlo / qhi"),
    "qlo": int_spec(-10**9, 10**9, -10, "smallest query value"),
    "qhi": int_spec(-10**9, 10**9, 10, "largest query value"),
}


def gen_params(seed: int, n: int, q: int, lo: int, hi: int, pattern: str, query: str, qlo: int, qhi: int) -> str:
    rng = rng_for(SLUG, seed, dict(n=n, q=q, lo=lo, hi=hi, pattern=pattern, query=query, qlo=qlo, qhi=qhi))
    a = sorted(array(rng, n, lo, hi, pattern))
    if qlo > qhi:
        raise ParamError(f"qlo={qlo} > qhi={qhi}")
    if query == "random":
        xs = [rng.randint(qlo, qhi) for _ in range(q)]
    elif query == "existing":
        xs = [rng.choice(a) for _ in range(q)]
    else:
        xs = [qlo if query == "all_qlo" else qhi] * q
    return f"{n} {q}\n{' '.join(map(str, a))}\n{' '.join(map(str, xs))}\n"
