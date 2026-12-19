"""Strict input parsing shared by problem validators (canonical integers only: no +5, 05, -0)."""

from __future__ import annotations

import re

_INT = re.compile(r"-?(?:0|[1-9][0-9]*)")
MAX_BYTES = 8_000_000


def ints(text: str) -> list[int]:
    if len(text) > MAX_BYTES:
        raise ValueError("input too large")
    out = []
    for tok in text.split():
        if not _INT.fullmatch(tok) or tok == "-0":
            raise ValueError(f"bad integer token {tok[:20]!r}")
        out.append(int(tok))
    return out


def check_range(name: str, v: int, lo: int, hi: int) -> None:
    if not lo <= v <= hi:
        raise ValueError(f"{name}={v} not in [{lo}, {hi}]")


def take(v: list[int], count: int, what: str) -> None:
    if len(v) != count:
        raise ValueError(f"expected {count} numbers in total ({what}), got {len(v)}")
