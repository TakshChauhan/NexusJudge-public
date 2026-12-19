"""M3b analysis: tables from a finished eval run (docs/RESULTS.md).

    python -m nexus.analyze RUN [--stress-from RUN2] [--fake FAKE_RUN ...] [--ledger LEDGER.jsonl] [--out FILE]

--stress-from takes the stress-arm rows from RUN2's results.csv and the LLM-arm rows and findings from RUN, for
an LLM-only replay (README, "Reproduce the results"): the stress arms aren't replayed, they're read as recorded.

RUN may hold results.csv alone (results/m3b-rows): every table is then built, and the LLM-only finds are listed
without their inputs and explanations.

Reads files only: RUN/results.csv and RUN/findings.jsonl (and the same two files of each --fake run), plus,
for the quota section, the plain-JSONL quota ledger (the only record of requests sent, 429s and retries).
Standard library only. It imports nothing from nexus, so it can never reach the engine or a provider.

Conventions (as in summary.md):
- stress arms are scored out of sample: repeat 0 (seed 0) set the stress labels and selected the
  stress_resistant subset, so only repeats 1-4 count;
- a bug counts as "found" by an arm if any of that arm's counted runs found it;
- every rate carries a Wilson 95% interval; paired bug-level comparisons use an exact McNemar test (two-sided
  binomial on the discordant bugs).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

STRESS_ARMS = ("random-tiny", "random-mixed", "random-max")
LLM_ARMS = ("llm-direct", "llm-params")
ARMS = STRESS_ARMS + LLM_ARMS
SELECTION_REP = 0
Z95 = 1.959963984540054
IST = timezone(timedelta(hours=5, minutes=30))
INT_COLS = ("rep", "executions", "llm_calls", "explain_calls", "tokens_in", "tokens_out", "invalid", "bad_replies",
            "input_bytes", "minimized_bytes", "minimized_items", "hack_bytes")


# --- statistics --------------------------------------------------------------------------------------------

def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials."""
    if n <= 0:
        raise ValueError("wilson: n must be positive")
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value for b and c discordant pairs (binomial, p = 1/2)."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def rate(k: int, n: int) -> str:
    if n == 0:
        return "—"
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.0f}% ({k}/{n}) [{100 * lo:.0f}–{100 * hi:.0f}]"


def paired(a: dict, b: dict) -> dict:
    """Bug-level 2x2 for two finders over the bugs both have: a, b map bug -> found (bool)."""
    keys = sorted(set(a) & set(b))
    c = Counter((a[k], b[k]) for k in keys)
    both, a_only, b_only, neither = c[(True, True)], c[(True, False)], c[(False, True)], c[(False, False)]
    return {"bugs": len(keys), "both": both, "a_only": a_only, "b_only": b_only, "neither": neither,
            "p": mcnemar_exact(a_only, b_only)}


# --- loading -----------------------------------------------------------------------------------------------

def load_rows(run: Path) -> list[dict]:
    rows = []
    with open(Path(run) / "results.csv", newline="") as f:
        for r in csv.DictReader(f):
            for k in INT_COLS:
                r[k] = int(r[k])
            r["found"] = r["found"] == "True"
            r["seconds"] = float(r["seconds"])
            rows.append(r)
    return rows


def load_findings(run: Path) -> list[dict] | None:
    """None when the run dir has no findings.jsonl (recorded rows only)."""
    path = Path(run) / "findings.jsonl"
    if not path.is_file():
        return None
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def counted(rows: list[dict]) -> list[dict]:
    """Stress rows of repeats 1-4 and every LLM row (see the module docstring)."""
    return [r for r in rows if r["arm"] in LLM_ARMS or r["rep"] != SELECTION_REP]


def bug_found(rows: list[dict], arm: str, reps=None) -> dict:
    """(problem, bug) -> found by `arm` in any of its counted runs (or in `reps` only, if given)."""
    out: dict = {}
    for r in counted(rows):
        if r["arm"] == arm and (reps is None or r["rep"] in reps):
            key = (r["problem"], r["bug"])
            out[key] = out.get(key, False) or r["found"]
    return out


def stress_union(rows: list[dict]) -> dict:
    out: dict = {}
    for arm in STRESS_ARMS:
        for k, v in bug_found(rows, arm).items():
            out[k] = out.get(k, False) or v
    return out


