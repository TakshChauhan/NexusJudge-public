"""FakeProvider: deterministic, scripted responses. All tests and the offline eval use it.

A response depends only on (messages, seed), never on hidden state, so the record/replay cache stays exact.
`heuristic_responder` is a stand-in "model" for proving the pipeline end to end. It reads only what the
prompt shows (the statement's example and the param schema) and tries boundary values. Its detection
numbers say nothing about a real LLM.
"""

from __future__ import annotations

import itertools
import json
import math
import random
import re
from collections.abc import Callable, Sequence

from nexus.llm import Completion, Message, Usage

Responder = Callable[[list[Message], int], str]


def approx_tokens(text: str) -> int:
    return math.ceil(len(text) / 4)


class FakeProvider:
    name = "fake"

    def __init__(self, script: Sequence[str] | Responder, model: str = "scripted-v1"):
        """script: a list (reply i answers the conversation with i assistant turns so far; the last reply
        repeats), or a function (messages, seed) -> text."""
        self.script, self.model = script, model
        self.calls = 0

    def complete(self, messages: list[Message], max_tokens: int, *, seed: int = 0) -> Completion:
        self.calls += 1
        if callable(self.script):
            text = self.script(messages, seed)
        else:
            turn = sum(m["role"] == "assistant" for m in messages)
            text = self.script[min(turn, len(self.script) - 1)]
        text = text[: max_tokens * 4]
        return Completion(text=text, usage=Usage(approx_tokens("".join(m["content"] for m in messages)),
                                                 approx_tokens(text)))


# --- heuristic responder ---------------------------------------------------------------------------------

_SCHEMA = re.compile(r"<param_schema>\s*(\{.*?\})\s*</param_schema>", re.S)
_EXAMPLE = re.compile(r"Input (`[^`]*`(?: / `[^`]*`)*)")
_EXPLAIN = re.compile(r"Expected output:\n(.*?)\n\nSubmission output:\n(.*?)\n\nVerdict: (\w+)", re.S)
BOUNDARY_VALUES = (10**9, -10**9, 0, 1, -1, 10**9 - 1, 2)


def _example_input(text: str) -> list[list[str]] | None:
    m = _EXAMPLE.search(text)
    if not m:
        return None
    return [part.strip("` ").split() for part in m.group(1).split(" / ")]


def _direct_candidates(example: list[list[str]], rng: random.Random) -> list[str]:
    """Keep the example's first line (counts), replace every later number."""
    head, body = example[0], example[1:]
    variants = [[[str(v)] * len(line) for line in body] for v in BOUNDARY_VALUES]
    variants.append([[str(-int(t)) for t in line] for line in body])
    variants.append([[str(max(-10**9, min(10**9, int(t) * 10**8))) for t in line] for line in body])
    rng.shuffle(variants)
    return ["\n".join([" ".join(head)] + [" ".join(line) for line in v]) + "\n" for v in variants]


def _param_candidates(schema: dict, rng: random.Random) -> list[dict]:
    """Every combination of each param's boundary values (int: min, max, default, 0) and enum choices,
    shuffled. Works for any schema."""
    def values(spec: dict) -> list:
        if spec["type"] == "enum":
            return list(spec["choices"])
        return sorted({spec["min"], spec["max"], spec["default"]} | ({0} if spec["min"] <= 0 <= spec["max"] else set()))

    names = list(schema)
    combos = itertools.product(*(values(schema[k]) for k in names))
    out = [dict(zip(names, c)) for c in itertools.islice(combos, 20000)]
    rng.shuffle(out)
    return out


def heuristic_responder(messages: list[Message], seed: int) -> str:
    system = messages[0]["content"]
    if "explain" in system.lower() and "Verdict:" in messages[-1]["content"]:
        m = _EXPLAIN.search(messages[-1]["content"])
        if not m:
            return "The submission's output differs from the expected output on this input."
        exp, got, verdict = m.group(1).strip(), m.group(2).strip(), m.group(3)
        return (f"On the minimized input the expected output is {exp[:80]!r} but the submission gives "
                f"{got[:80]!r} ({verdict}); the code mishandles the boundary values in this input.")

    turn = sum(m["role"] == "assistant" for m in messages)
    if turn == 0:
        return "Let me think about the boundaries first."  # not JSON: exercises the error path
    first = messages[1]["content"]
    rng = random.Random(seed)
    example = _example_input(first)
    direct = _direct_candidates(example, rng) if example else []
    sm = _SCHEMA.search(first)
    params = _param_candidates(json.loads(sm.group(1)), rng) if sm else []
    if params:  # half inputs, half params
        i = turn - 1
        batch = {"inputs": direct[4 * i: 4 * i + 4], "params": params[4 * i: 4 * i + 4]}
    else:
        batch = {"inputs": direct[8 * (turn - 1): 8 * turn]}
    batch["hypothesis"] = "boundary values (extremes, equal values, sizes 1 and max) may break it"
    return "```json\n" + json.dumps(batch) + "\n```"
