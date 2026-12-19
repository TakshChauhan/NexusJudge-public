import re

_INT = re.compile(r"-?(?:0|[1-9][0-9]*)")
MAX_BYTES = 8_000_000


def _ints(text: str) -> list[int]:
    if len(text) > MAX_BYTES:
        raise ValueError("input too large")
    out = []
    for tok in text.split():
        if not _INT.fullmatch(tok) or tok == "-0":
            raise ValueError(f"bad integer token {tok[:20]!r}")
        out.append(int(tok))
    return out


def validate(text: str) -> None:
    v = _ints(text)
    if len(v) < 2:
        raise ValueError("missing n q")
    n, q = v[0], v[1]
    if not 1 <= n <= 200_000 or not 1 <= q <= 200_000:
        raise ValueError(f"n={n}, q={q} not in [1, 200000]")
    if len(v) != 2 + n + q:
        raise ValueError(f"expected {n + q} numbers after n q, got {len(v) - 2}")
    a = v[2:2 + n]
    for i, x in enumerate(v[2:], 1):
        if not -10**9 <= x <= 10**9:
            raise ValueError(f"value #{i} = {x} out of range")
    for i in range(1, n):
        if a[i - 1] > a[i]:
            raise ValueError(f"a is not non-decreasing at index {i + 1}")
