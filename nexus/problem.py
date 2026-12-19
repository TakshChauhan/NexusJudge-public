"""Load a problem folder (docs/ARCHITECTURE.md, contract 3).

gen.py, validator.py and model.py are trusted and run in-process. ref.cpp, brute.cpp and bugs/*.cpp
run only through nj-run, like any submission.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType

import yaml

from nexus import judge, params

SIZES = ("tiny", "small", "max")
STRESS_LABELS = ("small", "max", "missed")
# human bugs live in bugs/human/ and are named "human/<name>"; codeflaws/codehacks bugs come from research
# datasets (docs/ARCHITECTURE.md, Data sources) and carry the dataset's id in `source`.
ORIGINS = ("claude", "human", "codeflaws", "codehacks")
DATASET_ORIGINS = ("codeflaws", "codehacks")
SUBSETS = ("", "stress_resistant")
SOURCE_SUFFIXES = (".cpp", ".c")
REF_CACHE_MAX_INPUT = 100_000  # bytes; max-size inputs aren't worth caching
WITNESS_DIR = judge.REPO / "build" / "witnesses"
BRUTE_OUT_OF_RANGE = 99  # brute's exit code for "can't check this input" (write_answers skips the cross-check)


class ProblemError(RuntimeError):
    """The problem folder itself is broken (bad gen, ref not OK on a valid input, ...)."""


@dataclass(frozen=True)
class Bug:
    name: str
    path: Path
    category: str
    stress: str  # smallest random-stress size that finds it: small | max | missed
    notes: str
    origin: str = "claude"
    witness: tuple[str, ...] = ()  # fixed-test stems that must fail it (required when stress == missed)
    source: str = ""               # dataset id for codeflaws/codehacks bugs
    subset: str = ""               # "stress_resistant": a CodeHacks bug every stress arm misses (M2c)

    @property
    def hack_input(self) -> Path | None:
        """CodeHacks: the human hack that broke this submission on Codeforces, stored next to the bug."""
        p = self.path.with_name(self.path.stem + ".hack_input.txt")
        return p if p.is_file() else None


def _source(stem: Path) -> Path:
    """stem.cpp or stem.c (Codeflaws code is C); .cpp when neither exists, so errors name the usual file."""
    for suffix in SOURCE_SUFFIXES:
        if stem.with_name(stem.name + suffix).is_file():
            return stem.with_name(stem.name + suffix)
    return stem.with_name(stem.name + ".cpp")


def _load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Problem:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.slug = self.root.name
        self.meta = yaml.safe_load((self.root / "problem.yaml").read_text())
        t = int(self.meta["time_ms"])
        self.limits = judge.Limits(cpu_ms=t, wall_ms=3 * t, mem_mb=int(self.meta["mem_mb"]),
                                   out_mb=int(self.meta.get("out_mb", 64)), procs=1)
        mods = {m: _load_module(self.root / f"{m}.py", f"nj_problem_{self.slug}_{m}")
                for m in ("gen", "validator", "model")}
        self._gen, self._validator, self._model = mods["gen"], mods["validator"], mods["model"]
        self.param_schema: dict = self._gen.PARAMS
        params.check_schema(self.param_schema)
        raw = yaml.safe_load((self.root / "bugs.yaml").read_text()) or {}
        self.bugs = {name: Bug(name=name, path=_source(self.root / "bugs" / name),
                               category=f["category"], stress=f["stress"], notes=f.get("notes", ""),
                               origin=f["origin"], witness=tuple(f.get("witness", ())),
                               source=str(f.get("source", "")), subset=str(f.get("subset", "")))
                     for name, f in raw.items()}
        self._compiled: dict[Path, judge.Compiled] = {}
        self._ref_cache: dict[str, tuple[str, bytes]] = {}
        self._witness_tests: list[tuple[Path, Path]] | None = None
        # 0700 (mkdtemp's default): holds inputs and check.ans, the expected answer, while the submission runs.
        # nj-run opens stdin as root, so nj-runner never needs access here.
        self.scratch = Path(tempfile.mkdtemp(prefix=f"nj-problem-{self.slug}-"))

    # --- trusted Python, in-process --------------------------------------------------------
    def gen(self, seed: int, size: str) -> str:
        return self._gen.gen(seed, size)

    def gen_params(self, seed: int, p: object) -> str:
        """Input from the parametric generator. Raises params.ParamError (a reason for the LLM) on bad params."""
        return self._gen.gen_params(seed, **params.validate_params(self.param_schema, p))

    def validate(self, text: str) -> None:
        """Raises (any exception) with the reason if text is not a valid input."""
        self._validator.validate(text)

    def parse(self, text: str) -> list:
        return self._model.parse(text)

    def render(self, items: list) -> str:
        return self._model.render(items)

    # --- C++ through nj-run ----------------------------------------------------------------
    @property
    def ref_src(self) -> Path:
        return _source(self.root / "ref")

    @property
    def brute_src(self) -> Path:
        return _source(self.root / "brute")

    def compiled(self, src: Path | str) -> judge.Compiled:
        src = Path(src).resolve()
        if src not in self._compiled:
            c = judge.compile_cpp(src)
            if not c.ok:
                shutil.rmtree(c.workdir, ignore_errors=True)  # nothing else will clean it up
                raise ProblemError(f"{src} does not compile: {c.result['status']}\n{c.log[:2000]}")
            self._compiled[src] = c
        return self._compiled[src]

    def write_input(self, text: str, name: str = "in.txt") -> Path:
        p = self.scratch / name
        p.write_text(text)
        return p

    def run_trusted(self, src: Path | str, text: str, limits: judge.Limits | None = None) -> tuple[dict, bytes]:
        c = self.compiled(src)
        result, out, _ = judge.run(c.exe, self.write_input(text), limits or self.limits, c.workdir)
        return result, out

    def ref_output(self, text: str) -> tuple[str, bytes]:
        """(engine status, stdout) of ref on text. Cached for small inputs."""
        if text in self._ref_cache:
            return self._ref_cache[text]
        result, out = self.run_trusted(self.ref_src, text)
        if len(text) <= REF_CACHE_MAX_INPUT:
            self._ref_cache[text] = (result["status"], out)
        return result["status"], out

    def brute_output(self, text: str) -> tuple[str, bytes]:
        """(status, stdout). status is "SKIP" when brute exits with BRUTE_OUT_OF_RANGE: the input is small in
        bytes but outside what brute can enumerate (e.g. n = 2e9 in a one-number problem)."""
        # brute is slow by design; give it 10x the time limit on the small inputs it's used for.
        limits = replace(self.limits, cpu_ms=10 * self.limits.cpu_ms, wall_ms=30 * self.limits.cpu_ms)
        result, out = self.run_trusted(self.brute_src, text, limits)
        if result["status"] == "NONZERO_EXIT" and result["exit_code"] == BRUTE_OUT_OF_RANGE:
            return "SKIP", out
        return result["status"], out

    def fixed_tests(self) -> list[tuple[Path, Path]]:
        """Committed tests/*.in + .ans, plus big witnesses built by tests/witnesses.py, sorted by name."""
        return sorted(judge.tests_in(self.root / "tests") + self._generated_tests(), key=lambda t: t[0].name)

    def test_input(self, stem: str) -> str:
        for inp, _ in self.fixed_tests():
            if inp.stem == stem:
                return inp.read_text()
        raise KeyError(f"{self.slug}: no fixed test {stem!r}")

    def _generated_tests(self) -> list[tuple[Path, Path]]:
        """Big witnesses aren't committed: tests/witnesses.py (trusted) declares WITNESSES = {stem: fn() -> text}.
        Inputs are written to build/witnesses/<slug>/; answers come from ref through nj-run, recomputed only
        when the generated input changes."""
        if self._witness_tests is not None:
            return self._witness_tests
        path = self.root / "tests" / "witnesses.py"
        self._witness_tests = []
        if not path.is_file():
            return self._witness_tests
        out = WITNESS_DIR / self.slug
        out.mkdir(parents=True, exist_ok=True)
        for stem, fn in _load_module(path, f"nj_problem_{self.slug}_witnesses").WITNESSES.items():
            text = fn()
            inp, ans = out / f"{stem}.in", out / f"{stem}.ans"
            if not inp.is_file() or inp.read_text() != text:
                inp.write_text(text)
                ans.unlink(missing_ok=True)
            if not ans.is_file():
                status, expected = self.ref_output(text)
                if status != "OK":
                    raise ProblemError(f"{self.slug}: ref {status} on generated witness {stem}")
                ans.write_bytes(expected)
            self._witness_tests.append((inp, ans))
        return self._witness_tests

    def close(self) -> None:
        for c in self._compiled.values():
            shutil.rmtree(c.workdir, ignore_errors=True)
        self._compiled.clear()
        shutil.rmtree(self.scratch, ignore_errors=True)

    def __enter__(self) -> Problem:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def all_problems(root: Path | str = judge.REPO / "problems") -> list[Path]:
    return sorted(p for p in Path(root).iterdir() if (p / "problem.yaml").is_file())


def write_answers(problem: Problem) -> None:
    """Write tests/*.ans from ref (via nj-run). Cross-checks brute on inputs small enough for it."""
    for inp, ans in judge.tests_in(problem.root / "tests"):
        text = inp.read_text()
        problem.validate(text)
        status, out = problem.ref_output(text)
        if status != "OK":
            raise ProblemError(f"ref {status} on {inp.name}")
        if len(text) <= 10_000:
            bstatus, bout = problem.brute_output(text)
            if bstatus == "SKIP":
                print(f"{problem.slug}/{inp.name}: outside brute's range, not cross-checked")
            elif bstatus != "OK" or not judge.tokens_equal(out, bout):
                raise ProblemError(f"ref and brute disagree on {inp.name}")
        ans.write_bytes(out)
        print(f"{problem.slug}/{ans.name}: {len(out)} bytes")


if __name__ == "__main__":
    # python -m nexus.problem answers problems/<slug> [...]
    if len(sys.argv) < 3 or sys.argv[1] != "answers":
        sys.exit("usage: python -m nexus.problem answers problems/<slug> [...]")
    for path in sys.argv[2:]:
        with Problem(path) as p:
            write_answers(p)
