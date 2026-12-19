"""nexus/analyze.py: statistics against known values, the paired table on toy data, and isolation (it reads
files only, and never imports the engine or a provider)."""

import ast
import csv
import json
import subprocess
import sys

import pytest

from nexus import analyze
from nexus.judge import REPO

COLUMNS = ("problem,bug,origin,category,stress_label,subset,arm,rep,found,verdict,executions,llm_calls,explain_calls,"
           "tokens_in,tokens_out,invalid,bad_replies,input_bytes,minimized_bytes,minimized_items,hack_bytes,reverified,"
           "seconds,shrink_unstable").split(",")


def test_wilson_matches_published_values():
    # Wilson score intervals (z = 1.96), e.g. Newcombe 1998, Table I; Brown, Cai & DasGupta 2001.
    for (k, n), (lo, hi) in {(5, 10): (0.2366, 0.7634), (0, 10): (0.0, 0.2775), (10, 10): (0.7225, 1.0),
                             (1, 10): (0.0179, 0.4042), (81, 263): (0.2553, 0.3662)}.items():
        got = analyze.wilson(k, n)
        assert got == pytest.approx((lo, hi), abs=1e-4), (k, n, got)
    with pytest.raises(ValueError):
        analyze.wilson(0, 0)
    assert analyze.rate(5, 10) == "50% (5/10) [24–76]" and analyze.rate(0, 0) == "—"


def test_exact_mcnemar():
    assert analyze.mcnemar_exact(6, 0) == 2 / 2 ** 6 == 0.03125      # 6 of 6 discordant: the smallest p < 0.05
    assert analyze.mcnemar_exact(5, 0) == 0.0625                      # 5 of 5: not significant
    assert analyze.mcnemar_exact(10, 1) == pytest.approx(2 * (1 + 11) / 2 ** 11)   # n = 11: C(11,0) + C(11,1)
    assert analyze.mcnemar_exact(1, 10) == analyze.mcnemar_exact(10, 1)
    assert analyze.mcnemar_exact(3, 3) == 1.0 and analyze.mcnemar_exact(0, 0) == 1.0


def test_paired_table_on_toy_data():
    a = {"b1": True, "b2": True, "b3": False, "b4": False, "b5": True, "only_a": True}
    b = {"b1": True, "b2": False, "b3": True, "b4": False, "b5": False, "only_b": False}
    p = analyze.paired(a, b)   # bugs both finders have: b1..b5
    assert (p["bugs"], p["both"], p["a_only"], p["b_only"], p["neither"]) == (5, 1, 2, 1, 1)
    assert p["p"] == analyze.mcnemar_exact(2, 1) == 1.0


def _row(problem, bug, arm, rep, found, origin="claude", **kw):
    r = dict.fromkeys(COLUMNS, 0) | dict(problem=problem, bug=bug, origin=origin, category="logic", stress_label="small",
                                         subset="-", arm=arm, rep=rep, found=found, verdict="WA" if found else "",
                                         reverified="yes" if found else "-", seconds=0.1, shrink_unstable=False)
    return r | kw


