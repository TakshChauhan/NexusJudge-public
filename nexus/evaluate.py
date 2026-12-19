"""Evaluation: 5 arms x every bug, under fixed caps (not equal budgets), repeated (docs/ARCHITECTURE.md, Evaluation).

    python -m nexus.evaluate [--provider fake] [--replay] [--bugs maxsub,lis/inf_sentinel] [--out DIR]
    python -m nexus.evaluate --compare RUN_A RUN_B [--arms llm-direct,llm-params]

Arms: random-tiny, random-mixed, random-max (stress), llm-direct (raw inputs only), llm-params (raw inputs +
generator params). Every arm gets at most --max-exec submission executions per bug per run (random-max: 20);
the LLM arms also get at most --max-calls search calls (the explanation is one more call, counted separately).
Stress repeats with 5 seeds, LLM arms 3 runs (the run index is the provider seed and part of the cache key).
--compare checks two finished runs for identity (results.csv minus seconds/reverified, findings.jsonl minus
seconds), e.g. a run and its exact replay.

Output: <out>/results.csv, summary.md, findings.jsonl, transcripts/. Before writing the summary, every finding
is re-verified from scratch (fresh compile, fresh ref outputs); any false positive fails the run.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from nexus import verify
from nexus.agent import MAX_CANDIDATES, ReplayMismatch, run_agent
from nexus.judge import REPO
from nexus.llm import Provider, get_provider
from nexus.llm.quota import QuotaExhausted
from nexus.llm.real import KeyFileError
from nexus.problem import Bug, Problem, all_problems
from nexus.stress import stress

ARMS = ("random-tiny", "random-mixed", "random-max", "llm-direct", "llm-params")
STRESS_SIZES = {"random-tiny": ("tiny",), "random-mixed": ("tiny", "small"), "random-max": ("max",)}
STRESS_CAPS = {"random-max": 20}  # M2's max arm: max-size inputs are slow, so 20 per run (below the 1,000 cap)
LLM_MODES = {"llm-direct": "direct", "llm-params": "params"}
STRESS_SEED_STRIDE = 1_000_000  # repeat r uses seeds r*stride + 0, 1, ...; repeat 0 matches the M2 table
SELECTION_REP = 0  # stress repeat 0 = seed 0: the seed that set the M2 stress labels and selected the M2c subset
TIMING_COLUMNS = ("seconds",)   # the only columns allowed to differ between a run and its replay
QUOTA_EXIT = 4  # exit code: the API project's daily quota is used up; rerun with --resume after it resets


@dataclass
class Row:
    problem: str
    bug: str
    origin: str
    category: str
    stress_label: str
    subset: str          # "stress_resistant" for the selected M2c subset (selected *because* stress missed it)
    arm: str
    rep: int
    found: bool
    verdict: str
    executions: int
    llm_calls: int
    explain_calls: int
    tokens_in: int
    tokens_out: int
    invalid: int
    bad_replies: int
    input_bytes: int
    minimized_bytes: int
    minimized_items: int
    hack_bytes: int      # CodeHacks: size of the human hack input (0 otherwise)
    reverified: str  # yes | flip (still failing, other verdict) | no (false positive) | - (no finding)
    seconds: float
    shrink_unstable: bool = False  # the shrunk input changed verdict on a re-check: unshrunk input kept


ORIGINS = {"human": lambda o: o != "claude", "claude": lambda o: o == "claude"}  # human: CodeHacks + Codeflaws


def select_bugs(spec: str | None, origin: str | None = None) -> list[tuple[Path, str]]:
    """'' -> all; 'maxsub' -> one problem; 'maxsub/overflow' -> one bug (human bugs: 'slug/human/name').
    origin 'human' or 'claude' keeps only bugs of that origin (for the M3b slices)."""
    chosen = []
    want = [s.strip() for s in spec.split(",")] if spec else None
    for root in all_problems():
        with Problem(root) as p:
            for name, bug in p.bugs.items():
                if ((want is None or root.name in want or f"{root.name}/{name}" in want)
                        and (origin is None or ORIGINS[origin](bug.origin))):
                    chosen.append((root, name))
    if not chosen:
        raise SystemExit(f"no bugs match {spec!r}" + (f" with origin {origin}" if origin else ""))
    return chosen


def planned_runs(bugs: str | None, origin: str | None, arms: tuple[str, ...], stress_repeats: int,
                 llm_repeats: int) -> list[tuple]:
    """(problem, bug, arm, rep) of every run a selection asks for, in the order evaluate() runs them."""
    return [(root.name, name, arm, rep) for root, name in select_bugs(bugs, origin) for arm in arms
            for rep in range(stress_repeats if arm in STRESS_SIZES else llm_repeats)]


def journal_runs(out: Path) -> set[tuple]:
    """(problem, bug, arm, rep) of every finished run in <out>/rows.jsonl."""
    journal = out / "rows.jsonl"
    if not journal.is_file():
        return set()
    rows = (json.loads(line)["row"] for line in journal.read_text().splitlines() if line.strip())
    return {(r["problem"], r["bug"], r["arm"], r["rep"]) for r in rows}


def load_recorded(run_dir: Path) -> dict[tuple, dict]:
    """(problem, bug, arm, rep) -> {"finding": dict | None} for every LLM-arm run of a recorded eval
    (its rows.jsonl journal), for replaying recorded findings."""
    recorded = {}
    for line in (run_dir / "rows.jsonl").read_text().splitlines():
        e = json.loads(line)
        r = e["row"]
        if r["arm"] in LLM_MODES:
            recorded[(r["problem"], r["bug"], r["arm"], r["rep"])] = {"finding": (e["rec"] or {}).get("finding")}
    return recorded


def arm_cap(arm: str, max_exec: int, max_calls: int) -> int:
    """The most executions a run of this arm can use."""
    if arm in STRESS_SIZES:
        return min(max_exec, STRESS_CAPS.get(arm, max_exec))
    return min(max_exec, max_calls * MAX_CANDIDATES)


def run_one(p: Problem, bug: Bug, arm: str, rep: int, provider: Provider | None, max_exec: int,
            max_calls: int, recorded: dict | None = None, explain: bool = True) -> tuple[Row, dict | None]:
    base = dict(problem=p.slug, bug=bug.name, origin=bug.origin, category=bug.category,
                stress_label=bug.stress, subset=bug.subset or "-", arm=arm, rep=rep,
                hack_bytes=len(bug.hack_input.read_text()) if bug.hack_input else 0)
    if arm in STRESS_SIZES:
        o = stress(p, bug.path, sizes=STRESS_SIZES[arm], budget=arm_cap(arm, max_exec, 0),
                   seed=rep * STRESS_SEED_STRIDE)
        f = o.finding
        row = Row(**base, found=f is not None, verdict=f.verdict if f else "", executions=o.attempts,
                  llm_calls=0, explain_calls=0, tokens_in=0, tokens_out=0, invalid=0, bad_replies=0,
                  input_bytes=len(f.input) if f else 0, minimized_bytes=len(f.minimized_input) if f else 0,
                  minimized_items=o.minimized_items if f else 0, reverified="-", seconds=o.seconds,
                  shrink_unstable=bool(f and f.shrink_unstable))
        return row, ({"finding": f.to_dict(), "explanation": ""} if f else None)

    o = run_agent(p, bug.path, provider, mode=LLM_MODES[arm], max_executions=max_exec, max_calls=max_calls,
                  seed=rep, recorded=recorded, explain=explain)
    f = o.finding
    row = Row(**base, found=f is not None, verdict=f.verdict if f else "", executions=o.executions,
              llm_calls=o.calls, explain_calls=o.explain_calls, tokens_in=o.tokens_in, tokens_out=o.tokens_out,
              invalid=o.invalid, bad_replies=o.bad_replies, input_bytes=len(f.input) if f else 0,
              minimized_bytes=len(f.minimized_input) if f else 0,
              minimized_items=len(p.parse(f.minimized_input)) if f else 0, reverified="-", seconds=o.seconds,
              shrink_unstable=bool(f and f.shrink_unstable))
    extra = {"transcript": o.transcript, "hypotheses": o.hypotheses, "explanation": o.explanation}
    return row, ({"finding": f.to_dict(), **extra} if f else {"finding": None, **extra})


def reverify(findings: list[tuple[Row, dict]]) -> int:
    """Re-check every finding with fresh Problem objects (fresh compiles, no cached ref outputs).
    Marks row.reverified and returns the number of false positives.

    A false positive is a reported input the submission does not fail. A finding that still fails but with
    another verdict is marked "flip", not counted: undefined behaviour (an out-of-bounds read near the end of
    a mapping) can give RE on one run and WA on the next, depending on ASLR."""
    false_positives = 0
    by_problem = defaultdict(list)
    for row, rec in findings:
        by_problem[row.problem].append((row, rec))
    roots = {root.name: root for root in all_problems()}
    for slug, items in by_problem.items():
        with Problem(roots[slug]) as p:
            for row, rec in items:
                f = rec["finding"]
                sub = p.compiled(p.root / f["submission"])
                ok = verify.check(p, sub, f["input"]).failing
                mc = verify.check(p, sub, f["minimized_input"])
                ok &= mc.failing
                row.reverified = "no" if not ok else "yes" if mc.verdict == f["verdict"] else "flip"
                false_positives += not ok
    return false_positives


# --- summary ---------------------------------------------------------------------------------------------

def _rate(rows: list[Row]) -> str:
    return f"{sum(r.found for r in rows)}/{len(rows)}" if rows else "—"


def _pct(rows: list[Row]) -> str:
    return f"{100 * sum(r.found for r in rows) / len(rows):.0f}% ({_rate(rows)})" if rows else "—"


def _median(xs) -> str:
    xs = list(xs)
    return f"{statistics.median(xs):g}" if xs else "—"


def _p90(xs) -> str:
    xs = sorted(xs)
    return f"{xs[math.ceil(0.9 * len(xs)) - 1]:g}" if xs else "—"  # nearest rank


def out_of_sample(rows: list[Row]) -> list[Row]:
    """Drop the stress runs on the selection seed (repeat 0). LLM runs never took part in any selection."""
    return [r for r in rows if not (r.arm in STRESS_SIZES and r.rep == SELECTION_REP)]


def summary(rows: list[Row], meta: dict, arms: tuple[str, ...], max_exec: int = 1000, max_calls: int = 15) -> str:
    out = [f"# Evaluation {meta['started']}", ""]
    out += [f"- {k}: {v}" for k, v in meta.items() if k != "started"]
    out.append("")

    def grid(title: str, key, note: str = "", rs: list[Row] | None = None):
        rs = rows if rs is None else rs
        out.extend([f"## {title}", ""] + ([note, ""] if note else []))
        out.append("| " + " | ".join(["", *arms]) + " |")
        out.append("|---" * (len(arms) + 1) + "|")
        for k in sorted({key(r) for r in rs}):
            out.append("| " + " | ".join([str(k), *(_pct([r for r in rs if key(r) == k and r.arm == a])
                                                  for a in arms)]) + " |")
        out.append("")

    grid("Detection rate by category × arm", lambda r: r.category, "found runs / runs (bugs × repeats)")
    grid("Detection rate by stress label × arm (all seeds, includes the selection seed)", lambda r: r.stress_label,
         "The labels come from M2 stress at seed 0 (`small` = the mixed arm finds it, `max` = only the 20-input "
         "max-size arm finds it, `missed` = no arm finds it). Stress repeat 0 here *is* seed 0, so its stress "
         "cells are in-sample, fixed by construction on that repeat: every stress arm misses `missed`, "
         "random-tiny/mixed miss `max`, and random-max (= M2's max arm, same seed and 20 inputs) finds `max`.")
    grid("Detection rate by stress label × arm (out of sample: stress seed 0 excluded)", lambda r: r.stress_label,
         "Stress arms: repeats 1–4 only (seeds never used for labelling or selection). LLM arms: all runs.",
         out_of_sample(rows))
    grid("Detection rate by origin × arm", lambda r: r.origin,
         "Human-origin bugs are reported separately from Claude-written ones."
         + ("" if any(r.origin != "claude" for r in rows) else " **No human bugs in this run yet.**"))

    sub = [r for r in rows if r.subset == "stress_resistant"]
    if sub:
        oos = out_of_sample(sub)
        out += ["## Headline: the stress_resistant human subset × arm", "",
                "CodeHacks bugs kept in M2c *because* random stress (seed 0, all three arms) missed them. Selected, "
                "not sampled: report it separately, never as a rate over human bugs in general. The selection "
                "seed is stress repeat 0, so the stress arms are 0 on it by construction: the **out-of-sample** "
                "row (stress repeats 1–4 only; LLM arms unchanged, they took no part in the selection) is the one "
                "to compare.", "",
                "| | " + " | ".join(arms) + " |", "|---" * (len(arms) + 1) + "|",
                "| all subset bugs, out of sample (stress seed 0 excluded) | "
                + " | ".join(_pct([r for r in oos if r.arm == a]) for a in arms) + " |",
                "| all subset bugs, all seeds (includes the selection seed) | "
                + " | ".join(_pct([r for r in sub if r.arm == a]) for a in arms) + " |", "",
                "Per bug, out of sample (stress seed 0 excluded):", "",
                "| problem | bug | category | hack bytes | " + " | ".join(arms) + " |",
                "|---|---|---|---|" + "---|" * len(arms)]
        for (slug, bug) in sorted({(r.problem, r.bug) for r in sub}):
            rs = [r for r in oos if (r.problem, r.bug) == (slug, bug)]
            any_row = next(r for r in sub if (r.problem, r.bug) == (slug, bug))  # rs is empty with 1 stress repeat
            out.append(f"| {slug} | {bug} | {any_row.category} | {any_row.hack_bytes} | "
                       + " | ".join(_rate([r for r in rs if r.arm == a]) for a in arms) + " |")
        out.append("")

    hk = [r for r in rows if r.hack_bytes]
    if hk:
        out += ["## Human hack vs minimized input (CodeHacks bugs)", "",
                "Per arm, over its found runs: median minimized size and the median of minimized / hack bytes "
                "(< 1 means smaller than the human hack).", "",
                "| arm | found runs | median minimized bytes | median hack bytes (same runs) | median minimized / hack |",
                "|---|---|---|---|---|"]
        for a in arms:
            f = [r for r in hk if r.arm == a and r.found]
            ratio = _median(round(r.minimized_bytes / r.hack_bytes, 2) for r in f)
            out.append(f"| {a} | {len(f)}/{sum(r.arm == a for r in hk)} | {_median(r.minimized_bytes for r in f)} "
                       f"| {_median(r.hack_bytes for r in f)} | {ratio} |")
        out += ["", "| problem | bug | hack bytes | " + " | ".join(f"{a} min bytes" for a in arms) + " |",
                "|---|---|---|" + "---|" * len(arms)]
        for (slug, bug) in sorted({(r.problem, r.bug) for r in hk}):
            rs = [r for r in hk if (r.problem, r.bug) == (slug, bug)]
            out.append(f"| {slug} | {bug} | {rs[0].hack_bytes} | " + " | ".join(
                _median(r.minimized_bytes for r in rs if r.arm == a and r.found) for a in arms) + " |")
        out.append("")

    out += ["## Executions used per run (caps, not equal budgets)", "",
            f"Executions = submission runs on candidate inputs. Caps: execution cap {max_exec:,} per run "
            f"(random-max: {STRESS_CAPS['random-max']} max-size inputs, as M2's max arm); LLM arms also a "
            f"search-call cap of {max_calls} with at most {MAX_CANDIDATES} candidates per reply, so an LLM arm can "
            f"never run more than {min(max_exec, max_calls * MAX_CANDIDATES):,}. Not "
            "counted anywhere: shrink tests, the 5 stability re-checks, re-verification, and the explanation call "
            "(reported separately, not a search call). A run stops at its first finding.", "",
            "| arm | runs | median | p90 | max | effective cap |", "|---|---|---|---|---|---|"]
    for a in arms:
        ex = [r.executions for r in rows if r.arm == a]
        cap = arm_cap(a, max_exec, max_calls)
        out.append(f"| {a} | {len(ex)} | {_median(ex)} | {_p90(ex)} | {max(ex) if ex else '—'} | {cap:,} |")
    out += ["", "Same, missed runs only (the whole search ran without a finding):", "",
            "| arm | missed runs | median | p90 | max |", "|---|---|---|---|---|"]
    for a in arms:
        ex = [r.executions for r in rows if r.arm == a and not r.found]
        out.append(f"| {a} | {len(ex)} | {_median(ex)} | {_p90(ex)} | {max(ex) if ex else '—'} |")
    out.append("")

    out += ["## Executions to first finding (median over found runs)", "",
            "| arm | found runs | median executions | median minimized bytes |", "|---|---|---|---|"]
    for a in arms:
        f = [r for r in rows if r.arm == a and r.found]
        out.append(f"| {a} | {len(f)}/{sum(r.arm == a for r in rows)} | {_median(r.executions for r in f)} "
                   f"| {_median(r.minimized_bytes for r in f)} |")
    out.append("")

    llm_arms = [a for a in arms if a in LLM_MODES]
    if llm_arms:
        out += ["## LLM calls and tokens", "",
                "| arm | runs | findings | search calls | calls per finding | tokens in+out | tokens per finding "
                "| explain calls | invalid candidates | unusable replies |", "|---|---|---|---|---|---|---|---|---|---|"]
        for a in llm_arms:
            rs = [r for r in rows if r.arm == a]
            nf = sum(r.found for r in rs)
            calls, toks = sum(r.llm_calls for r in rs), sum(r.tokens_in + r.tokens_out for r in rs)
            per = (lambda x: f"{x / nf:.1f}" if nf else "—")
            out.append(f"| {a} | {len(rs)} | {nf} | {calls} | {per(calls)} | {toks} | {per(toks)} | "
                       f"{sum(r.explain_calls for r in rs)} | {sum(r.invalid for r in rs)} | "
                       f"{sum(r.bad_replies for r in rs)} |")
        out += ["", "Calls and tokens per finding divide the arm's totals (including runs that found nothing) "
                "by its findings. Explanation calls are not search calls; their tokens are included.", ""]

    out += ["## Per bug", "", "Cells: found/runs, then median executions over found runs.", "",
            "| problem | bug | origin | category | label | " + " | ".join(arms) + " |",
            "|---|---|---|---|---|" + "---|" * len(arms)]
    for (slug, bug) in sorted({(r.problem, r.bug) for r in rows}):
        rs = [r for r in rows if (r.problem, r.bug) == (slug, bug)]
        cells = []
        for a in arms:
            ra = [r for r in rs if r.arm == a]
            fe = [r.executions for r in ra if r.found]
            cells.append(f"{_rate(ra)} ({_median(fe)})" if fe else _rate(ra))
        out.append(f"| {slug} | {bug} | {rs[0].origin} | {rs[0].category} | {rs[0].stress_label} | "
                   + " | ".join(cells) + " |")
    out.append("")

    stress_found = {(r.problem, r.bug) for r in rows if r.arm in STRESS_SIZES and r.found}
    llm_only = sorted({(r.problem, r.bug) for r in rows if r.arm in LLM_MODES and r.found} - stress_found)
    out += ["## Found by an LLM arm but by no stress run", ""]
    out += [f"- {s}/{b}" for s, b in llm_only] or ["- none"]
    findings = [r for r in rows if r.found]
    out += ["", "## Re-verification and stability", "",
            "Every finding, from every arm, is re-verified from scratch (fresh compile, fresh reference outputs): "
            "the validator accepts the input, the reference runs OK, and the submission fails it, for both the "
            "found and the minimized input. **false positives** = re-verification found no failure (asserted 0). "
            "**verdict flips** = still failing, but with another verdict than recorded (undefined behaviour). "
            "**unstable shrinks** = the shrunk input changed verdict on one of its 5 re-checks, so the unshrunk "
            "input was kept. Passing 5 re-checks does not prove a finding is deterministic.", "",
            "| arm | findings | re-verified, same verdict | verdict flips | false positives | unstable shrinks |",
            "|---|---|---|---|---|---|"]
    for arm in arms:
        fa = [r for r in findings if r.arm == arm]
        out.append(f"| {arm} | {len(fa)} | {sum(r.reverified == 'yes' for r in fa)} | "
                   f"{sum(r.reverified == 'flip' for r in fa)} | {sum(r.reverified == 'no' for r in fa)} | "
                   f"{sum(r.shrink_unstable for r in fa)} |")
    out.append(f"| **all** | {len(findings)} | {sum(r.reverified == 'yes' for r in findings)} | "
               f"{sum(r.reverified == 'flip' for r in findings)} | {sum(r.reverified == 'no' for r in findings)} | "
               f"{sum(r.shrink_unstable for r in findings)} |")
    unstable = sorted({(r.problem, r.bug, r.arm, r.rep, r.reverified) for r in findings
                       if r.reverified != "yes" or r.shrink_unstable})
    out += ["", "Findings that flipped or shrank unstably:", ""]
    out += [f"- {s}/{b} {a} #{n} (reverified={v})" for s, b, a, n, v in unstable] or ["- none"]
    out.append("")
    return "\n".join(out)


# --- driver ----------------------------------------------------------------------------------------------

def evaluate(out: Path, provider: Provider | None, *, bugs: str | None = None, arms: tuple[str, ...] = ARMS,
             stress_repeats: int = 5, llm_repeats: int = 3, max_exec: int = 1000, max_calls: int = 15,
             meta: dict | None = None, log=print, resume: bool = False,
             recorded: dict[tuple, dict] | None = None, explain: bool = True,
             origin: str | None = None) -> list[Row]:
    """Every finished run is appended to <out>/rows.jsonl, so an interrupted eval can continue with resume=True
    (finished (bug, arm, rep) runs are loaded, not repeated).

    recorded (from load_recorded): replay recorded findings; LLM-arm findings reuse the recorded minimized
    input and explanation prompt instead of shrinking again (see nexus/agent.py)."""
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    t0 = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    (out / "transcripts").mkdir(exist_ok=True)
    rows: list[Row] = []
    found: list[tuple[Row, dict]] = []
    done: set[tuple] = set()
    journal = out / "rows.jsonl"
    if resume and journal.exists():
        for line in journal.read_text().splitlines():
            e = json.loads(line)
            row = Row(**e["row"])
            rows.append(row)
            done.add((row.problem, row.bug, row.arm, row.rep))
            if e["rec"] is not None and e["rec"]["finding"] is not None:
                row.shrink_unstable = bool(e["rec"]["finding"].get("shrink_unstable"))
                found.append((row, e["rec"]))
        log(f"resume: {len(done)} runs already done")
    elif journal.exists():
        journal.unlink()
    with open(journal, "a") as jf:
        for root, name in select_bugs(bugs, origin):
            with Problem(root) as p:
                bug = p.bugs[name]
                for arm in arms:
                    reps = stress_repeats if arm in STRESS_SIZES else llm_repeats
                    for rep in range(reps):
                        if (p.slug, name, arm, rep) in done:
                            continue
                        rec_run = None
                        if recorded is not None and arm in LLM_MODES:
                            if (p.slug, name, arm, rep) not in recorded:
                                raise ReplayMismatch(f"{p.slug}/{name} {arm} #{rep} is not in the recorded run")
                            rec_run = recorded[(p.slug, name, arm, rep)]
                        row, rec = run_one(p, bug, arm, rep, provider, max_exec, max_calls, rec_run, explain)
                        rows.append(row)
                        if rec is not None and arm in LLM_MODES:
                            tname = f"{p.slug}__{name.replace('/', '__')}__{arm}__{rep}.json"
                            (out / "transcripts" / tname).write_text(json.dumps(rec, indent=1))
                        slim = None if rec is None else {k: v for k, v in rec.items() if k != "transcript"}
                        if slim is not None and slim["finding"] is not None:
                            found.append((row, slim))
                        jf.write(json.dumps({"row": asdict(row), "rec": slim}) + "\n")
                        jf.flush()
                        log(f"{p.slug}/{name} {arm} #{rep}: "
                            f"{row.verdict + ' after ' + str(row.executions) if row.found else 'missed'}")
    with open(out / "findings.jsonl", "w") as fj:
        for row, rec in found:
            fj.write(json.dumps({"arm": row.arm, "rep": row.rep, **rec["finding"],
                                 "explanation": rec.get("explanation", "")}) + "\n")
    fps = reverify(found)
    meta = dict(meta or {})
    meta.update(started=started, bugs=len({(r.problem, r.bug) for r in rows}), runs=len(rows),
                caps=f"execution cap {max_exec:,} per bug per run; search-call cap {max_calls} (LLM arms)",
                repeats=f"stress {stress_repeats} seeds, LLM {llm_repeats} runs",
                wall_seconds=round(time.monotonic() - t0, 1))
    with open(out / "results.csv", "w", newline="") as fc:
        w = csv.DictWriter(fc, fieldnames=list(asdict(rows[0])))
        w.writeheader()
        w.writerows(asdict(r) for r in rows)
    # A resumed out dir can hold runs of other arms from earlier invocations (the M3b slices): show them all.
    shown = tuple(a for a in ARMS if a in {r.arm for r in rows})
    (out / "summary.md").write_text(summary(rows, meta, shown, max_exec, max_calls))
    assert fps == 0, f"{fps} false positive(s): see reverified=no in {out / 'results.csv'}"
    return rows


# --- comparing two runs -----------------------------------------------------------------------------------

# What may differ between a run and its replay: wall-clock time, and the re-verification column.
COMPARE_SKIP_ROW = (*TIMING_COLUMNS, "reverified")
COMPARE_SKIP_FINDING = TIMING_COLUMNS


def _load_run(run_dir: Path, arms: set[str] | None) -> tuple[dict[tuple, dict], dict[tuple, dict]]:
    """-> (rows by (problem, bug, arm, rep), findings by (problem, submission, arm, rep)), compared fields only."""
    rows, findings = {}, {}
    with open(run_dir / "results.csv", newline="") as f:
        for r in csv.DictReader(f):
            if arms is None or r["arm"] in arms:
                key = (r["problem"], r["bug"], r["arm"], int(r["rep"]))
                if key in rows:
                    raise ValueError(f"{run_dir}: duplicate results.csv row {key}")
                rows[key] = {k: v for k, v in r.items() if k not in COMPARE_SKIP_ROW}
    for line in (run_dir / "findings.jsonl").read_text().splitlines():
        e = json.loads(line)
        if arms is None or e["arm"] in arms:
            key = (e["problem"], e["submission"], e["arm"], int(e["rep"]))
            if key in findings:
                raise ValueError(f"{run_dir}: duplicate finding {key}")
            findings[key] = {k: v for k, v in e.items() if k not in COMPARE_SKIP_FINDING}
    return rows, findings


def _diff(a: dict, b: dict) -> list[str]:
    short = lambda v: (s if len(s := repr(v)) <= 60 else s[:57] + "...")
    return [f"{k}: {short(a.get(k))} -> {short(b.get(k))}" for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]


def compare_runs(run_a: Path, run_b: Path, arms: tuple[str, ...] | None = None,
                 max_details: int = 20) -> tuple[bool, str]:
    """Compares results.csv (minus seconds, reverified) and findings.jsonl (minus seconds) of two run dirs.
    arms=None compares the arms both runs contain. -> (identical, report)."""
    if arms is None:
        present = lambda d: {r["arm"] for r in csv.DictReader(open(d / "results.csv", newline=""))}
        common = present(run_a) & present(run_b)
        if not common:
            raise ValueError(f"{run_a} and {run_b} share no arm")
        arms = tuple(a for a in ARMS if a in common) + tuple(sorted(common - set(ARMS)))
    rows_a, find_a = _load_run(run_a, set(arms))
    rows_b, find_b = _load_run(run_b, set(arms))
    same_rows, same_finds = rows_a.keys() == rows_b.keys(), find_a.keys() == find_b.keys()
    row_diffs = {k: _diff(rows_a[k], rows_b[k]) for k in rows_a.keys() & rows_b.keys()}
    row_diffs = {k: d for k, d in row_diffs.items() if d}
    find_diffs = {k: _diff(find_a[k], find_b[k]) for k in find_a.keys() & find_b.keys()}
    find_diffs = {k: d for k, d in find_diffs.items() if d}
    union = rows_a.keys() | rows_b.keys()
    identical_rows = len(union) - len(row_diffs) - len(rows_a.keys() ^ rows_b.keys())
    lines = [
        f"A: {run_a}",
        f"B: {run_b}",
        f"arms: {','.join(arms)}; reps: {','.join(map(str, sorted({k[3] for k in union})))}",
        f"ignored: results.csv {', '.join(COMPARE_SKIP_ROW)}; findings.jsonl {', '.join(COMPARE_SKIP_FINDING)}",
        f"runs: A {len(rows_a)}, B {len(rows_b)}, same run set: {same_rows}",
        f"findings: A {len(find_a)}, B {len(find_b)}, same finding set: {same_finds}",
        f"identical rows: {identical_rows}/{len(union)}; differing rows: {len(row_diffs)}; "
        f"differing findings: {len(find_diffs)}",
    ]
    fmt = lambda k: "/".join(str(x) for x in k[:2]) + f" {k[2]} #{k[3]}"
    details = ([f"row {fmt(k)}: {'; '.join(d)}" for k, d in sorted(row_diffs.items())]
               + [f"finding {fmt(k)}: {'; '.join(d)}" for k, d in sorted(find_diffs.items())]
               + [f"row only in {'A' if k in rows_a else 'B'}: {fmt(k)}" for k in sorted(rows_a.keys() ^ rows_b.keys())]
               + [f"finding only in {'A' if k in find_a else 'B'}: {fmt(k)}"
                  for k in sorted(find_a.keys() ^ find_b.keys())])
    lines += details[:max_details]
    if len(details) > max_details:
        lines.append(f"... {len(details) - max_details} more")
    identical = same_rows and same_finds and not row_diffs and not find_diffs
    return identical, "\n".join(lines)


CODE_PATHS = ("nexus", "problems", "engine", "tests", "pyproject.toml")  # what the results depend on


def git_state() -> tuple[str, list[str], list[str]]:
    """-> (HEAD commit, uncommitted code paths, all uncommitted paths). Untracked files count."""
    git = lambda *a: subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True, check=True).stdout
    head = git("rev-parse", "HEAD").strip()
    changed = [line[3:] for line in git("status", "--porcelain", "--untracked-files=all").splitlines()]
    code = [c for c in changed if c.split("/")[0] in CODE_PATHS]
    return head, code, changed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nexus.evaluate")
    ap.add_argument("--provider", default="fake", choices=("fake", "gemini"))
    ap.add_argument("--replay", action="store_true", help="answer every LLM call from the cache; a miss is an error")
    ap.add_argument("--cache-dir", type=Path, default=None, help="default: runs/llm_cache")
    ap.add_argument("--bugs", default=None, help="comma list of slug or slug/bug (default: all)")
    ap.add_argument("--origin", default=None, choices=tuple(ORIGINS),
                    help="only bugs of this origin: human (CodeHacks + Codeflaws) or claude")
    ap.add_argument("--remaining", action="store_true",
                    help="with --out and the selection args: print done / total / remaining runs; runs nothing")
    ap.add_argument("--arms", default=None, help=f"comma list (default: {','.join(ARMS)}; with --compare: the "
                                                 "arms both runs contain)")
    ap.add_argument("--stress-repeats", type=int, default=5)
    ap.add_argument("--llm-repeats", type=int, default=3)
    ap.add_argument("--max-exec", type=int, default=1000)
    ap.add_argument("--max-calls", type=int, default=15)
    ap.add_argument("--out", type=Path, default=None, help="default: runs/<timestamp>")
    ap.add_argument("--resume", action="store_true", help="continue an interrupted run in --out (rows.jsonl)")
    ap.add_argument("--allow-dirty", action="store_true",
                    help="run even with uncommitted code changes (development only; recorded as dirty)")
    ap.add_argument("--recorded", type=Path, default=None,
                    help="with --replay: a recorded run dir; replay its LLM-arm findings (recorded minimized inputs, "
                         "re-verified fresh) instead of shrinking again, so every prompt matches exactly")
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("RUN_A", "RUN_B"), default=None,
                    help="compare two run dirs (results.csv minus seconds/reverified, findings.jsonl minus seconds) "
                         "and exit 0 if identical, 1 otherwise; runs nothing")
    real = ap.add_argument_group("real providers (gemini, free tier)")
    real.add_argument("--model", default=None, help="required for gemini; part of the cache key")
    real.add_argument("--rpm", type=int, default=None, help="the project's requests/minute (AI Studio rate-limit page)")
    real.add_argument("--rpd", type=int, default=None, help="the project's requests/day (resets at midnight Pacific)")
    real.add_argument("--tpm", type=int, default=None, help="the project's input tokens/minute (optional)")
    real.add_argument("--rpd-reserve", type=int, default=5, help="requests/day left unused for other use (default 5)")
    ap.add_argument("--no-explain", action="store_true",
                    help="skip the post-finding explanation call (e.g. a smoke test of exactly --max-calls calls)")
    a = ap.parse_args(argv)
    if a.compare:
        arms = tuple(x for x in a.arms.split(",") if x) if a.arms else None
        if arms and (bad := set(arms) - set(ARMS)):
            ap.error(f"unknown arms {sorted(bad)}")
        for d in a.compare:
            if not (d / "results.csv").is_file() or not (d / "findings.jsonl").is_file():
                ap.error(f"{d}: not a finished run (needs results.csv and findings.jsonl)")
        identical, report = compare_runs(*a.compare, arms=arms)
        print(report)
        return 0 if identical else 1
    if a.recorded and not a.replay:
        ap.error("--recorded needs --replay")
    arms = tuple(x for x in a.arms.split(",") if x) if a.arms else ARMS
    if bad := set(arms) - set(ARMS):
        ap.error(f"unknown arms {sorted(bad)}")
    if a.remaining:
        if not a.out:
            ap.error("--remaining needs --out (the run to count)")
        planned = planned_runs(a.bugs, a.origin, arms, a.stress_repeats, a.llm_repeats)
        done = len(set(planned) & journal_runs(a.out))
        print(f"done {done} / total {len(planned)} / remaining {len(planned) - done}")
        return 0
    commit, code_changes, changes = git_state()
    if code_changes and not a.allow_dirty:
        ap.error(f"uncommitted code changes ({', '.join(code_changes[:8])}{' ...' if len(code_changes) > 8 else ''}): "
                 "commit first so the results are tied to one commit (or pass --allow-dirty for a dev run)")
    if a.resume and not a.out:
        ap.error("--resume needs --out (the run to continue)")
    mode = "replay" if a.replay else "record"
    limits = {"rpm": a.rpm, "rpd": a.rpd, "tpm": a.tpm}
    options: dict = {}
    if a.provider == "fake":
        if a.model or any(v is not None for v in limits.values()):
            ap.error("--model/--rpm/--rpd/--tpm are for real providers, not the fake")
    elif a.provider == "gemini":
        if not a.model:
            ap.error("--provider gemini needs --model (it is part of the cache key)")
        if mode == "record" and (a.rpm is None or a.rpd is None):
            ap.error("--provider gemini needs the project's --rpm and --rpd (AI Studio rate-limit page)")
        options = {"model": a.model, **limits, "rpd_reserve": a.rpd_reserve}
    provider = (get_provider(a.provider, cache_dir=a.cache_dir, mode=mode, **options)
                if set(arms) & set(LLM_MODES) else None)
    readiness = ""
    if provider is not None and mode == "record" and a.provider != "fake":
        try:
            readiness = provider.inner.check_ready()   # key, tier attestation, limits; sends nothing
        except (KeyFileError, ValueError) as e:
            ap.error(str(e))
        print(f"provider: {readiness}", file=sys.stderr)
    out = a.out or REPO / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    # One out dir = one commit: a resume on another HEAD would mix code versions in one result.
    commit_file = out / "commit"
    if a.resume and commit_file.is_file() and (started_at := commit_file.read_text().strip()) != commit:
        ap.error(f"--resume: {out} was started at commit {started_at[:12]} but HEAD is {commit[:12]}; "
                 "an out dir holds runs of one commit only (use a new --out)")
    out.mkdir(parents=True, exist_ok=True)
    if not (a.resume and commit_file.is_file()):
        commit_file.write_text(commit + "\n")
    meta = {"command": "python -m nexus.evaluate " + " ".join(argv if argv is not None else sys.argv[1:]),
            "provider": f"{provider.name}/{provider.model} (cache: {mode})" if provider else "none",
            **({"provider settings": readiness} if readiness else {}),
            "commit": commit,
            "dirty tree": ("yes: " + ", ".join(changes[:10]) + (" ..." if len(changes) > 10 else "")) if changes
                          else "no"}
    try:
        evaluate(out, provider, bugs=a.bugs, origin=a.origin, arms=arms, stress_repeats=a.stress_repeats,
                 llm_repeats=a.llm_repeats, max_exec=a.max_exec, max_calls=a.max_calls, meta=meta, log=lambda s: print(s, file=sys.stderr),
                 resume=a.resume, recorded=load_recorded(a.recorded) if a.recorded else None,
                 explain=not a.no_explain)
    except QuotaExhausted as e:
        # Clean stop: every finished run is already in rows.jsonl; the interrupted one is redone on --resume (its
        # recorded calls come back from the cache, without using quota).
        print(f"\n{e}\nCompleted runs are journaled in {out / 'rows.jsonl'}; no summary was written.", file=sys.stderr)
        return QUOTA_EXIT
    print(out / "summary.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
