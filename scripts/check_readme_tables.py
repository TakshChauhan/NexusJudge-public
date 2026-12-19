"""Checks that every results table in the README appears verbatim in a generated analysis.

    python scripts/check_readme_tables.py README.md runs/m3b-replay/analysis.md

The README's tables between `<!-- generated:begin -->` and `<!-- generated:end -->` are copied from
`python -m nexus.analyze` output. Each one must appear in GENERATED as the same consecutive lines. For a table
that doesn't, the closest generated table is shown as a unified diff. Exit 0 when all match, 1 otherwise.
Standard library only.
"""

from __future__ import annotations

import difflib
import sys
from pathlib import Path


def tables(lines: list[str]) -> list[list[str]]:
    """Runs of consecutive lines starting with '|'."""
    out, cur = [], []
    for line in lines + [""]:
        if line.startswith("|"):
            cur.append(line)
        elif cur:
            out.append(cur)
            cur = []
    return out


def readme_tables(text: str) -> list[list[str]]:
    begin, end = "<!-- generated:begin -->", "<!-- generated:end -->"
    if text.count(begin) != 1 or text.count(end) != 1:
        raise SystemExit(f"README needs exactly one {begin} ... {end} block")
    return tables(text.split(begin)[1].split(end)[0].splitlines())


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        raise SystemExit(__doc__)
    want = readme_tables(Path(argv[0]).read_text())
    have = tables(Path(argv[1]).read_text().splitlines())
    bad = 0
    for t in want:
        label = f"{t[0][:70]} ... ({len(t) - 2} rows)"
        if t in have:
            print(f"match  {label}")
            continue
        bad += 1
        closest = max(have, key=lambda h: difflib.SequenceMatcher(None, t, h).ratio())
        print(f"DIFF   {label}")
        sys.stdout.writelines(difflib.unified_diff([x + "\n" for x in t], [x + "\n" for x in closest],
                                                   "README", "generated"))
    print(f"{len(want) - bad}/{len(want)} README tables match {argv[1]}")
    return 1 if bad or not want else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
