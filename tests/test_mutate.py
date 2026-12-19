"""Text mutants of ref.cpp."""

import shutil

import pytest

from nexus import judge
from nexus.mutate import mutants
from nexus.problem import all_problems

SNIPPET = """#include <vector>
// i < n in a comment
int f(std::vector<long long>& v, int n) {
    long long s = 0;
    for (int i = 0; i < n; i++) s += v[i - 1] + 1;
    std::cout << s << (n >= 3);
    return s;
}
"""


def test_rules_on_snippet():
    ms = {m.id: m for m in mutants(SNIPPET)}
    assert set(ms) == {"lt->le@5:23", "ge->gt@6:26", "ll->int@3:19", "ll->int@4:5", "drop+1@5:46",
                       "drop-1@5:41"}, sorted(ms)
    assert "i <= n" in ms["lt->le@5:23"].source
    for m in ms.values():  # includes, comments and << are never touched
        assert m.source.count("#include <vector>") == 1
        assert "// i < n in a comment" in m.source
        assert "std::cout << s <<" in m.source


# Mutants need refs in our spaced-operator style: ref.cpp only.
OWN_REFS = [r for r in all_problems() if (r / "ref.cpp").is_file()]


@pytest.mark.parametrize("root", OWN_REFS, ids=lambda p: p.name)
def test_ref_mutants_are_single_edits(root):
    src = (root / "ref.cpp").read_text()
    ms = mutants(src)
    assert len(ms) >= 3
    assert len({m.source for m in ms}) == len(ms)
    assert all(m.source != src for m in ms)


@pytest.mark.parametrize("root", OWN_REFS, ids=lambda p: p.name)
def test_most_ref_mutants_compile(root):
    """Non-compiling mutants are expected (e.g. max(int, long long) after ll->int) and get filtered
    out before use; comparison and +-1 edits must always compile."""
    failed = []
    out = judge.REPO / "build" / "mutants-test" / root.name
    out.mkdir(parents=True, exist_ok=True)
    ms = mutants((root / "ref.cpp").read_text())
    for i, m in enumerate(ms):
        path = out / f"m{i}.cpp"
        path.write_text(m.source)
        c = judge.compile_cpp(path)
        shutil.rmtree(c.workdir, ignore_errors=True)
        if not c.ok:
            failed.append(m.id)
    assert len(ms) - len(failed) >= 2, failed
    assert all(f.startswith("ll->int") for f in failed), failed
