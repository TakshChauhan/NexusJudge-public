"""Parametric generators: schema checks, validation errors, and every pattern yields a valid input."""

import pytest

from nexus.params import ParamError, check_schema, validate_params
from tests.problem_set import suite_problems

SLUGS = [p.name for p in suite_problems()]


def test_malformed_schemas_rejected():
    for bad in ({}, {"n": {"type": "int", "min": 5, "max": 1, "default": 3}},
                {"n": {"type": "float", "default": 1}}, {"p": {"type": "enum", "choices": ["a"], "default": "b"}},
                {"n": {"type": "int", "min": 1, "max": 9}}):
        with pytest.raises(ValueError):
            check_schema(bad)


def test_validate_params_errors_and_defaults():
    schema = {"n": {"type": "int", "min": 1, "max": 10, "default": 3},
              "pattern": {"type": "enum", "choices": ["random", "zeros"], "default": "random"}}
    assert validate_params(schema, {}) == {"n": 3, "pattern": "random"}
    for bad in ([1], {"n": 0}, {"n": 11}, {"n": True}, {"n": "5"}, {"n": 2.0}, {"pattern": "sorted"}, {"m": 1}):
        with pytest.raises(ParamError):
            validate_params(schema, bad)


def _sample_params(schema: dict, count: int, seed: int = 0) -> list[dict]:
    """Every enum choice and the int extremes/default appear; the rest is a deterministic random mix."""
    import random
    rng = random.Random(seed)
    values = {k: (v["choices"] if v["type"] == "enum" else sorted({v["min"], v["max"], v["default"]}))
              for k, v in schema.items()}
    out = []
    for i in range(count):
        out.append({k: (vs[i % len(vs)] if i < max(map(len, values.values())) else rng.choice(vs))
                    for k, vs in values.items()})
    return out


@pytest.mark.parametrize("slug", SLUGS)
def test_every_param_combo_valid_or_param_error(problems, slug):
    """Extremes x choices: the output passes the validator, or gen raises ParamError (never anything else, so
    the reason can go back to the LLM). Inputs at the size limits are generated too."""
    p = problems[slug]
    valid = 0
    for params in _sample_params(p.param_schema, 40):
        try:
            text = p.gen_params(3, params)
        except ParamError:
            continue
        p.validate(text)
        assert p.gen_params(3, params) == text  # deterministic
        valid += 1
    assert valid >= 5, valid  # some schemas reject most random mixes (e.g. 496-A needs hi - lo + 1 >= n)


def test_problem_specific_params(problems):
    lb = problems["lower_bound"]
    text = lb.gen_params(0, {"n": 3, "q": 2, "query": "all_qlo", "qlo": -10**9, "qhi": 0})
    lb.validate(text)
    assert text.split()[-2:] == ["-1000000000", "-1000000000"]
    pk = problems["pairs_sum_k"]
    text = pk.gen_params(0, {"n": 4, "lo": 7, "hi": 7, "k_mode": "double_first"})
    assert text.split()[:2] == ["4", "14"]
    with pytest.raises(ParamError):
        pk.gen_params(0, {"n": 1, "k_mode": "pair_sum"})
    mi = problems["merge_intervals"]
    with pytest.raises(ParamError):
        mi.gen_params(0, {"n": 100, "lo": 0, "hi": 10, "pattern": "disjoint"})
