"""What a submission can reach through nj-run.

nj-run's child always sees an empty mode-000 tmpfs over /mnt/mac (the Mac share) in its own mount namespace.
The repo is kept from submissions by one of two mechanisms, depending on where it lives (README, "Setup"):
- Mac-share layout (repo under /mnt/mac): the mount mask. Without nj-run, nj-runner can reach the repo.
- Linux-native layout (a clone elsewhere in the VM): the repo root is 0700, so nj-runner can't even traverse it.

General tests hold in both layouts (by the mask, or by 0700 for the repo-read/write ones). Exactly one test is
layout-specific per layout and says so in its name and skip reason: `test_mac_share_*` and `test_native_layout_*`.
"""

import errno
import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from nexus import judge

REF = judge.REPO / "problems" / "maxsub" / "ref.cpp"  # absolute, inside the repo (either layout)
ON_MAC_SHARE = judge.REPO.resolve().is_relative_to(judge.MASKED_ROOT)
AS_RUNNER = ["sudo", "-n", "-u", "nj-runner"]  # plain nj-runner: no nj-run, so no mask and no limits
LIMITS = judge.Limits(cpu_ms=1000, wall_ms=3000, mem_mb=256, out_mb=1, procs=1)
BLOCKED = f"blocked errno={errno.EACCES} ".encode()
BADMASK = judge.NJ_RUN.parent / "nj-run-badmask"  # built with a mask target that doesn't exist


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture
def scratch():
    """A /tmp dir everyone may write (outside the mask)."""
    d = Path(tempfile.mkdtemp(prefix="nj-iso-"))
    d.chmod(0o777)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def repo_probe():
    """A throwaway file inside the repo mount (build/ is gitignored), for the checks that must try a write."""
    p = judge.REPO / "build" / f"iso-probe-{os.getpid()}.txt"
    p.write_text("original\n")
    p.chmod(0o644)
    yield p
    p.unlink(missing_ok=True)


def engine(exe, args, scratch: Path, stdin="/dev/null", limits=LIMITS, nj_run=None):
    out, err = scratch / "out", scratch / "err"
    old = judge.NJ_RUN
    try:
        if nj_run:
            judge.NJ_RUN = nj_run
        r = judge.run_engine(exe, args, stdin, out, err, limits)
    finally:
        judge.NJ_RUN = old
    return r, out.read_bytes() if out.exists() else b"", err.read_bytes() if err.exists() else b""


@pytest.mark.parametrize("fixture", ["iso_read", "iso_write"])
def test_submission_cannot_read_or_write_the_repo(compiled, scratch, fixture):
    c = compiled(fixture)
    assert c.ok, c.log
    before, digest = REF.read_bytes(), sha(REF)
    try:
        r, out, _ = engine(c.exe, [str(REF)], scratch)
    finally:
        if REF.read_bytes() != before:  # never leave the repo damaged, but still fail below
            changed = sha(REF)
            REF.write_bytes(before)
            pytest.fail(f"{fixture} changed {REF} (sha256 {digest} -> {changed}); restored")
    assert sha(REF) == digest
    assert r["status"] == "OK", r
    assert out.startswith(BLOCKED), out


def test_probe_fixtures_work_outside_the_mask(compiled, scratch):
    """Positive control, through nj-run: the probes do read and write when the target isn't masked, so
    'blocked' above comes from the mask, not from a broken probe."""
    target = scratch / "target.txt"
    target.write_text("hello\n")
    target.chmod(0o666)
    r, out, _ = engine(compiled("iso_read").exe, [str(target)], scratch)
    assert r["status"] == "OK" and out == b"OPENED read=6\n", (r, out)
    r, out, _ = engine(compiled("iso_write").exe, [str(target)], scratch)
    assert r["status"] == "OK" and out.startswith(b"OPENED wrote="), (r, out)
    assert target.read_text() != "hello\n"
    r, out, _ = engine(compiled("iso_stdin_write").exe, [], scratch, stdin="/dev/null")
    assert r["status"] == "OK" and out.startswith(b"OPENED wrote="), (r, out)


def test_without_nj_run_nj_runner_reaches_a_world_accessible_target(scratch):
    """General control, both layouts: as plain nj-runner (no nj-run), the read, the append and the stdin reopen
    all work on a controlled world-accessible file. So the 'blocked' results through nj-run come from nj-run,
    not from tools or probes that can't work at all."""
    target = scratch / "target.txt"
    target.write_text("original\n")
    target.chmod(0o666)
    p = subprocess.run([*AS_RUNNER, "cat", str(target)], capture_output=True)
    assert p.returncode == 0 and p.stdout == b"original\n", p
    subprocess.run([*AS_RUNNER, "sh", "-c", 'echo direct >> "$0"', str(target)], check=True)
    assert target.read_text() == "original\ndirect\n"
    with open(target) as f:
        subprocess.run([*AS_RUNNER, "sh", "-c", "echo reopened >> /proc/self/fd/0"], stdin=f, check=True)
    assert target.read_text() == "original\ndirect\nreopened\n"