def best_stress_arm(rows: list[dict]) -> str:
    present = [a for a in STRESS_ARMS if any(r["arm"] == a for r in rows)]
    return max(present, key=lambda a: (sum(bug_found(rows, a).values()), -STRESS_ARMS.index(a)))


# --- sections ----------------------------------------------------------------------------------------------

def _arms(rows):
    return [a for a in ARMS if any(r["arm"] == a for r in rows)]


def grid(rows: list[dict], key, title: str) -> list[str]:
    arms, rs = _arms(rows), counted(rows)
    out = [f"### {title}", "", "| | " + " | ".join(arms) + " |", "|---" * (len(arms) + 1) + "|"]
    for k in sorted({key(r) for r in rs}):
        cells = []
        for a in arms:
            sel = [r for r in rs if key(r) == k and r["arm"] == a]
            cells.append(rate(sum(r["found"] for r in sel), len(sel)))
        out.append(f"| {k} | " + " | ".join(cells) + " |")
    return out + [""]


def headline(rows: list[dict]) -> list[str]:
    best = best_stress_arm(rows)
    human, claude = (len({(r["problem"], r["bug"]) for r in rows if (r["origin"] == "claude") == c})
                     for c in (False, True))
    out = ["## Headline: bugs found, per arm (each bug counted once)", "",
           "A bug counts as found by a stress arm if any of its out-of-sample runs (seeds 1–4) found it, and by an "
           "LLM arm if its run found it. That gives stress 4 tries per bug against the LLM's 1.", "",
           f"| finder | human ({human}) | Claude-written ({claude}) | all bugs |", "|---|---|---|---|"]
    finders = [(a, bug_found(rows, a)) for a in _arms(rows)] + [("stress union (any stress arm)", stress_union(rows))]
    for name, f in finders:
        cells = []
        for origin in ("human", "claude", None):
            ks = [k for k in f if origin is None or _origin(rows, k) == origin]
            cells.append(rate(sum(f[k] for k in ks), len(ks)))
        out.append(f"| {name}{' (best stress arm)' if name == best else ''} | " + " | ".join(cells) + " |")
    return out + [""]


_ORIGIN_CACHE: dict = {}


def _origin(rows, key):
    if id(rows) not in _ORIGIN_CACHE:
        _ORIGIN_CACHE[id(rows)] = {(r["problem"], r["bug"]): ("claude" if r["origin"] == "claude" else "human")
                                   for r in rows}
    return _ORIGIN_CACHE[id(rows)][key]


def paired_section(rows: list[dict]) -> list[str]:
    best = best_stress_arm(rows)
    union, one_try = stress_union(rows), {a: bug_found(rows, a, reps={1}) for a in STRESS_ARMS}
    out = ["## Paired, per bug: each LLM arm vs stress", "",
           f"Best stress arm (most bugs found out of sample): **{best}**. Exact two-sided McNemar test on the "
           f"discordant bugs. Bugs cluster within {len({r['problem'] for r in rows})} problems, so these p-values are "
           "optimistic.", "",
           "| LLM arm | vs | bugs | both | LLM only | stress only | neither | McNemar p |",
           "|---|---|---|---|---|---|---|---|"]
    for arm in LLM_ARMS:
        f = bug_found(rows, arm)
        if not f:
            continue
        for label, s, origin in ((f"{best}, seeds 1–4", bug_found(rows, best), None),
                                 (f"{best}, seed 1 only (one try each)", one_try[best], None),
                                 ("stress union, seeds 1–4", union, None),
                                 (f"{best}, seeds 1–4; human bugs", bug_found(rows, best), "human"),
                                 (f"{best}, seeds 1–4; Claude-written", bug_found(rows, best), "claude"),
                                 ("stress union, seeds 1–4; human bugs", union, "human"),
                                 ("stress union, seeds 1–4; Claude-written", union, "claude")):
            a = {k: v for k, v in f.items() if origin is None or _origin(rows, k) == origin}
            p = paired(a, s)
            out.append(f"| {arm} | {label} | {p['bugs']} | {p['both']} | {p['a_only']} | {p['b_only']} | "
                       f"{p['neither']} | {p['p']:.3g} |")
    return out + [""]


