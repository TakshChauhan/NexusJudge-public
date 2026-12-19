"""The LLM finder (docs/ARCHITECTURE.md, "The LLM agent").

The model sees: the statement, the constraints and limits, the submission's source with comments stripped
(under a neutral id), the param schema (params mode), and its own previous candidates with their results.
It never sees: the bug's file name, label, category, origin or notes, ref.cpp, brute.cpp, or the fixed tests.

It replies with JSON data only. A malformed reply, or a candidate that fails the schema or the validator, is
fed back as an error and never runs. Valid candidates go through nexus/verify.py; the first failing one
becomes the finding, which is shrunk (keeping its verdict) and then explained in one more call.

Replaying recorded findings (`recorded=`): the search runs as usual (LLM calls come from the cache), but the
first failing input must equal the recorded one, and instead of shrinking again (non-deterministic for
undefined-behaviour bugs) the recorded minimized input is re-checked through the verify gate and the recorded
finding is explained. So every LLM prompt matches the recorded run exactly. Any divergence raises
ReplayMismatch, like a cache miss.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from nexus import verify
from nexus.llm import Message, Provider
from nexus.params import ParamError
from nexus.problem import Problem
from nexus.shrink import ShrinkStats
from nexus.stress import Finding, shrink_failure, submission_name

MODES = ("direct", "params")
MAX_CANDIDATES = 8
MAX_TOKENS = 4096
EXPLAIN_MAX_TOKENS = 400
SHOW_INPUT_CHARS = 300   # how much of a past input the feedback echoes back
SHOW_OUTPUT_CHARS = 2000  # expected/got in the explanation prompt

SYSTEM = """You find inputs that make a C++ submission to a competitive programming problem fail: wrong \
answer, runtime error, time limit or memory limit. You cannot run code. Each candidate you propose is \
checked by the problem's validator, then run on a reference solution and on the submission; the outputs are \
compared token by token.

Reply with exactly one JSON object and nothing else:
{format}
At most {k} candidates per reply. An input is the complete raw stdin text and must satisfy the input format \
and every constraint exactly; an invalid candidate is not run and its error is reported back to you. \
Think about what the code gets wrong, then target it: boundary values, sizes, overflow, equal elements, \
special structure, worst cases for running time."""

FORMAT_DIRECT = '{"hypothesis": "<what you think is wrong>", "inputs": ["<raw input text>", ...]}'
FORMAT_PARAMS = ('{"hypothesis": "<what you think is wrong>", "inputs": ["<raw input text>", ...], '
                 '"params": [{<generator params>}, ...]}\n'
                 'Each params object asks our own input generator for one input; omitted params take their '
                 'defaults. Use params for large or structured inputs (e.g. n = 200000) instead of writing '
                 'them out.')

EXPLAIN_SYSTEM = """You explain why a C++ submission fails on a verified input. Use only the evidence given: \
the code, the input, the expected output and the submission's output. At most 3 sentences. Name the line or \
construct at fault and why it produces this output."""


class ReplayMismatch(RuntimeError):
    """A replay of recorded findings diverged from the recorded run. Never papered over."""


class ReplyError(ValueError):
    """The model's reply can't be used at all (not JSON, wrong shape, too many candidates)."""


# --- what the model sees ---------------------------------------------------------------------------------

