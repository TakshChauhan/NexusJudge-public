"""The LLM agent with scripted FakeProviders: what it sees, what it never sees, and what it never runs."""

import json
import re
from pathlib import Path

import pytest

from nexus import agent, verify
from nexus.agent import (MAX_CANDIDATES, ReplyError, initial_messages, parse_reply, run_agent, strip_comments,
                         sub_id)
from nexus.llm.fake import FakeProvider
from tests.problem_set import suite_problems

BUGS = [(root.name, b) for root in suite_problems()
        for b in sorted(str(x.relative_to(root / "bugs").with_suffix("")) for x in (root / "bugs").rglob("*.c*"))]


def reply(**obj) -> str:
    return json.dumps(obj)


# --- what the model sees ---------------------------------------------------------------------------------

def test_strip_comments_keeps_literals():
    src = ('#include <x>\n// top comment\nint a = 1; // trailing\n/* block\n spans */ int b;\n'
           'const char* s = "not // a comment /* either */";\nchar c = \'/\'; char d = \'"\';\n'
           'const char* e = "esc \\" // still string";\n')
    out = strip_comments(src)
    assert "comment" not in out.replace("not // a comment /* either */", "")
    assert "trailing" not in out and "block" not in out and "spans" not in out
    for keep in ('"not // a comment /* either */"', "'/'", "'\"'", '"esc \\" // still string"', "int b;"):
        assert keep in out, keep


def test_sub_id_is_neutral_and_stable():
    assert sub_id("int main(){}\n") == sub_id("int main(){}\n") != sub_id("int main(){ }\n")
    assert re.fullmatch(r"sub_[0-9a-f]{10}", sub_id("x"))


def _without_submission(text: str, source: str) -> str:
    stripped = strip_comments(source)
    block = f"## Submission {sub_id(stripped)}\n\n```cpp\n{stripped}```"
    assert text.count(block) == 1
    return text.replace(block, "<SUBMISSION>")


@pytest.mark.parametrize("slug,name", BUGS, ids=[f"{s}/{n}" for s, n in BUGS])
def test_prompt_leaks_nothing(problems, slug, name, monkeypatch):
    """Everything except the comment-stripped source is the same for every submission to the problem, so the
    only per-bug channel is the code itself, which carries no file name, label, notes or comments."""
    p = problems[slug]
    bug = p.bugs[name]
    source = bug.path.read_text()
    stripped = strip_comments(source)
    reads = []
    real_read = Path.read_text
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *a, **k: (reads.append(self.resolve()), real_read(self, *a, **k))[1])
    for mode in agent.MODES:
        reads.clear()
        msgs = initial_messages(p, source, mode)
        assert set(reads) == {p.root / "statement.md"}, reads  # no ref, brute, tests or bugs.yaml
        blank = initial_messages(p, "int main() {}\n", mode)
        assert msgs[0] == blank[0]
        assert _without_submission(msgs[1]["content"], source) == \
            _without_submission(blank[1]["content"], "int main() {}\n")
    for comment in re.findall(r"//(.*)|/\*(.*?)\*/", source, re.S):
        c = "".join(comment).strip()
        if c:
            assert c not in stripped, c  # the bug's comments describe the bug
    short = name.removeprefix("human/")
    assert ("_" not in short or short not in stripped) and "bugs/" not in stripped
    assert sub_id(stripped).startswith("sub_")


# --- parsing ---------------------------------------------------------------------------------------------

def test_parse_reply():
    assert parse_reply('```json\n{"inputs": ["1\\n5\\n"], "hypothesis": "h"}\n```', "direct") == (["1\n5\n"], [], "h")
    assert parse_reply('{"params": [{"n": 1}]}', "params") == ([], [{"n": 1}], "")
    bad = ["not json", "[1, 2]", '{"inputs": "1 2"}', '{"inputs": [1]}', '{"params": [{"n": 1}]}',
           '{"inputs": [], "code": "print(1)"}', json.dumps({"inputs": ["1\n1\n"] * (MAX_CANDIDATES + 1)})]
    for text in bad:
        with pytest.raises(ReplyError):
            parse_reply(text, "direct")
    with pytest.raises(ReplyError, match="at most"):
        parse_reply(json.dumps({"inputs": ["x"] * 5, "params": [{}] * 4}), "params")


