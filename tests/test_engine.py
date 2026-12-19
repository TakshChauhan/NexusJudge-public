"""Engine statuses for every fixture. Runs nj-run through sudo."""

import glob
import shutil
import signal
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from nexus import judge
from tests.conftest import FIXTURES

BASE = judge.Limits(cpu_ms=1000, wall_ms=2000, mem_mb=256, out_mb=1, procs=1)
AB_IN = FIXTURES / "ab" / "01.in"
DEEP_IN = FIXTURES / "deep_recursion" / "01.in"


def run(compiled, name, limits=BASE, stdin=AB_IN):
    c = compiled(name)
    assert c.ok, c.log
    result, out, _ = judge.run(c.exe, stdin, limits, c.workdir)
    return result, out


def nj_runner_procs() -> list[str]:
    p = subprocess.run(["pgrep", "-U", "nj-runner", "-a"], capture_output=True, text=True)
    return p.stdout.splitlines()


@pytest.mark.parametrize("name,limits,status,check,stdin", [
    ("ab", BASE, "OK", lambda r, out: r["exit_code"] == 0 and out.split() == [b"3"], AB_IN),
    ("infinite_loop", replace(BASE, wall_ms=5000), "TLE_CPU",
     lambda r, out: r["cpu_ms"] >= 900, AB_IN),  # rusage vs rlimit tick skew
    ("sleep_loop", replace(BASE, wall_ms=1500), "TLE_WALL",
     lambda r, out: r["wall_ms"] >= 1500 and r["cpu_ms"] < 100 and r["signal"] == signal.SIGKILL, AB_IN),
    ("memory_hog", BASE, "SIGNALED", lambda r, out: r["max_rss_kb"] > 128 * 1024, AB_IN),
    ("malloc_hog", BASE, "SIGNALED", lambda r, out: r["signal"] == signal.SIGSEGV, AB_IN),
    ("huge_alloc", BASE, "SIGNALED",
     lambda r, out: r["signal"] == signal.SIGABRT and r["max_rss_kb"] < 64 * 1024, AB_IN),
    ("output_flood", BASE, "OUTPUT_LIMIT", lambda r, out: len(out) <= 1 << 20, AB_IN),
    ("segfault", BASE, "SIGNALED", lambda r, out: r["signal"] == signal.SIGSEGV, AB_IN),
    ("exit3", BASE, "NONZERO_EXIT", lambda r, out: r["exit_code"] == 3 and r["signal"] is None, AB_IN),
    ("deep_recursion", BASE, "OK", lambda r, out: out.strip() == b"500000", DEEP_IN),  # RLIMIT_STACK
])
def test_status(compiled, name, limits, status, check, stdin):
    r, out = run(compiled, name, limits, stdin)
    assert r["status"] == status, r
    assert check(r, out), r


def test_env_is_empty(compiled):
    r, out = run(compiled, "env_dump")
    assert r["status"] == "OK", r
    assert out == b""


def test_fork_bomb_contained_and_cleaned_up(compiled):
    # procs=16 lets it actually fork, so there are grandchildren to clean up.
    r, _ = run(compiled, "fork_bomb", replace(BASE, procs=16, wall_ms=2000))
    assert r["status"] in ("TLE_CPU", "TLE_WALL"), r
    assert nj_runner_procs() == []


def test_setsid_escape_is_cleaned_up(compiled):
    r, out = run(compiled, "setsid_escape", replace(BASE, procs=4))
    assert r["status"] == "OK", r
    # Prove the grandchild really left the process group before checking it is gone.
    text = out.decode()
    parent_pgid = int(text.split("parent pgid ")[1].split()[0])
    gc_pid, gc_sid = (int(x) for x in text.split("grandchild pid ")[1].split(" sid "))
    assert gc_sid == gc_pid != parent_pgid, out
    assert nj_runner_procs() == []


def test_fork_bomb_cannot_fork_with_procs_1(compiled):
    r, _ = run(compiled, "fork_bomb", replace(BASE, wall_ms=3000))
    assert r["status"] == "TLE_CPU", r
    assert nj_runner_procs() == []


@pytest.fixture
def public_dir():
    """A dir nj-runner can traverse (pytest's tmp_path lives under a 0700 parent)."""
    d = Path(tempfile.mkdtemp(prefix="nj-test-"))
    d.chmod(0o755)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_exec_failed_missing(public_dir):
    r = judge.run_engine(public_dir / "nope", [], "/dev/null", public_dir / "o", public_dir / "e", BASE)
    assert r["status"] == "EXEC_FAILED" and "No such file" in r["error"], r


def test_exec_failed_not_executable(public_dir):
    f = public_dir / "data.txt"
    f.write_text("hello")
    f.chmod(0o644)
    r = judge.run_engine(f, [], "/dev/null", public_dir / "o", public_dir / "e", BASE)
    assert r["status"] == "EXEC_FAILED" and "Permission denied" in r["error"], r


def test_exec_permission_is_the_callers(public_dir):
    """nj-run reads the executable with the sudo caller's permissions and runs an nj-runner-owned copy, which is
    executable only if the caller could exec the original: here others (and so nj-runner) may, the owner
    (the caller) may not."""
    f = public_dir / "others_only"
    shutil.copyfile("/usr/bin/true", f)
    f.chmod(0o645)
    r = judge.run_engine(f, [], "/dev/null", public_dir / "o", public_dir / "e", BASE)
    assert r["status"] == "EXEC_FAILED" and "Permission denied" in r["error"], r
    f.chmod(0o745)
    r = judge.run_engine(f, [], "/dev/null", public_dir / "o", public_dir / "e", BASE)
    assert r["status"] == "OK", r
    # Executable by its owner only, and the owner isn't the caller (root, 0744): the caller and nj-runner
    # both see r--. The copy is owned by nj-runner, so copying the mode bits would make it executable.
    g = public_dir / "root_owner_only"
    subprocess.run(["sudo", "-n", "install", "-o", "root", "-g", "root", "-m", "0744", "/usr/bin/true", str(g)],
                   check=True)
    r = judge.run_engine(g, [], "/dev/null", public_dir / "o", public_dir / "e", BASE)
    assert r["status"] == "EXEC_FAILED" and "Permission denied" in r["error"], r


def test_exe_the_caller_cannot_read_is_not_copied(public_dir):
    """nj-run runs as root, but never reads a file for the child that the caller couldn't read."""
    assert subprocess.run(["test", "-r", "/etc/shadow"]).returncode != 0  # precondition
    r = judge.run_engine("/etc/shadow", [], "/dev/null", public_dir / "o", public_dir / "e", BASE)
    assert r["status"] == "EXEC_FAILED" and "read exe: Permission denied" in r["error"], r


def test_runs_as_nj_runner_in_fresh_dir(public_dir):
    out, err = public_dir / "o", public_dir / "e"
    r = judge.run_engine("/usr/bin/id", ["-un"], "/dev/null", out, err, BASE)
    assert r["status"] == "OK", r
    assert out.read_text().strip() == "nj-runner"
    r = judge.run_engine("/bin/pwd", [], "/dev/null", out, err, BASE)
    assert out.read_text().startswith("/tmp/nj-run.")


def test_no_leftover_workdirs():
    assert glob.glob("/tmp/nj-run.*") == []
