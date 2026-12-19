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
    if not v:
        raise ValueError("empty input")
    n = v[0]
    if not 1 <= n <= 200_000:
        raise ValueError(f"n={n} not in [1, 200000]")
    if len(v) != 1 + n:
        raise ValueError(f"expected {n} values after n, got {len(v) - 1}")
    for i, x in enumerate(v[1:], 1):
        if not -10**9 <= x <= 10**9:
            raise ValueError(f"a_{i}={x} out of range")