@pytest.mark.skipif(not ON_MAC_SHARE, reason="mac-share layout only: the repo is not under /mnt/mac, so the "
                                             "mount mask is not what protects it (see test_native_layout_*)")
def test_mac_share_control_nj_runner_reaches_the_repo_without_nj_run(repo_probe):
    """Mount-mask specific control: on the Mac share (virtiofs shows every file as readable), plain nj-runner
    reads and writes the repo. Only the mask stops a submission, which is what the isolation tests check."""
    p = subprocess.run([*AS_RUNNER, "cat", str(REF)], capture_output=True)
    assert p.returncode == 0 and p.stdout == REF.read_bytes()
    subprocess.run([*AS_RUNNER, "sh", "-c", 'echo direct >> "$0"', str(repo_probe)], check=True)
    assert repo_probe.read_text() == "original\ndirect\n"
    with open(repo_probe) as f:
        subprocess.run([*AS_RUNNER, "sh", "-c", "echo reopened >> /proc/self/fd/0"], stdin=f, check=True)
    assert repo_probe.read_text() == "original\ndirect\nreopened\n"


@pytest.mark.skipif(ON_MAC_SHARE, reason="Linux-native layout only: on the Mac share the mount mask protects the "
                                         "repo (see test_mac_share_*)")
def test_native_layout_repo_is_private_to_the_owner(repo_probe):
    """Linux-native layout: nothing masks the repo, so its 0700 root is the protection (README: `chmod 700 .`).
    Plain nj-runner, without nj-run, can't read, list or write it. The general control above shows the same
    commands do work on a reachable file."""
    st = judge.REPO.stat()
    assert st.st_uid == os.getuid(), "the repo must be owned by the user running the judge"
    assert st.st_mode & 0o077 == 0, f"{judge.REPO} is {oct(st.st_mode & 0o777)}: run `chmod 700` on the repo root"
    digest = sha(repo_probe)
    for cmd in (["test", "-r", str(REF)], ["cat", str(REF)], ["ls", str(judge.REPO)],
                ["sh", "-c", 'echo direct >> "$0"', str(repo_probe)]):
        p = subprocess.run([*AS_RUNNER, *cmd], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        assert p.returncode != 0, f"nj-runner succeeded: {cmd}"
    assert sha(repo_probe) == digest


def test_stdin_from_the_repo_cannot_be_reopened_for_writing(compiled, scratch, repo_probe):
    """stdin that is a repo file: nj-run hands the child a root-owned 0444 copy, so reopening /proc/self/fd/0
    (a magic link that ignores the mask) can't reach the original."""
    digest = sha(repo_probe)
    r, out, _ = engine(compiled("iso_stdin_write").exe, [], scratch, stdin=repo_probe)
    assert r["status"] == "OK", r
    assert out.startswith(BLOCKED), out
    assert sha(repo_probe) == digest


def test_stdin_copy_has_the_same_content(compiled, scratch):
    """The stdin copy is byte-identical, also for a multi-chunk input (copy loop uses 64 KiB reads)."""
    big = judge.REPO / "build" / f"iso-big-{os.getpid()}.in"
    data = os.urandom(300_000)
    big.write_bytes(data)
    try:
        r, out, _ = engine("/usr/bin/sha256sum", [], scratch, stdin=big)
    finally:
        big.unlink()
    assert r["status"] == "OK", r
    assert out.split()[0].decode() == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("cmd", [
    ["/usr/bin/ls", "/mnt/mac/Users"],
    ["/usr/bin/ls", str(judge.REPO)],
    ["/usr/bin/ls", "/mnt/mac/Users/someone/.ssh"],
    ["/usr/bin/cat", str(REF)],
    ["/usr/bin/ls", "/mnt/mac"],
])
def test_item6_checks_through_nj_run(scratch, cmd):
    """M3a-fix item 6 listed the repo as nj-runner; through nj-run every one of these is denied."""
    r, out, err = engine(cmd[0], cmd[1:], scratch)
    assert r["status"] == "NONZERO_EXIT", (r, out, err)
    assert b"Permission denied" in err and out == b"", (out, err)


def test_mask_exists_only_in_the_childs_namespace(scratch):
    """While a run is live: the child's mountinfo has the mask (ro, nosuid, nodev, noexec, mode=000) and no
    shared propagation; the VM's own namespace has no mount at /mnt/mac."""
    cmd = ["sudo", "-n", str(judge.NJ_RUN), "--exe", "/usr/bin/sleep", "--arg", "3", "--stdin", "/dev/null",
           "--stdout", str(scratch / "o"), "--stderr", str(scratch / "e"), "--cpu-ms", "1000",
           "--wall-ms", "8000", "--mem-mb", "64", "--out-mb", "1", "--procs", "1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, env={"PATH": "/usr/bin:/bin"})
    try:
        pid = None
        for _ in range(100):
            p = subprocess.run(["pgrep", "-U", "nj-runner", "-x", "sleep"], capture_output=True, text=True)
            if p.stdout.strip():
                pid = int(p.stdout.split()[0])
                break
            time.sleep(0.03)
        assert pid, "the child never started"
        child = subprocess.run(["sudo", "-n", "cat", f"/proc/{pid}/mountinfo"], capture_output=True,
                               text=True, check=True).stdout.splitlines()
        ours = Path("/proc/self/mountinfo").read_text().splitlines()
    finally:
        out, _ = proc.communicate(timeout=15)
    assert '"status":"OK"' in out, out
    mask = [ln for ln in child if ln.split()[4] == "/mnt/mac"]
    assert len(mask) == 1, child
    fields = mask[0].split()
    assert set(fields[5].split(",")) >= {"ro", "nosuid", "nodev", "noexec"}, mask
    assert " - tmpfs " in mask[0] and "mode=000" in mask[0], mask
    assert not any("shared:" in ln for ln in child), "child mounts must be private (no propagation to the VM)"
    assert not [ln for ln in ours if ln.split()[4] == "/mnt/mac"], "the mask leaked into the VM's namespace"


def test_failed_isolation_step_reports_engine_error_and_never_execs(scratch):
    marker = scratch / "ran"
    r, _, _ = engine("/usr/bin/touch", [str(marker)], scratch, nj_run=BADMASK)
    assert r["status"] == "ENGINE_ERROR", r
    assert "mount mask" in r["error"] and "No such file" in r["error"], r
    assert not marker.exists(), "the child exec'd after a failed isolation step"
    # Control: the real engine runs the same command.
    r, _, _ = engine("/usr/bin/touch", [str(marker)], scratch)
    assert r["status"] == "OK" and marker.exists(), r


def test_user_namespace_cannot_unmask(scratch):
    """An unprivileged user namespace (enabled on this VM) gives the child CAP_SYS_ADMIN over a new mount
    namespace, but the mounts it inherits are locked: it can't unmount the mask or bind its way under it."""
    script = ('echo "inside uid=$(id -u)"; umount /mnt/mac; umount -l /mnt/mac; mkdir r && mount --rbind / r; '
              f'cat {REF}; cat r{REF}; echo done')
    r, out, err = engine("/usr/bin/unshare", ["-Urm", "/bin/sh", "-c", script], scratch,
                         limits=judge.Limits(cpu_ms=2000, wall_ms=5000, mem_mb=256, out_mb=1, procs=8))
    assert b"inside uid=0" in out, (r, out, err)  # the user namespace really was created
    assert out.rstrip().endswith(b"done"), (out, err)
    assert REF.read_bytes()[:40] not in out, "ref.cpp was readable from a user namespace"
    assert err.count(b"Permission denied") >= 2, err


def test_compile_workdir_under_the_mask_is_refused(scratch):
    """nj-run hides /mnt/mac from the compiler, so compile_cpp refuses a workdir there, also through a symlink.
    Controlled paths, so this holds in both layouts; the check runs before anything is created."""
    src = judge.REPO / "tests" / "fixtures" / "ab.cpp"
    under = judge.MASKED_ROOT / "nj-test-never-created" / "w"
    assert not under.parent.exists()
    with pytest.raises(ValueError, match="hides"):
        judge.compile_cpp(src, workdir=under)
    link = scratch / "link"
    link.symlink_to(under.parent)
    with pytest.raises(ValueError, match="hides"):
        judge.compile_cpp(src, workdir=link / "w")
    assert not under.parent.exists()
    # Control: a private /tmp workdir outside the mask compiles.
    c = judge.compile_cpp(src)
    try:
        assert c.ok and c.exe.is_file(), c.log
    finally:
        shutil.rmtree(c.workdir, ignore_errors=True)


def test_submission_cannot_read_other_runs_files(problems, compiled, scratch):
    """A verify check leaves the expected answer (check.ans), the input, ref's binary and ref's output in /tmp.
    A submission run right after must not read any of them. Positive control: a planted world-readable
    nj-judge-* dir is found and read by the same probe."""
    from nexus import verify
    p = problems["maxsub"]
    sub = p.compiled(p.bugs["overflow"].path)
    c = verify.check(p, sub, p.gen(1, "small"))
    assert c.failing and (p.scratch / "check.ans").read_text().strip() == c.expected.strip()
    ref = p.compiled(p.ref_src)
    private = [p.scratch, sub.workdir, ref.workdir]
    for d in private:
        assert d.stat().st_mode & 0o777 == 0o700, d
    assert (ref.workdir / "run.out").stat().st_mode & 0o777 == 0o600
    decoy = Path(tempfile.mkdtemp(prefix="nj-judge-decoy-"))
    try:
        decoy.chmod(0o755)
        (decoy / "run.out").write_text("decoy\n")
        (decoy / "run.out").chmod(0o644)
        r, out, err = engine(compiled("iso_peek").exe, [], scratch)
    finally:
        shutil.rmtree(decoy)
    assert r["status"] == "OK", (r, err)
    reads = [ln.split()[1] for ln in out.decode().splitlines() if ln.startswith("READ ")]
    assert f"{decoy}/run.out" in reads, out  # the probe does find readable files
    leaked = [x for x in reads if any(x.startswith(f"{d}/") for d in private)]
    assert not leaked, f"a submission read another run's files: {leaked}"
    assert int(out.split(b"dirs=")[1].split()[0]) >= 4, out  # it saw (at least) our dirs and the decoy
