"""Problem folders (contract 3): structure, gen/validator/model, ref == brute, fixed answers."""

import pytest

from nexus import judge
from nexus.problem import DATASET_ORIGINS, ORIGINS, SOURCE_SUFFIXES, STRESS_LABELS, SUBSETS, Problem, all_problems
from tests.problem_set import suite_problems

SLUGS = [p.name for p in suite_problems()]
CORPUS = {"inversions": 6, "lis": 7, "lower_bound": 7, "maxsub": 6, "merge_intervals": 5, "pairs_sum_k": 8}
REQUIRED = ["problem.yaml", "statement.md", "gen.py", "validator.py", "model.py",
            "bugs.yaml"]


def test_shipped_corpus():
    """problems/ holds exactly our 6 problems and 39 bugs, none from a dataset (docs/DATASETS.md). The synthetic
    fixture problem is in the suite, never in the corpus."""
    counts, origins = {}, set()
    for root in all_problems():
        with Problem(root) as p:
            counts[p.slug] = len(p.bugs)
            origins |= {b.origin for b in p.bugs.values()}
    assert counts == CORPUS and sum(counts.values()) == 39 and origins == {"claude"}
    assert set(SLUGS) - set(CORPUS) == {"synth_boxes"}


def test_brute_may_decline_an_input(problems):
    """Exit 99 from brute means "outside my range" and is reported as SKIP, never as an answer."""
    p = problems["synth_boxes"]
    assert p.brute_output(p.test_input("03_outside_brute"))[0] == "SKIP"
    assert p.brute_output("7\n3\n") == ("OK", b"3\n")


@pytest.mark.parametrize("slug", SLUGS)
def test_folder_complete(problems, slug):
    p = problems[slug]
    for f in REQUIRED:
        assert (p.root / f).is_file(), f
    assert p.ref_src.is_file() and p.brute_src.is_file()
    bugs_dir = p.root / "bugs"
    files = {str(b.relative_to(bugs_dir).with_suffix("")) for b in bugs_dir.rglob("*")
             if b.suffix in SOURCE_SUFFIXES}
    assert files == set(p.bugs), "bugs.yaml vs bugs/**/*.{cpp,c}"
    assert (bugs_dir / "human").is_dir()
    # git keeps no empty dirs, so a problem without human bugs ships an empty bugs/human/.gitkeep. It must stay
    # a placeholder: empty, and only where there is no source to keep the dir alive.
    keep = bugs_dir / "human" / ".gitkeep"
    if keep.exists():
        assert keep.stat().st_size == 0, ".gitkeep must be empty"
        assert not any(b.suffix in SOURCE_SUFFIXES for b in (bugs_dir / "human").iterdir()), \
            "bugs/human has sources; drop the .gitkeep"
    assert len(p.bugs) >= 3
    stems = {inp.stem for inp, _ in p.fixed_tests()}
    for bug in p.bugs.values():
        assert bug.category and bug.notes, bug.name
        assert bug.stress in STRESS_LABELS, bug.name
        assert bug.origin in ORIGINS, bug.name
        assert (bug.origin == "human") == bug.name.startswith("human/"), f"{bug.name}: origin vs folder"
        assert bool(bug.source) == (bug.origin in DATASET_ORIGINS), f"{bug.name}: dataset bugs need source"
        assert (bug.hack_input is not None) == (bug.origin == "codehacks"), f"{bug.name}: hack_input.txt"
        assert bug.subset in SUBSETS, bug.name
        if bug.subset == "stress_resistant":  # M2c: kept only because every stress arm misses it
            assert bug.origin == "codehacks" and bug.stress == "missed" and bug.witness, bug.name
        assert set(bug.witness) <= stems, f"{bug.name}: unknown witness {bug.witness}"
        if bug.stress == "missed":
            assert bug.witness, f"{bug.name}: a missed bug needs a named witness test"
    assert p.fixed_tests(), "needs fixed tests"


@pytest.mark.parametrize("slug", SLUGS)
@pytest.mark.parametrize("size,count", [("tiny", 300), ("small", 300), ("max", 3)])
def test_gen_valid_and_deterministic(problems, slug, size, count):
    p = problems[slug]
    for seed in range(count):
        text = p.gen(seed, size)
        p.validate(text)
        assert p.gen(seed, size) == text


