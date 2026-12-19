import random

V_MAX = 2 * 10**9
SLUG = "synth_boxes"


def gen(seed: int, size: str) -> str:
    rng = random.Random(f"{SLUG}-{seed}-{size}")
    if size == "tiny":
        n, k = rng.randint(1, 20), rng.randint(1, 8)
    elif size == "small":
        n, k = rng.randint(1, 5000), rng.randint(1, rng.choice([10, 100, 5000]))
    elif size == "max":
        n, k = rng.randint(V_MAX // 2, V_MAX), rng.randint(1, V_MAX)
    else:
        raise ValueError(f"unknown size {size!r}")
    return f"{n}\n{k}\n"


# --- parametric generator (nexus/params.py) -----------------------------------------------------------
from nexus.params import enum_spec, int_spec  # noqa: E402

PARAMS = {
    "n": int_spec(1, V_MAX, 7, "number of items"),
    "k": int_spec(1, V_MAX, 3, "box size, used when k_mode is given"),
    "k_mode": enum_spec(("given", "equal_n"), "given", "given: use k; equal_n: k = n"),
}


def gen_params(seed: int, n: int, k: int, k_mode: str) -> str:
    return f"{n}\n{n if k_mode == 'equal_n' else k}\n"
