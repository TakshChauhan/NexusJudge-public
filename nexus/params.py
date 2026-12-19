"""Parametric generators: how the LLM asks for large or structured inputs without writing code.

Each problem's gen.py declares PARAMS (a schema) and gen_params(seed, **params). The LLM only picks values;
our trusted code builds the input. Params are checked against the schema before gen_params runs, and the
generated text still goes through the validator and the full verification gate.

Schema: {name: {"type": "int", "min": a, "max": b, "default": d, "doc": "..."}
               | {"type": "enum", "choices": [...], "default": d, "doc": "..."}}
"""

from __future__ import annotations

import json
import random

ARRAY_PATTERNS = ("random", "all_equal", "zeros", "sorted", "reverse", "all_negative", "alternating")


class ParamError(ValueError):
    """Params that don't fit the schema or can't produce a valid input. Fed back to the LLM."""


def check_schema(schema: dict) -> None:
    """The schema itself is well-formed (run once when a problem loads)."""
    if not isinstance(schema, dict) or not schema:
        raise ValueError("PARAMS must be a non-empty dict")
    for name, spec in schema.items():
        t = spec.get("type")
        if t == "int":
            if not (isinstance(spec.get("min"), int) and isinstance(spec.get("max"), int)
                    and spec["min"] <= spec.get("default", spec["min"]) <= spec["max"]):
                raise ValueError(f"PARAMS[{name}]: int needs min <= default <= max")
        elif t == "enum":
            if not spec.get("choices") or spec.get("default", spec["choices"][0]) not in spec["choices"]:
                raise ValueError(f"PARAMS[{name}]: enum needs choices containing the default")
        else:
            raise ValueError(f"PARAMS[{name}]: unknown type {t!r}")
        if "default" not in spec:
            raise ValueError(f"PARAMS[{name}]: missing default")


def validate_params(schema: dict, params: object) -> dict:
    """Type and range checks; unknown names are errors. Returns params with defaults filled in."""
    if not isinstance(params, dict):
        raise ParamError(f"params must be a JSON object, got {type(params).__name__}")
    unknown = sorted(set(params) - set(schema))
    if unknown:
        raise ParamError(f"unknown params {unknown}; allowed: {sorted(schema)}")
    out = {}
    for name, spec in schema.items():
        v = params.get(name, spec["default"])
        if spec["type"] == "int":
            if isinstance(v, bool) or not isinstance(v, int):
                raise ParamError(f"{name} must be an integer, got {v!r}")
            if not spec["min"] <= v <= spec["max"]:
                raise ParamError(f"{name}={v} not in [{spec['min']}, {spec['max']}]")
        elif v not in spec["choices"]:
            raise ParamError(f"{name}={v!r} not one of {spec['choices']}")
        out[name] = v
    return out


def rng_for(slug: str, seed: int, params: dict) -> random.Random:
    return random.Random(f"{slug}-params-{seed}-{json.dumps(params, sort_keys=True)}")


def array(rng: random.Random, n: int, lo: int, hi: int, pattern: str) -> list[int]:
    """n values in [lo, hi] shaped by pattern (ARRAY_PATTERNS)."""
    if lo > hi:
        raise ParamError(f"lo={lo} > hi={hi}")
    if pattern == "random":
        return [rng.randint(lo, hi) for _ in range(n)]
    if pattern == "all_equal":
        return [rng.randint(lo, hi)] * n
    if pattern == "zeros":
        if not lo <= 0 <= hi:
            raise ParamError("pattern zeros needs lo <= 0 <= hi")
        return [0] * n
    if pattern == "sorted":
        return sorted(rng.randint(lo, hi) for _ in range(n))
    if pattern == "reverse":
        return sorted((rng.randint(lo, hi) for _ in range(n)), reverse=True)
    if pattern == "all_negative":
        if lo > -1:
            raise ParamError("pattern all_negative needs lo <= -1")
        return [rng.randint(lo, min(hi, -1)) for _ in range(n)]
    if pattern == "alternating":
        return [hi if i % 2 == 0 else lo for i in range(n)]
    raise ParamError(f"unknown pattern {pattern!r}")


def int_spec(lo: int, hi: int, default: int, doc: str) -> dict:
    return {"type": "int", "min": lo, "max": hi, "default": default, "doc": doc}


def enum_spec(choices, default: str, doc: str) -> dict:
    return {"type": "enum", "choices": list(choices), "default": default, "doc": doc}


PATTERN_DOC = ("random: uniform in [lo, hi]; all_equal: one value repeated; zeros; sorted / reverse: random "
               "values sorted ascending / descending; all_negative: uniform in [lo, min(hi, -1)]; "
               "alternating: hi, lo, hi, lo, ...")
