"""What this repository ships: the recorded rows rebuild the README, and the replay bundle holds only our own
problems. scripts/verify_public_tree.py does the same scan from the command line."""

import io
import json
import shutil
import tarfile

import pytest

from nexus import analyze
from nexus.judge import REPO
from scripts import check_readme_tables, verify_public_tree

BUNDLE = REPO / "results" / "m3b-public-replay.tar.xz"


def test_readme_tables_come_from_the_recorded_rows(tmp_path):
    out = tmp_path / "all.md"
    assert analyze.main([str(REPO / "results" / "m3b-rows"), "--out", str(out)]) == 0
    assert check_readme_tables.main([str(REPO / "README.md"), str(out)]) == 0


def test_tree_and_bundle_are_clean():
    assert verify_public_tree.check(REPO) == []


def _bundle_with(tmp_path, name: str, data: bytes):
    """A copy of the repo's problems/ and a small bundle with one extra member."""
    root = tmp_path / "tree"
    shutil.copytree(REPO / "problems", root / "problems")
    (root / "results").mkdir()
    with tarfile.open(root / "results" / BUNDLE.name, "w:xz") as tar:
        ti = tarfile.TarInfo(f"m3b-public/{name}")
        ti.size = len(data)
        tar.addfile(ti, io.BytesIO(data))
    return root


@pytest.mark.parametrize("name, data, says", [
    ("llm_cache/" + "0" * 64 + ".json", json.dumps({"request": {"messages": [
        {"role": "user", "content": "## Submission sub_0123456789\n\n```cpp\nint main(){}\n```"}]},
        "response": {"text": "{}"}}).encode(), "not a shipped bug"),
    ("run/rows.jsonl", b'{"row": {"problem": "not_shipped", "bug": "x"}, "rec": null}\n', "not a shipped bug"),
    ("notes.txt", b"hello\n", "unexpected member"),
])
def test_verifier_rejects_foreign_bundle_content(tmp_path, name, data, says):
    problems = verify_public_tree.check(_bundle_with(tmp_path, name, data))
    assert any(says in p for p in problems), problems


def test_verifier_rejects_dataset_problems_and_home_paths(tmp_path):
    root = tmp_path / "tree"
    shutil.copytree(REPO / "problems", root / "problems")
    bugs = root / "problems" / "maxsub" / "bugs.yaml"
    bugs.write_text(bugs.read_text().replace("origin: claude", "origin: codehacks", 1))
    (root / "notes.md").write_text("see /ho" + "me/someone/x\n")
    problems = verify_public_tree.check(root)
    assert any("origin" in p for p in problems) and any("home path" in p for p in problems), problems