def strip_comments(src: str) -> str:
    """Remove // and /* */ comments, leaving string and char literals intact. Blank lines collapse."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            while i < n and src[i] != "\n":
                i += 1
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    lines = [ln.rstrip() for ln in "".join(out).split("\n")]
    return "\n".join(ln for ln in lines if ln.strip()) + "\n"


def sub_id(stripped: str) -> str:
    return "sub_" + hashlib.sha256(stripped.encode()).hexdigest()[:10]


def initial_messages(problem: Problem, source: str, mode: str) -> list[Message]:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    stripped = strip_comments(source)
    fmt = FORMAT_PARAMS if mode == "params" else FORMAT_DIRECT
    statement = (problem.root / "statement.md").read_text()
    parts = [
        f"## Problem\n\n{statement.strip()}",
        f"Constraints: {problem.meta['constraints']}. Time limit {problem.meta['time_ms']} ms, "
        f"memory limit {problem.meta['mem_mb']} MB.",
        f"## Submission {sub_id(stripped)}\n\n```cpp\n{stripped}```",
    ]
    if mode == "params":
        schema = "{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in problem.param_schema.items())
        parts.append(f"## Generator params\n\n<param_schema>\n{schema}\n}}\n</param_schema>")
    parts.append("Propose candidates as JSON.")
    return [{"role": "system", "content": SYSTEM.format(format=fmt, k=MAX_CANDIDATES)},
            {"role": "user", "content": "\n\n".join(parts)}]


# --- parsing the reply -----------------------------------------------------------------------------------

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


_DECODER = json.JSONDecoder()


def _last_answer_object(text: str) -> dict | None:
    """The last complete top-level JSON object in text that has an "inputs" or "params" key, or None.
    Objects nested inside a decoded one are skipped, so a param object is never mistaken for the answer."""
    found, i = None, text.find("{")
    while i != -1:
        try:
            obj, end = _DECODER.raw_decode(text, i)
        except json.JSONDecodeError:
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict) and ("inputs" in obj or "params" in obj):
            found = obj
        i = text.find("{", end)
    return found


def parse_reply(text: str, mode: str) -> tuple[list[str], list[dict], str]:
    """(inputs, params, hypothesis), or ReplyError. Accepts one JSON object, optionally in a ``` fence.

    If neither the fence body nor the whole text is valid JSON, the last complete answer object in the text
    is used: the M3b pilot had usable objects after prose, without a fence, or followed by a stray `}`. Only
    the extraction is lenient: invalid JSON (LaTeX escapes, code in strings) is still rejected, with the same
    message as before, and the schema below applies unchanged."""
    m = _FENCE.search(text)
    body = (m.group(1) if m else text).strip()
    try:
        obj = json.loads(body)
    except json.JSONDecodeError as e:
        obj = _last_answer_object(text)
        if obj is None:
            raise ReplyError(f"reply is not valid JSON ({e.msg} at char {e.pos})") from None
    if not isinstance(obj, dict):
        raise ReplyError("reply must be a JSON object")
    allowed = {"hypothesis", "inputs"} | ({"params"} if mode == "params" else set())
    extra = sorted(set(obj) - allowed)
    if extra:
        raise ReplyError(f"unexpected keys {extra}; allowed: {sorted(allowed)}")
    inputs, params = obj.get("inputs", []), obj.get("params", [])
    if not isinstance(inputs, list) or not all(isinstance(x, str) for x in inputs):
        raise ReplyError("inputs must be a list of strings")
    if not isinstance(params, list):
        raise ReplyError("params must be a list of objects")
    if len(inputs) + len(params) > MAX_CANDIDATES:
        raise ReplyError(f"{len(inputs) + len(params)} candidates; at most {MAX_CANDIDATES} per reply")
    hyp = obj.get("hypothesis", "")
    return inputs, params, hyp if isinstance(hyp, str) else str(hyp)


# --- the loop --------------------------------------------------------------------------------------------

@dataclass
class AgentOutcome:
    finding: Finding | None
    executions: int                  # submission runs on candidates (shrinking not counted, as in stress)
    calls: int                       # search calls (the explanation call is separate)
    tokens_in: int = 0
    tokens_out: int = 0
    explain_calls: int = 0
    explanation: str = ""
    invalid: int = 0                 # candidates rejected before running
    bad_replies: int = 0             # replies that weren't usable JSON
    seconds: float = 0.0
    shrink: ShrinkStats | None = None
    hypotheses: list[str] = field(default_factory=list)
    transcript: list[Message] = field(default_factory=list)


def _show(text: str) -> str:
    t = text if len(text) <= SHOW_INPUT_CHARS else text[:SHOW_INPUT_CHARS] + f"... ({len(text)} bytes)"
    return json.dumps(t)


def run_agent(problem: Problem, sub_src: Path | str, provider: Provider, *, mode: str = "params",
              max_executions: int = 1000, max_calls: int = 15, seed: int = 0, shrink: bool = True,
              explain: bool = True, recorded: dict | None = None) -> AgentOutcome:
    """recorded: {"finding": <recorded finding dict> | None} for this run, to replay recorded findings."""
    start = time.monotonic()
    source = Path(sub_src).read_text()
    sub = problem.compiled(sub_src)
    messages = initial_messages(problem, source, mode)
    out = AgentOutcome(finding=None, executions=0, calls=0)
    tried: dict[str, str] = {}  # input text -> result already reported
    failing = None

    def ask(msgs: list[Message], max_tokens: int) -> str:
        c = provider.complete(msgs, max_tokens, seed=seed)
        out.tokens_in += c.usage.input_tokens
        out.tokens_out += c.usage.output_tokens + c.usage.thinking_tokens  # billed output; thinking is 0 for the fake
        return c.text

    while out.calls < max_calls and out.executions < max_executions:
        reply = ask(messages, MAX_TOKENS)
        out.calls += 1
        messages.append({"role": "assistant", "content": reply})
        try:
            inputs, params, hyp = parse_reply(reply, mode)
        except ReplyError as e:
            out.bad_replies += 1
            messages.append({"role": "user", "content": f"Your reply was rejected: {e}. Nothing was run. "
                             "Reply with exactly one JSON object in the format described."})
            continue
        out.hypotheses.append(hyp)

        lines = []
        candidates = [("input", i, x) for i, x in enumerate(inputs, 1)] + \
                     [("params", i, x) for i, x in enumerate(params, 1)]
        for kind, i, cand in candidates:
            label = f"{kind} #{i}"
            if failing or out.executions >= max_executions:
                lines.append(f"{label}: not run ({'budget exhausted' if not failing else 'stopped'})")
                continue
            if kind == "params":
                label += f" {json.dumps(cand, sort_keys=True)}"
                try:
                    text = problem.gen_params(seed, cand)
                except (ParamError, TypeError) as e:
                    out.invalid += 1
                    lines.append(f"{label}: invalid params: {e}")
                    continue
            else:
                text = cand
                label += f" {_show(text)}"
            try:
                problem.validate(text)
            except Exception as e:  # validator reasons are free-form
                out.invalid += 1
                lines.append(f"{label}: invalid input: {e}")
                continue
            if text in tried:
                lines.append(f"{label}: already tried ({tried[text]}); not run again")
                continue
            c = verify.check(problem, sub, text)
            out.executions += 1
            if c.failing:
                failing = (text, c)
                lines.append(f"{label}: FAILS ({c.verdict})")
            else:
                tried[text] = "passed"
                lines.append(f"{label}: passed")
        if failing:
            break
        messages.append({"role": "user", "content": "Results:\n" + "\n".join(lines or ["(no candidates)"])
                         + f"\n\nExecutions used: {out.executions} / {max_executions}. Calls used: "
                           f"{out.calls} / {max_calls}. No failing input yet; propose new candidates."})

    out.transcript = messages
    if recorded is not None and (failing is None) != (recorded["finding"] is None):
        raise ReplayMismatch(f"{problem.slug}: replay {'found' if failing else 'missed'} what the recorded run "
                             f"{'missed' if failing else 'found'}")
    if failing:
        text, c = failing
        if recorded is None:
            minimized, mc, out.shrink, unstable = shrink_failure(problem, sub, text, c, shrink)
            expected, got, verdict = mc.expected, mc.got, mc.verdict
        else:
            rf = recorded["finding"]
            if text != rf["input"]:
                raise ReplayMismatch(f"{problem.slug}: replay's failing input differs from the recorded one")
            minimized, unstable = rf["minimized_input"], rf["shrink_unstable"]
            if not verify.check(problem, sub, minimized).failing:  # fresh gate; a verdict flip is left to reverify
                raise ReplayMismatch(f"{problem.slug}: the recorded minimized input no longer fails")
            expected, got, verdict = rf["expected"], rf["got"], rf["verdict"]
        out.finding = Finding(problem=problem.slug, submission=submission_name(problem, sub_src), finder="llm",
                              input=text, minimized_input=minimized, expected=expected, got=got,
                              verdict=verdict, attempts=out.executions, llm_calls=out.calls,
                              seconds=round(time.monotonic() - start, 3), shrink_unstable=unstable)
        if explain:
            out.explanation = explain_finding(problem, source, out.finding, ask)
            out.explain_calls = 1
    out.seconds = round(time.monotonic() - start, 3)
    return out


def explain_messages(problem: Problem, source: str, f: Finding) -> list[Message]:
    stripped = strip_comments(source)

    def cut(s: str) -> str:
        return s if len(s) <= SHOW_OUTPUT_CHARS else s[:SHOW_OUTPUT_CHARS] + f"... ({len(s)} chars)"

    statement = (problem.root / "statement.md").read_text().strip()
    return [{"role": "system", "content": EXPLAIN_SYSTEM},
            {"role": "user", "content": f"## Problem\n\n{statement}\n\n## Submission {sub_id(stripped)}\n\n"
                                        f"```cpp\n{stripped}```\n\nInput:\n{cut(f.minimized_input)}\n\n"
                                        f"Expected output:\n{cut(f.expected)}\n\nSubmission output:\n"
                                        f"{cut(f.got)}\n\nVerdict: {f.verdict}"}]


def explain_finding(problem: Problem, source: str, f: Finding, ask) -> str:
    return ask(explain_messages(problem, source, f), EXPLAIN_MAX_TOKENS).strip()