def _toy_run(d, rows, findings):
    d.mkdir()
    with open(d / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    (d / "findings.jsonl").write_text("".join(json.dumps(x) + "\n" for x in findings))
    return d


@pytest.fixture
def toy(tmp_path):
    rows = []
    for rep in range(5):   # bug x: stress finds it only with seed 0 (the selection seed), so it doesn't count
        rows.append(_row("p", "x", "random-tiny", rep, found=rep == 0))
        rows.append(_row("p", "y", "random-tiny", rep, found=rep == 2))    # y: found out of sample
    rows += [_row("p", "x", "llm-direct", 0, True, llm_calls=2, explain_calls=1),
             _row("p", "y", "llm-direct", 0, False, llm_calls=15)]
    finding = {"arm": "llm-direct", "rep": 0, "problem": "p", "submission": "bugs/x.cpp", "minimized_input": "9" * 500,
               "expected": "1\n", "got": "0\n", "verdict": "WA", "explanation": "x  is   wrong"}
    return _toy_run(tmp_path / "run", rows, [finding])


def test_report_counts_out_of_sample_and_lists_llm_only_finds(toy):
    text = analyze.report(toy)
    # x missed and y found, out of sample (seeds 1-4); the only stress arm is also the best one
    assert "| random-tiny (best stress arm) | — | 50% (1/2) [9–91] | 50% (1/2) [9–91] |" in text
    assert "| llm-direct | random-tiny, seeds 1–4 | 2 | 0 | 1 | 1 | 0 | 1 |" in text
    assert "### p / x" in text and "x is wrong" in text                              # the LLM-only find, explained
    assert "(500 bytes, sha256 " in text and "9" * 121 not in text                   # long values are cut


def test_report_says_plainly_when_there_is_no_llm_only_find(tmp_path):
    rows = [_row("p", "x", "random-tiny", r, True) for r in range(5)] + [_row("p", "x", "llm-direct", 0, True)]
    text = analyze.report(_toy_run(tmp_path / "run", rows, []))
    assert "**None.** No LLM arm found a bug that every stress arm missed." in text


def test_stress_from_rebuilds_the_same_tables_from_an_llm_only_run(toy, tmp_path):
    """The README's replay path: LLM rows from a replay, stress rows from the recorded run. Same tables."""
    rows = list(csv.DictReader(open(toy / "results.csv", newline="")))
    llm_only = _toy_run(tmp_path / "llm", [r for r in rows if r["arm"].startswith("llm-")],
                        [json.loads(x) for x in (toy / "findings.jsonl").read_text().splitlines()])
    body = lambda text: text.split("\n", 1)[1]                 # all but the title line, which names the dirs
    assert body(analyze.report(llm_only, stress_from=toy)) == body(analyze.report(toy))
    with pytest.raises(SystemExit):                            # a row must never come from two runs
        analyze.main([str(toy), "--stress-from", str(toy)])


def test_rows_alone_give_the_same_tables(toy):
    """results/m3b-rows ships results.csv without findings.jsonl: same tables, and the LLM-only finds by name."""
    tables = lambda text: [x for x in text.splitlines() if x.startswith("|")]
    full = analyze.report(toy)
    (toy / "findings.jsonl").unlink()
    rows_only = analyze.report(toy)
    assert tables(rows_only) == tables(full)
    assert "- p / x" in rows_only and "no findings.jsonl" in rows_only and "x is wrong" not in rows_only


def test_corpus_sizes_come_from_the_rows(toy):
    text = analyze.report(toy)
    assert "| finder | human (0) | Claude-written (2) | all bugs |" in text and "within 1 problems" in text


def test_out_never_overwrites(toy, tmp_path, capsys):
    out = tmp_path / "a.md"
    assert analyze.main([str(toy), "--out", str(out)]) == 0 and out.read_text().startswith("# Analysis")
    with pytest.raises(SystemExit):
        analyze.main([str(toy), "--out", str(out)])


def test_analyze_never_imports_the_engine_or_a_provider(toy, tmp_path):
    # Statically: only standard-library imports, nothing from nexus.
    tree = ast.parse((REPO / "nexus" / "analyze.py").read_text())
    imported = {(n.module or "") if isinstance(n, ast.ImportFrom) else a.name
                for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in (n.names if isinstance(n, ast.Import) else [n])}
    assert not {m for m in imported if m.split(".")[0] not in sys.stdlib_module_names | {"__future__"}}
    # At run time, in a fresh interpreter: a full report loads no other nexus module (no engine, no provider,
    # no cache) and no HTTP client.
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import nexus.analyze as a; "
            "a.main([sys.argv[2], '--out', sys.argv[3]]); "
            "print(sorted(m for m in sys.modules if m.startswith(('nexus.', 'urllib.request', 'http.client')) "
            "and m != 'nexus.analyze'))")
    p = subprocess.run([sys.executable, "-I", "-c", code, str(REPO), str(toy), str(tmp_path / "r.md")],
                       capture_output=True, text=True, check=True)
    assert p.stdout.strip().splitlines()[-1] == "[]", p.stdout + p.stderr
