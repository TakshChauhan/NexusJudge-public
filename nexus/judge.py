"""Compile, run and judge a submission. All execution goes through nj-run (via sudo).

The engine reports process facts; verdict policy lives here (docs/ARCHITECTURE.md, contract 2).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NJ_RUN = Path(os.environ.get("NJ_RUN", REPO / "build" / "nj-run"))

# Only PATH reaches sudo, so no secret from our env can leak even to the engine.
_SUDO_ENV = {"PATH": "/usr/bin:/bin"}


@dataclass(frozen=True)
class Limits:
    cpu_ms: int
    wall_ms: int
    mem_mb: int
    out_mb: int
    procs: int


DEFAULT_LIMITS = Limits(cpu_ms=1000, wall_ms=3000, mem_mb=256, out_mb=64, procs=1)

# Compile profile: looser limits, but still bounded (template blowups, #include "/dev/zero").
# procs covers g++ -> cc1plus, as (concurrent with -pipe), collect2 -> ld.
# -B/usr/bin/ lets collect2 find ld with an empty environment (no PATH).
GXX = "/usr/bin/g++"
COMPILE_FLAGS = ("-B/usr/bin/", "-std=c++20", "-O2", "-pipe")
COMPILE_LIMITS = Limits(cpu_ms=20_000, wall_ms=30_000, mem_mb=2048, out_mb=64, procs=16)
# C (Codeflaws, some CodeHacks): same limits. gnu99 as in Codeflaws' Makefiles; -fpermissive turns GCC 14+'s
# hard errors for implicit int / implicit function declarations (common in old Codeforces C) back into warnings.
GCC = "/usr/bin/gcc"
C_COMPILE_FLAGS = ("-B/usr/bin/", "-std=gnu99", "-O2", "-pipe", "-fpermissive")
# suffix -> (compiler, flags before the source, staged file name, flags after the source)
LANGUAGES = {
    ".cpp": (GXX, COMPILE_FLAGS, "sub.cpp", ()),
    ".c": (GCC, C_COMPILE_FLAGS, "sub.c", ("-lm",)),
}

# On a crash, rerun with this much more memory to tell MLE from RE.
MLE_RERUN_FACTOR = 4
# libstdc++'s terminate handler prints "...an instance of 'std::bad_alloc'" before abort().
BAD_ALLOC_MARKER = b"std::bad_alloc"

# nj-run's child sees an empty mode-000 tmpfs here (engine/src/sandbox.cpp, kMaskPath): the Mac share, which
# holds the repo. nj-run copies the executable and stdin into its own workdir, but paths passed as arguments
# (the compile profile's source and output) must lie outside it.
MASKED_ROOT = Path("/mnt/mac")

MAX_LOG_BYTES = 64 * 1024
# A Python-side timeout around nj-run means the host stalled (nj-run has its own wall limit): retry that call.
ENGINE_TIMEOUT_RETRIES = 2


class EngineError(RuntimeError):
    """nj-run itself failed to produce a result (not a submission failure)."""


def run_engine(exe: Path | str, args: list[str], stdin: Path | str, stdout: Path, stderr: Path,
               limits: Limits) -> dict:
    cmd = ["sudo", "-n", str(NJ_RUN), "--exe", str(exe)]
    for a in args:
        cmd += ["--arg", a]
    cmd += ["--stdin", str(stdin), "--stdout", str(stdout), "--stderr", str(stderr),
            "--cpu-ms", str(limits.cpu_ms), "--wall-ms", str(limits.wall_ms),
            "--mem-mb", str(limits.mem_mb), "--out-mb", str(limits.out_mb),
            "--procs", str(limits.procs)]
    for attempt in range(ENGINE_TIMEOUT_RETRIES + 1):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, env=_SUDO_ENV,
                               timeout=limits.wall_ms / 1000 + 30)
            break
        except subprocess.TimeoutExpired:
            # nj-run enforces wall time itself, so this only happens when the host stalls (the VM paused while
            # the call was in flight). The run is safe to repeat: nj-run cleans up and serializes on its lock.
            if attempt == ENGINE_TIMEOUT_RETRIES:
                raise EngineError(f"nj-run did not return within {limits.wall_ms / 1000 + 30:.0f} s "
                                  f"({ENGINE_TIMEOUT_RETRIES + 1} tries)") from None
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        raise EngineError(f"nj-run gave no JSON (rc={p.returncode}): {p.stderr.strip()}") from None


def tokens_equal(expected: bytes, got: bytes) -> bool:
    """Whitespace-insensitive, exact token equality."""
    return expected.split() == got.split()


def is_bad_alloc_abort(result: dict, stderr: bytes) -> bool:
    """Uncaught std::bad_alloc: SIGABRT plus libstdc++'s terminate message on stderr.

    stderr is submission-controlled, but forging this only turns RE into MLE, still a failure."""
    return (result["status"] == "SIGNALED" and result["signal"] == signal.SIGABRT
            and BAD_ALLOC_MARKER in stderr)


def map_verdict(result: dict, *, mem_mb: int, outputs_match: bool | None = None,
                rerun: dict | None = None, stderr: bytes = b"") -> str:
    """Engine result -> verdict. `rerun` is the same test run with MLE_RERUN_FACTOR x memory."""
    status = result["status"]
    if status in ("TLE_CPU", "TLE_WALL"):
        return "TLE"
    if status == "OUTPUT_LIMIT":
        return "OLE"
    if status in ("SIGNALED", "NONZERO_EXIT"):
        # RLIMIT_AS turns OOM into bad_alloc/segfault, which looks like RE. An uncaught bad_alloc
        # is MLE outright (this catches one huge allocation, which no rerun can). Otherwise it is MLE
        # only if the rerun actually used more memory than the limit. "The rerun succeeded" is not
        # evidence: undefined behaviour can succeed by chance under a different ASLR layout.
        if is_bad_alloc_abort(result, stderr):
            return "MLE"
        if rerun is not None and rerun["max_rss_kb"] > mem_mb * 1024:
            return "MLE"
        return "RE"
    if status == "OK":
        if outputs_match is None:
            raise ValueError("OK result needs outputs_match")
        return "AC" if outputs_match else "WA"
    return "IE"  # EXEC_FAILED, ENGINE_ERROR: our fault, not the submission's


@dataclass
class Compiled:
    ok: bool
    exe: Path | None
    log: str
    result: dict
    workdir: Path


def compile_cpp(src: Path | str, workdir: Path | None = None) -> Compiled:
    """Compile src as nj-runner: C++ (.cpp) or C (.c), chosen by suffix (LANGUAGES). The resulting binary is
    copied out so nj-runner can't modify it."""
    suffix = Path(src).suffix
    if suffix not in LANGUAGES:
        raise ValueError(f"{src}: unknown source language {suffix!r}; known: {sorted(LANGUAGES)}")
    compiler, flags, staged, post = LANGUAGES[suffix]
    workdir = Path(workdir or tempfile.mkdtemp(prefix="nj-judge-"))
    if workdir.resolve().is_relative_to(MASKED_ROOT):
        raise ValueError(f"{workdir}: compile workdir is under {MASKED_ROOT}, which nj-run hides from the compiler")
    # Private: holds the binary and every run's output. nj-run reads the binary and opens the stdio files with
    # our permissions or as root, so nj-runner (any later submission) never needs access here.
    workdir.chmod(0o700)
    # The compiler runs as nj-runner, so it gets its own world-writable stage, which exists only while it runs
    # (nj-run serializes runs and kills every nj-runner process after each, so no submission can see it).
    stage = Path(tempfile.mkdtemp(prefix="nj-stage-"))
    try:
        stage.chmod(0o777)
        shutil.copyfile(src, stage / staged)
        (stage / staged).chmod(0o644)
        out_bin = stage / "sub.out"
        err = workdir / "compile.err"
        result = run_engine(compiler, [*flags, "-o", str(out_bin), str(stage / staged), *post],
                            "/dev/null", workdir / "compile.out", err, COMPILE_LIMITS)
        ok = result["status"] == "OK" and out_bin.is_file()
        exe = None
        if ok:
            exe = workdir / "sub"
            shutil.copyfile(out_bin, exe)
            exe.chmod(0o700)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    log = err.read_bytes()[:MAX_LOG_BYTES].decode(errors="replace") if err.exists() else ""
    return Compiled(ok=ok, exe=exe, log=log, result=result, workdir=workdir)