def subset_section(rows: list[dict]) -> list[str]:
    sub = [r for r in rows if r["subset"] == "stress_resistant"]
    if not sub:
        return []
    arms, n_bugs = _arms(rows), len({(r["problem"], r["bug"]) for r in sub})
    out = ["## The stress_resistant subset: selected, not sampled", "",
           f"{n_bugs} CodeHacks bugs kept in M2c **because** random stress (seed 0) missed them. They are selected, not "
           "sampled: never read these as rates over human bugs. Stress columns: seeds 1–4 only.", "",
           "| problem | bug | category | hack bytes | " + " | ".join(arms) + " |", "|---|---|---|---|" + "---|" * len(arms)]
    for k in sorted({(r["problem"], r["bug"]) for r in sub}):
        rs = [r for r in counted(sub) if (r["problem"], r["bug"]) == k]
        any_row = next(r for r in sub if (r["problem"], r["bug"]) == k)
        cells = [f"{sum(r['found'] for r in rs if r['arm'] == a)}/{sum(1 for r in rs if r['arm'] == a)}" for a in arms]
        out.append(f"| {k[0]} | {k[1]} | {any_row['category']} | {any_row['hack_bytes']} | " + " | ".join(cells) + " |")
    tot = []
    for a in arms:
        sel = [r for r in counted(sub) if r["arm"] == a]
        tot.append(rate(sum(r["found"] for r in sel), len(sel)))
    out.append(f"| **all {n_bugs}, per run** | | | | " + " | ".join(tot) + " |")
    return out + [""]


