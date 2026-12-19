"""Mechanical single-edit mutants of a reference solution (docs/ARCHITECTURE.md, Evaluation).

Rules match spaced binary operators only (` < `, ` + 1`), so `#include <...>`, `<<`, `vector<int>`
and unary minus are never touched. Refs are written in that spaced style. Mutants that don't compile,
or that are equivalent to ref, are filtered later (equivalence by 10,000 stress tests in M3).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

RULES: list[tuple[str, re.Pattern, str]] = [
    ("lt->le", re.compile(r"(?<= )<(?= )"), "<="),
    ("le->lt", re.compile(r"(?<= )<=(?= )"), "<"),
    ("gt->ge", re.compile(r"(?<= )>(?= )"), ">="),
    ("ge->gt", re.compile(r"(?<= )>=(?= )"), ">"),
    ("ll->int", re.compile(r"\blong long\b"), "int"),
    ("drop+1", re.compile(r" \+ 1\b"), ""),
    ("drop-1", re.compile(r" - 1\b"), ""),
]


@dataclass(frozen=True)
class Mutant:
    id: str        # rule@line:col, unique per source
    rule: str
    line: int
    source: str


def _mutable(line: str) -> bool:
    s = line.lstrip()
    return not (s.startswith("#") or s.startswith("//"))


def mutants(source: str) -> list[Mutant]:
    out = []
    lines = source.split("\n")
    offsets = [0]
    for ln in lines:
        offsets.append(offsets[-1] + len(ln) + 1)
    for rule, pat, repl in RULES:
        for m in pat.finditer(source):
            lineno = next(i for i in range(len(lines)) if offsets[i + 1] > m.start())
            if not _mutable(lines[lineno]):
                continue
            col = m.start() - offsets[lineno]
            out.append(Mutant(id=f"{rule}@{lineno + 1}:{col + 1}", rule=rule, line=lineno + 1,
                              source=source[:m.start()] + repl + source[m.end():]))
    return out


def write_mutants(ref: Path, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for m in mutants(ref.read_text()):
        p = out_dir / (m.id.replace("@", "_at_").replace(":", "_").replace(">", "").replace("+", "plus") + ".cpp")
        p.write_text(m.source)
        paths.append(p)
    return paths


if __name__ == "__main__":
    # python -m nexus.mutate problems/<slug> [out_dir]   (default: build/mutants/<slug>)
    root = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("build/mutants") / root.name
    for p in write_mutants(root / "ref.cpp", out):
        print(p)
