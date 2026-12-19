"""Checks that this tree ships only our own material. Run from the repo root:

    python scripts/verify_public_tree.py

- problems/: every bug has origin claude (or human, for submissions you add yourself), and no problem or bug
  carries a dataset source;
- results/m3b-public-replay.tar.xz: checksums match, there are no unexpected members, every recorded prompt is
  about a shipped bug, and every row and finding belongs to one;
- no text file contains a home-directory path or something shaped like a Google API key.

Prints the problems found; exit 0 when there are none, 1 otherwise.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sys
import tarfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from nexus.agent import strip_comments, sub_id  # noqa: E402

SKIP_DIRS = {".git", ".venv", "build", "runs", "data", "__pycache__", ".pytest_cache"}
MEMBER = re.compile(r"m3b-public/(llm_cache/[0-9a-f]{64}\.json|run/(rows|findings)\.jsonl|run/results\.csv"
                    r"|PROVENANCE\.md|SHA256SUMS)")
HOME_PATH = re.compile(r"/Users/(?!someone\b|<)[A-Za-z0-9._-]+|/home/(?!<)[A-Za-z0-9._-]+")
API_KEY = re.compile(r"AIza[0-9A-Za-z_-]{35}")


def shipped(root: Path) -> tuple[set[tuple[str, str]], set[str], list[str]]:
    """-> ((problem, bug) of every shipped bug, their neutral prompt ids, problems found)."""
    bugs, ids, bad = set(), set(), []
    for p in sorted(x for x in (root / "problems").iterdir() if (x / "problem.yaml").is_file()):
        meta = yaml.safe_load((p / "problem.yaml").read_text())
        if meta.get("source") or meta.get("url"):
            bad.append(f"{p.name}: problem.yaml names a dataset source")
        for name, f in (yaml.safe_load((p / "bugs.yaml").read_text()) or {}).items():
            if f.get("origin") not in ("claude", "human") or f.get("source"):
                bad.append(f"{p.name}/{name}: origin {f.get('origin')}, source {f.get('source')}")
            bugs.add((p.name, name))
            for src in (p / "bugs").glob(f"{name}.c*"):
                ids.add(sub_id(strip_comments(src.read_text())))
    return bugs, ids, bad


def check_bundle(path: Path, bugs: set, ids: set) -> list[str]:
    bad, files = [], {}
    with tarfile.open(path) as tar:
        for m in tar:
            if m.isdir():
                continue
            if not m.isfile() or not MEMBER.fullmatch(m.name):
                bad.append(f"bundle: unexpected member {m.name}")
                continue
            files[m.name.split("/", 1)[1]] = tar.extractfile(m).read()
    sums = "".join(f"{hashlib.sha256(b).hexdigest()}  {n}\n" for n, b in sorted(files.items()) if n != "SHA256SUMS")
    if files.get("SHA256SUMS", b"").decode() != sums:
        bad.append("bundle: SHA256SUMS does not match the members")
    for name, data in files.items():
        if name.startswith("llm_cache/"):
            text = "\n".join(m["content"] for m in json.loads(data)["request"]["messages"])
            found = set(re.findall(r"\bsub_[0-9a-f]{10}\b", text))
            if not found or not found <= ids:
                bad.append(f"bundle: {name} is about {sorted(found) or 'no submission'}, not a shipped bug")
    entries = [json.loads(x)["row"] for x in files.get("run/rows.jsonl", b"").splitlines()]
    entries += list(csv.DictReader(io.StringIO(files.get("run/results.csv", b"").decode())))
    keys = {(r["problem"], r["bug"]) for r in entries}
    for x in files.get("run/findings.jsonl", b"").splitlines():
        f = json.loads(x)
        keys.add((f["problem"], Path(f["submission"]).stem))
    return bad + [f"bundle: {p}/{b} is not a shipped bug" for p, b in sorted(keys - bugs)]


def check_text(root: Path) -> list[str]:
    bad = []
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        if not f.is_file() or SKIP_DIRS & set(rel.parts) or f.suffix in (".xz", ".pyc"):
            continue
        text = f.read_text(errors="replace")
        bad += [f"{rel}: home path {m.group()}" for m in HOME_PATH.finditer(text)]
        bad += [f"{rel}: looks like an API key" for _ in API_KEY.finditer(text)]
    return bad


def check(root: Path) -> list[str]:
    bugs, ids, bad = shipped(root)
    for bundle in sorted((root / "results").glob("*.tar.xz")) if (root / "results").is_dir() else []:
        bad += check_bundle(bundle, bugs, ids)
    return bad + check_text(root)


def main() -> int:
    bad = check(REPO)
    print("\n".join(bad) if bad else "public tree: OK (only our own problems; bundle and text checks pass)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
