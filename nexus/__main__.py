"""python -m nexus debug <problem> <submission.cpp> [--finder stress|llm] [--mode params|direct] [--replay]

Prints the finding JSON (contract 4) and an explanation, or exits 1 when nothing was found within budget.
The llm finder uses the offline FakeProvider by default; `--provider gemini --model M --rpm N --rpd N` uses the
free-tier Gemini client (the same checks as `python -m nexus.evaluate`). Stress gets a template explanation
(no LLM call).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from nexus.llm.quota import QuotaExhausted
from nexus.problem import Problem


def debug(a: argparse.Namespace) -> int:
    with Problem(a.problem) as p:
        sub = Path(a.submission)
        if a.finder == "stress":
            from nexus.stress import stress
            o = stress(p, sub, sizes=tuple(a.sizes.split(",")), budget=a.budget, seed=a.seed)
            f, explanation, attempts = o.finding, "", o.attempts
            if f:
                explanation = (f"Stress found it after {f.attempts} random inputs. On the minimized input the "
                               f"reference prints {f.expected.strip()[:80]!r}; the submission "
                               + (f"prints {f.got.strip()[:80]!r}" if f.verdict == "WA" else f"gets {f.verdict}")
                               + ".")
        else:
            from nexus.agent import run_agent
            from nexus.llm import get_provider
            mode = "replay" if a.replay else "record"
            options = {}
            if a.provider == "gemini":
                options = {"model": a.model, "rpm": a.rpm, "rpd": a.rpd, "tpm": a.tpm, "rpd_reserve": a.rpd_reserve}
            provider = get_provider(a.provider, cache_dir=a.cache_dir, mode=mode, **options)
            if a.provider != "fake" and mode == "record":
                print(f"provider: {provider.inner.check_ready()}", file=sys.stderr)  # sends nothing
            o = run_agent(p, sub, provider, mode=a.mode, max_executions=a.budget, max_calls=a.max_calls,
                          seed=a.seed)
            f, explanation, attempts = o.finding, o.explanation, o.executions
        if f is None:
            print(json.dumps({"problem": p.slug, "finding": None, "attempts": attempts}))
            return 1
        print(json.dumps(f.to_dict(), indent=2))
        print(f"\nExplanation: {explanation}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nexus")
    sp = ap.add_subparsers(dest="cmd", required=True)
    d = sp.add_parser("debug", help="find and explain an input that breaks a submission")
    d.add_argument("problem")
    d.add_argument("submission")
    d.add_argument("--finder", choices=("stress", "llm"), default="stress")
    d.add_argument("--budget", type=int, default=1000, help="max submission executions")
    d.add_argument("--seed", type=int, default=0)
    d.add_argument("--sizes", default="tiny,small", help="stress only")
    d.add_argument("--mode", choices=("params", "direct"), default="params", help="llm only")
    d.add_argument("--provider", default="fake", choices=("fake", "gemini"), help="llm only")
    d.add_argument("--max-calls", type=int, default=15, help="llm only")
    d.add_argument("--replay", action="store_true", help="llm only: answer from the cache, offline")
    d.add_argument("--cache-dir", type=Path, default=None, help="llm only (default: runs/llm_cache)")
    d.add_argument("--model", default=None, help="gemini only: a free-tier model")
    d.add_argument("--rpm", type=int, default=None, help="gemini only: the project's requests/minute")
    d.add_argument("--rpd", type=int, default=None, help="gemini only: the project's requests/day")
    d.add_argument("--tpm", type=int, default=None, help="gemini only: input tokens/minute (optional)")
    d.add_argument("--rpd-reserve", type=int, default=5, help="gemini only (default 5)")
    a = ap.parse_args(argv)
    if a.finder == "llm" and a.provider == "gemini":
        if not a.model:
            ap.error("--provider gemini needs --model (it is part of the cache key)")
        if not a.replay and (a.rpm is None or a.rpd is None):
            ap.error("--provider gemini needs the project's --rpm and --rpd (AI Studio rate-limit page)")
    if a.provider == "fake" and (a.model or a.rpm is not None or a.rpd is not None or a.tpm is not None):
        ap.error("--model/--rpm/--rpd/--tpm are for --provider gemini")
    try:
        return debug(a)
    except QuotaExhausted as e:
        print(str(e), file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