def run(exe: Path, stdin: Path | str, limits: Limits, workdir: Path) -> tuple[dict, bytes, bytes]:
    """-> (engine result, stdout, stderr). Both files are bounded by limits.out_mb."""
    out, err = workdir / "run.out", workdir / "run.err"
    result = run_engine(exe, [], stdin, out, err, limits)
    read = lambda p: p.read_bytes() if p.exists() else b""
    return result, read(out), read(err)


@dataclass
class TestResult:
    name: str
    verdict: str
    result: dict
    rerun: dict | None = None
    stdout: bytes = b""  # from the first run, not the rerun


def judge_test(exe: Path, inp: Path, ans: Path, limits: Limits, workdir: Path) -> TestResult:
    result, got, err = run(exe, inp, limits, workdir)
    if result["status"] == "TLE_WALL" and result["cpu_ms"] < limits.cpu_ms:
        # Wall limit hit with CPU to spare: a blocked/sleeping program, or the host stalled mid-run (the VM
        # paused). A stall is transient, so run once more and judge that; a program that really blocks
        # hits the wall limit again.
        result, got, err = run(exe, inp, limits, workdir)
    rerun = None
    outputs_match = None
    if result["status"] in ("SIGNALED", "NONZERO_EXIT") and not is_bad_alloc_abort(result, err):
        rerun, _, _ = run(exe, inp, replace(limits, mem_mb=limits.mem_mb * MLE_RERUN_FACTOR), workdir)
    elif result["status"] == "OK":
        outputs_match = tokens_equal(ans.read_bytes(), got)
    verdict = map_verdict(result, mem_mb=limits.mem_mb, outputs_match=outputs_match, rerun=rerun,
                          stderr=err)
    return TestResult(name=inp.stem, verdict=verdict, result=result, rerun=rerun, stdout=got)


def tests_in(directory: Path | str) -> list[tuple[Path, Path]]:
    """(x.in, x.ans) pairs, sorted by name."""
    d = Path(directory)
    return [(i, i.with_suffix(".ans")) for i in sorted(d.glob("*.in"))]


@dataclass
class Report:
    verdict: str  # CE, or the first non-AC test verdict, or AC
    compile: Compiled
    tests: list[TestResult] = field(default_factory=list)


def judge(src: Path | str, tests: list[tuple[Path, Path]], limits: Limits = DEFAULT_LIMITS) -> Report:
    compiled = compile_cpp(src)
    try:
        if not compiled.ok:
            return Report(verdict="IE" if compiled.result["status"] in ("EXEC_FAILED", "ENGINE_ERROR")
                          else "CE", compile=compiled)
        results = [judge_test(compiled.exe, i, a, limits, compiled.workdir) for i, a in tests]
        verdict = next((t.verdict for t in results if t.verdict != "AC"), "AC")
        return Report(verdict=verdict, compile=compiled, tests=results)
    finally:
        shutil.rmtree(compiled.workdir, ignore_errors=True)