# Usable answers the pilot's parser rejected (shapes from runs/m3b-pilot, shortened).
USABLE_IN_TEXT = [
    ('For large $n$ the code only checks parts up to 500.\n\n{"hypothesis": "h", "params": [{"lo": 1, "hi": 2}]}',
     "params", ([], [{"lo": 1, "hi": 2}], "h")),                                  # prose, then a bare object
    ('```json\n{"hypothesis": "h", "inputs": ["7\\n"], "params": [{"t": 1}]}\n}\n```',
     "params", (["7\n"], [{"t": 1}], "h")),                                       # a stray } inside the fence
    ('{\n  "hypothesis": "h",\n  "inputs": ["2 1\\n1 1\\n"]\n}\n```',
     "direct", (["2 1\n1 1\n"], [], "h")),                                       # a lone closing fence
    ('$$\\{\n  "hypothesis": "h", "inputs": [], "params": [{"n": 5}]\n}$$',
     "params", ([], [{"n": 5}], "h")),                                             # LaTeX $$ wrapper
    ('First try {"inputs": ["1\\n"]}, then the better one: {"inputs": ["2\\n"]}',
     "direct", (["2\n"], [], "")),                                                # the last answer object wins
]


@pytest.mark.parametrize("text, mode, want", USABLE_IN_TEXT)
def test_parse_reply_finds_a_complete_answer_object_around_extra_text(text, mode, want):
    assert parse_reply(text, mode) == want


def test_parse_reply_still_rejects_invalid_json_with_the_same_message():
    # The pilot's genuine model errors: LaTeX escapes, code in a string slot, prose only, Python quotes.
    still_bad = ['```json\n{"hypothesis": "for $k \\le 500$", "inputs": ["1"]}\n```',
                 '```json\n{"inputs": ["200000\\n" + "1 ".repeat(200000)]}\n```',
                 "Let's test with a large even number.",
                 "{'hypothesis': 'h', 'inputs': ['1']}",
                 '```json\n{"hypothesis": "for $x \\ge 1$", "params": [{"t": 1}]}\n```']   # only an inner object decodes
    for text in still_bad:
        with pytest.raises(ReplyError, match="reply is not valid JSON"):
            parse_reply(text, "params")
    # The rejection text is fed back to the model, so it must not change: cached conversations depend on it.
    with pytest.raises(ReplyError) as e:
        parse_reply("not json", "direct")
    assert str(e.value) == "reply is not valid JSON (Expecting value at char 0)"


def test_parse_reply_fallback_never_bypasses_the_schema():
    with pytest.raises(ReplyError, match="unexpected keys"):   # valid JSON: no fallback, schema applies
        parse_reply('```json\n{"hypothesis": "h", "issues": [], "inputs": ["1"]}\n```', "direct")
    with pytest.raises(ReplyError, match="unexpected keys"):   # found by the fallback: schema still applies
        parse_reply('Here: {"inputs": ["1"], "code": "x"} done', "direct")
    with pytest.raises(ReplyError, match="at most"):
        parse_reply("Here: " + json.dumps({"inputs": ["1"] * (MAX_CANDIDATES + 1)}) + " done", "direct")


# --- the loop --------------------------------------------------------------------------------------------