def fake_section(rows: list[dict], fakes: list[tuple[str, list[dict]]]) -> list[str]:
    if not fakes:
        return []
    out = ["## Real model vs FakeProvider, same bugs", "",
           "FakeProvider is a deterministic heuristic responder (boundary values, param extremes), not a model. "
           "Paired on rep 0 (the same seed). The fake runs also have reps 1–2; their per-run rate over all reps is "
           "in the last column. `runs/m3a-fake` (M3a) and `runs/m3a-fake-v2` (M3a-fix) differ in their stress arms "
           "and in some LLM call counts and minimized sizes, but their LLM found/missed outcomes match.", "",
           "| arm | fake run | bugs | both | real only | fake only | neither | McNemar p | real rate | fake rate, rep 0 | fake rate, all reps |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, frows in fakes:
        for arm in LLM_ARMS:
            real = bug_found(rows, arm, reps={0})
            fake = bug_found(frows, arm, reps={0})
            if not real or not fake:
                continue
            p = paired(real, fake)
            keys = sorted(set(real) & set(fake))
            fall = [r for r in frows if r["arm"] == arm and (r["problem"], r["bug"]) in set(keys)]
            out.append(f"| {arm} | `{name}` | {p['bugs']} | {p['both']} | {p['a_only']} | {p['b_only']} | {p['neither']} | "
                       f"{p['p']:.3g} | {rate(sum(real[k] for k in keys), len(keys))} | "
                       f"{rate(sum(fake[k] for k in keys), len(keys))} | {rate(sum(r['found'] for r in fall), len(fall))} |")
    return out + [""]


def _median(xs):
    xs = list(xs)
    return f"{statistics.median(xs):.3g}" if xs else "—"


def cost_section(rows: list[dict]) -> list[str]:
    out = ["## Cost per arm", "",
           "| arm | runs | found | search calls | explain calls | search calls per finding | input tokens per finding | "
           "output+thinking tokens per finding | bad replies | invalid candidates |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for arm in LLM_ARMS:
        rs = [r for r in rows if r["arm"] == arm]
        if not rs:
            continue
        f = sum(r["found"] for r in rs)
        s, e = sum(r["llm_calls"] for r in rs), sum(r["explain_calls"] for r in rs)
        ti, to = sum(r["tokens_in"] for r in rs), sum(r["tokens_out"] for r in rs)
        per = lambda x, d=0: f"{x / f:,.{d}f}" if f else "—"
        bad = sum(r["bad_replies"] for r in rs)
        bad_pct = f" ({100 * bad / s:.1f}%)" if s else ""
        out.append(f"| {arm} | {len(rs)} | {f} | {s} | {e} | {per(s, 1)} | {per(ti)} | {per(to)} | "
                   f"{bad} of {s}{bad_pct} | {sum(r['invalid'] for r in rs)} |")
    out += ["", "Token counts include the explanation calls. Calls answered from the record cache (the pilot's "
            "reused runs) are counted here like any other call; the quota section counts requests actually sent.", ""]
    out += ["### Executions to first finding (found runs; stress: seeds 1–4)", "",
            "| arm | found runs | median | max |", "|---|---|---|---|"]
    for arm in _arms(rows):
        ex = [r["executions"] for r in counted(rows) if r["arm"] == arm and r["found"]]
        out.append(f"| {arm} | {len(ex)} | {_median(ex)} | {max(ex) if ex else '—'} |")
    out += ["", "### Minimized input vs the human hack (CodeHacks bugs, found runs; stress: seeds 1–4)", "",
            "| arm | found runs | median minimized bytes | median hack bytes (same runs) | median minimized / hack |",
            "|---|---|---|---|---|"]
    for arm in _arms(rows):
        rs = [r for r in counted(rows) if r["arm"] == arm and r["found"] and r["hack_bytes"] > 0]
        out.append(f"| {arm} | {len(rs)} | {_median(r['minimized_bytes'] for r in rs)} | "
                   f"{_median(r['hack_bytes'] for r in rs)} | {_median(r['minimized_bytes'] / r['hack_bytes'] for r in rs)} |")
    return out + [""]


_QUOTA = re.compile(r"Quota exceeded for metric: (\S+), limit: (\d+), model: ([\w.-]+), description: ([^.]+)")


def ledger_section(path: Path) -> list[str]:
    lines = [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
    req = [e for e in lines if e["kind"] == "request"]
    out = ["## Quota: every request sent (the project ledger)", "",
           f"`{path}`: {len(req)} requests, all on the free tier. Calls answered from the cache never reach the ledger.",
           "", "| Pacific day | requests | HTTP 200 | no status (connection) | 5xx | 429 |", "|---|---|---|---|---|---|"]
    for day in sorted({e["pacific_date"] for e in req}):
        d = [e for e in req if e["pacific_date"] == day]
        st = Counter(e["status"] for e in d)
        out.append(f"| {day} | {len(d)} | {st[200]} | {st[None]} | {sum(v for k, v in st.items() if k and k >= 500)} | "
                   f"{st[429]} |")
    fin = Counter(e["note"] for e in req if e["status"] == 200)
    out += ["", "Finish reasons of the answered requests: " + ", ".join(f"`{k}` {v}" for k, v in fin.most_common()) + ".",
            "`MAX_TOKENS` (truncated) and empty replies are counted as bad replies and fed back to the model; "
            "they cost one search call and run nothing.", "",
            "| when (IST) | status | what | handled | next request |", "|---|---|---|---|---|"]
    for i, e in enumerate(lines):
        if e["kind"] != "request" or e["status"] == 200:
            continue
        nxt = next((x for x in lines[i + 1:] if x["kind"] == "request"), None)
        after = next((x for x in lines[i + 1:i + 2]), None)
        when = datetime.fromtimestamp(e["time"], IST).strftime("%Y-%m-%d %H:%M")
        if e["status"] == 429:
            m = _QUOTA.search(e["note"])
            what = f"`{m.group(1)}`, limit {m.group(2)}: {m.group(4)}" if m else e["note"][:160]
            daily = after is not None and after["kind"] == "quota_exhausted"
            handled = ("daily quota: stop for the day (exit 4), resumed with --resume after the reset" if daily
                       else "per-minute: waited and retried")
        elif e["status"] is None:
            what, handled = e["note"][:80], "no HTTP status: retried with backoff"
        else:
            what, handled = e["note"][:80], "server error: retried with backoff"
        nx = "—" if nxt is None else f"{nxt['status']} ({datetime.fromtimestamp(nxt['time'], IST):%m-%d %H:%M})"
        out.append(f"| {when} | {e['status']} | {what} | {handled} | {nx} |")
    return out + [""]


SHOW_CHARS = 120


def show(text: str) -> str:
    """A recorded value for the report: JSON-escaped, cut at SHOW_CHARS with its size and sha256 (to find it in
    findings.jsonl) when longer."""
    if len(text) <= SHOW_CHARS:
        return f"`{json.dumps(text)}`"
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    return f"`{json.dumps(text[:SHOW_CHARS])}`… ({len(text.encode()):,} bytes, sha256 {digest}…)"


def llm_only_section(rows: list[dict], findings: list[dict] | None) -> list[str]:
    union = stress_union(rows)
    out = ["## Every LLM-only find (no stress arm found the bug with seeds 1–4)", ""]
    llm_only = sorted(k for k in union if not union[k] and any(bug_found(rows, a).get(k) for a in LLM_ARMS))
    if not llm_only:
        return out + ["**None.** No LLM arm found a bug that every stress arm missed.", ""]
    if findings is None:
        return out + [f"{len(llm_only)} bugs. This run dir has no findings.jsonl, so only the names are listed.", "",
                      *(f"- {p} / {b}" for p, b in llm_only), ""]
    by_key = defaultdict(list)
    for f in findings:
        if f["arm"] in LLM_ARMS:
            by_key[(f["problem"], Path(f["submission"]).stem)].append(f)
    meta = {(r["problem"], r["bug"]): r for r in rows}
    out.append(f"{len(llm_only)} bugs. Minimized input, expected and got are shown as recorded (JSON-escaped; values "
               f"over {SHOW_CHARS} chars are cut, with their size and sha256).")
    for k in llm_only:
        r = meta[k]
        out += ["", f"### {k[0]} / {k[1]} ({r['origin']}, {r['category']}, stress label {r['stress_label']})"]
        for f in sorted(by_key.get(k, []), key=lambda f: f["arm"]):
            expl = " ".join(f.get("explanation", "").split()) or "(none)"
            out += [f"- **{f['arm']}**: verdict **{f['verdict']}**; minimized input {show(f['minimized_input'])}; "
                    f"expected {show(f['expected'])}, got {show(f['got'])}",
                    f"  - explanation: {expl}"]
    return out + [""]


def with_stress_from(rows: list[dict], stress_run: Path) -> list[dict]:
    """RUN's LLM-arm rows plus stress_run's stress-arm rows. RUN must have no stress rows of its own, so no row
    can come from two places."""
    if own := sorted({r["arm"] for r in rows if r["arm"] in STRESS_ARMS}):
        raise ValueError(f"--stress-from: the run already has stress rows ({', '.join(own)})")
    return [r for r in load_rows(stress_run) if r["arm"] in STRESS_ARMS] + [r for r in rows if r["arm"] in LLM_ARMS]


def report(run: Path, fakes: list[Path] = (), ledger: Path | None = None, stress_from: Path | None = None) -> str:
    rows, findings = load_rows(run), load_findings(run)
    if stress_from is not None:
        rows = with_stress_from(rows, stress_from)
    fake_rows = [(str(p), load_rows(p)) for p in fakes]
    title = f"# Analysis of `{run}`" + (f" (stress rows from `{stress_from}`)" if stress_from else "")
    n_findings = sum(r["found"] for r in rows) if findings is None else len(findings)
    out = [title, "",
           f"{len({(r['problem'], r['bug']) for r in rows})} bugs, {len(rows)} runs, {n_findings} findings. "
           "Rates: found / runs, Wilson 95% interval in brackets. Stress arms: seeds 1–4 only (seed 0 selected "
           "the subset and set the labels). Runs of one bug are not independent, so per-run intervals are optimistic.",
           ""]
    out += headline(rows) + paired_section(rows)
    out += ["## Detection rate per run", ""]
    out += grid(rows, lambda r: r["origin"], "Origin × arm")
    out += grid(rows, lambda r: r["stress_label"], "Stress label × arm")
    out += grid(rows, lambda r: r["category"], "Category × arm")
    out += subset_section(rows) + fake_section(rows, fake_rows) + cost_section(rows)
    if ledger:
        out += ledger_section(ledger)
    out += llm_only_section(rows, findings)
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nexus.analyze", description=__doc__.splitlines()[0])
    ap.add_argument("run", type=Path)
    ap.add_argument("--stress-from", type=Path, default=None,
                    help="take the stress-arm rows from this run (RUN then holds only LLM arms, e.g. a replay)")
    ap.add_argument("--fake", type=Path, action="append", default=[], help="a FakeProvider run to compare against")
    ap.add_argument("--ledger", type=Path, default=None, help="the quota ledger (runs/quota/<provider>__<model>.jsonl)")
    ap.add_argument("--out", type=Path, default=None, help="write the markdown here (refuses to overwrite)")
    a = ap.parse_args(argv)
    try:
        text = report(a.run, a.fake, a.ledger, a.stress_from)
    except ValueError as e:
        ap.error(str(e))
    if a.out:
        if a.out.exists():
            ap.error(f"{a.out} exists; analyze never overwrites a file")
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n")
        print(a.out)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