@pytest.mark.parametrize("slug", SLUGS)
def test_validator_rejects_malformed(problems, slug):
    p = problems[slug]
    good = p.gen(1, "small")
    toks = good.split()
    bad = {
        "empty": "",
        "word": "abc\n",
        "truncated": " ".join(toks[:-1]) + "\n",
        "extra token": good + "5\n",
        "leading zero": " ".join(toks[:-1] + ["0" + toks[-1].lstrip("-")]) + "\n",
        "minus zero": " ".join(toks[:-1] + ["-0"]) + "\n",
        "n zero": "0\n",
        "huge value": " ".join(toks[:-1] + [str(10**12)]) + "\n",
    }
    for name, text in bad.items():
        with pytest.raises(Exception):
            p.validate(text)
            pytest.fail(f"accepted: {name}")


@pytest.mark.parametrize("slug", SLUGS)
def test_model_round_trip(problems, slug):
    p = problems[slug]
    for seed in range(100):
        text = p.gen(seed, ("tiny", "small")[seed % 2])
        again = p.render(p.parse(text))
        p.validate(again)
        assert again.split() == text.split()


@pytest.mark.parametrize("slug", SLUGS)
def test_ref_matches_brute_on_1000_small_inputs(problems, slug):
    p = problems[slug]
    for seed in range(100_000, 101_000):  # disjoint from the stress seeds
        text = p.gen(seed, ("tiny", "small")[seed % 2])
        (rs, rout), (bs, bout) = p.ref_output(text), p.brute_output(text)
        assert rs == bs == "OK", (seed, rs, bs)
        assert judge.tokens_equal(rout, bout), (seed, text, rout, bout)


@pytest.mark.parametrize("slug", SLUGS)
def test_ref_fast_at_max(problems, slug):
    p = problems[slug]
    for seed in range(2):
        r, _ = p.run_trusted(p.ref_src, p.gen(seed, "max"))
        assert r["status"] == "OK" and r["cpu_ms"] < p.limits.cpu_ms // 2, r


@pytest.mark.parametrize("slug", SLUGS)
def test_fixed_answers_are_refs_output(problems, slug):
    p = problems[slug]
    for inp, ans in p.fixed_tests():
        p.validate(inp.read_text())
        status, out = p.ref_output(inp.read_text())
        assert status == "OK" and out == ans.read_bytes(), inp.name


COMMITTED_TEST_MAX_BYTES = 50_000  # bigger inputs come from tests/witnesses.py


@pytest.mark.parametrize("slug", SLUGS)
def test_big_witnesses_are_generated_not_committed(problems, slug):
    p = problems[slug]
    for inp, ans in judge.tests_in(p.root / "tests"):
        assert inp.stat().st_size <= COMMITTED_TEST_MAX_BYTES, f"{inp.name}: generate it in tests/witnesses.py"
    names = [inp.name for inp, _ in p.fixed_tests()]
    assert names == sorted(names) and len(names) == len(set(names)), "a witness stem collides with a file"
    for inp, ans in p._generated_tests():
        p.validate(inp.read_text())
        assert inp.is_relative_to(judge.REPO / "build") and ans.read_bytes() == p.ref_output(inp.read_text())[1]


def test_compile_failure_leaves_no_workdir(problems, tmp_path):
    import os
    import pytest as _pytest
    from nexus.problem import ProblemError
    p = problems["maxsub"]
    bad = tmp_path / "bad.cpp"
    bad.write_text("int main() { return undefined_name; }\n")
    before = {d for d in os.listdir("/tmp") if d.startswith("nj-judge-")}
    with _pytest.raises(ProblemError, match="does not compile"):
        p.compiled(bad)
    assert {d for d in os.listdir("/tmp") if d.startswith("nj-judge-")} == before


def test_stress_resistant_subset(problems):
    """The subset label loads, and only where every stress arm misses the bug (test_stress checks the label). The
    corpus ships none: the published subset was 9 CodeHacks bugs, which aren't redistributed."""
    subset = [(slug, b.name) for slug, p in problems.items() for b in p.bugs.values()
              if b.subset == "stress_resistant"]
    assert subset == [("synth_boxes", "limit_as_eof")]