def test_errors_fed_back_and_invalid_never_runs(problems, monkeypatch):
    p = problems["maxsub"]
    runs = []
    real_check = verify.check
    monkeypatch.setattr(agent.verify, "check", lambda pr, sub, text: (runs.append(text), real_check(pr, sub, text))[1])
    script = ["I think it overflows.",                                           # not JSON
              reply(inputs=["2\n1\n", "1\n99999999999\n", "0\n"], params=[{"n": 0}, {"zz": 1}]),  # all invalid
              reply(inputs=["3\n900000000 900000000 900000000\n"], hypothesis="int overflow")]
    fake = FakeProvider(script)
    seen = []
    orig = fake.complete
    fake.complete = lambda m, mt, seed=0: (seen.append([dict(x) for x in m]), orig(m, mt, seed=seed))[1]
    o = run_agent(p, p.bugs["overflow"].path, fake, mode="params")
    assert o.finding is not None and o.finding.verdict == "WA" and o.finding.finder == "llm"
    assert o.bad_replies == 1 and o.invalid == 5 and o.calls == 3 and o.explain_calls == 1
    # Only the valid candidate ran (shrinking runs come after it, on subsets of the same input).
    assert runs[0] == "3\n900000000 900000000 900000000\n"
    assert all(len(t.split()) <= 4 for t in runs)
    # Errors were fed back: the 2nd call sees the JSON error, the 3rd sees every validation reason.
    assert "not valid JSON" in seen[1][-1]["content"]
    feedback = seen[2][-1]["content"]
    for reason in ("expected 2 values after n", "out of range", "n=0", "n=0 not in", "unknown params"):
        assert reason in feedback, (reason, feedback)
    # The finding passes the gate; minimized keeps the verdict; explanation is grounded in it.
    for text in (o.finding.input, o.finding.minimized_input):
        assert verify.check(p, p.compiled(p.bugs["overflow"].path), text).verdict == "WA"
    # The explanation call is grounded: it carries the minimized input, expected, got and verdict.
    explain = seen[-1]
    assert explain[0]["content"] == agent.EXPLAIN_SYSTEM and len(seen) == 4
    for part in (o.finding.minimized_input, o.finding.expected, o.finding.got, "Verdict: WA"):
        assert part in explain[1]["content"]
    assert o.explanation


def test_budgets(problems):
    p = problems["maxsub"]
    passing = [f"1\n{i}\n" for i in range(1, 9)]  # skip_last handles n=1 badly, so use a correct-on-these bug
    o = run_agent(p, p.bugs["tle_quadratic"].path, FakeProvider([reply(inputs=passing)]), mode="direct",
                  max_executions=3, max_calls=15)
    assert o.finding is None and o.executions == 3 and o.calls == 1
    o = run_agent(p, p.bugs["tle_quadratic"].path, FakeProvider([reply(inputs=["1\n5\n"])]), mode="direct",
                  max_calls=4)
    # The same input again is reported as already tried, not re-run.
    assert o.finding is None and o.calls == 4 and o.executions == 1
    assert "already tried" in o.transcript[-1]["content"]


def test_params_mode_reaches_big_inputs(problems):
    p = problems["maxsub"]
    script = [reply(params=[{"n": 200000, "lo": -1000, "hi": -1, "pattern": "all_negative"}])]
    o = run_agent(p, p.bugs["hybrid_all_negative"].path, FakeProvider(script), mode="params", explain=False)
    assert o.finding is not None and o.executions == 1 and o.finding.verdict == "WA"
    assert len(o.finding.minimized_input) < len(o.finding.input)


def test_direct_mode_rejects_params(problems):
    p = problems["maxsub"]
    o = run_agent(p, p.bugs["overflow"].path, FakeProvider([reply(params=[{"n": 3}])]), mode="direct",
                  max_calls=2)
    assert o.bad_replies == 2 and o.executions == 0


def test_dataset_style_run_sends_no_labels(problems):
    """Everything the provider receives during a whole run on a (synthetic) subset bug: no hack input, no origin, subset,
    category, notes, source id or file name."""
    from nexus.llm.fake import heuristic_responder
    p = problems["synth_boxes"]
    bug = p.bugs["limit_as_eof"]
    sent = []
    fake = FakeProvider(lambda m, seed: (sent.append("\n".join(x["content"] for x in m)), heuristic_responder(m, seed))[1])
    run_agent(p, bug.path, fake, mode="params", max_calls=3)
    text = "\n".join(sent)
    hack = bug.hack_input.read_text().strip()
    for leak in (hack, "codehacks", "CodeHacks", "stress_resistant", "subset", bug.name, bug.notes,
                 bug.source, "hack_input", "synthetic"):
        assert leak not in text, leak
