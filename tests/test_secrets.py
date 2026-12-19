"""Secret safety: keys in the parent env never reach a submission; nj-runner can't read the key file.

Every test uses synthetic sentinel keys, so the suite needs no real credentials. One operational check looks at
the real key file's metadata when it exists, and is skipped, with the reason shown by `-rs`, when it doesn't."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from nexus import judge
from nexus.llm.real import KEY_FILE, load_key

SENTINEL = "sk-nexus-SENTINEL-7f3a9c"


def _run_env_dump(compiled, public_dir: Path, env: dict | None) -> bytes:
    c = compiled("env_dump")
    inp = public_dir / "empty.in"
    inp.write_text("")
    inp.chmod(0o644)
    out, err = c.workdir / "env.out", c.workdir / "env.err"
    cmd = ["sudo", "-n"] + ([f"--preserve-env={','.join(k for k in env if k != 'PATH')}"] if env else []) + [
        str(judge.NJ_RUN), "--exe", str(c.exe), "--stdin", str(inp), "--stdout", str(out), "--stderr", str(err),
        "--cpu-ms", "1000", "--wall-ms", "3000", "--mem-mb", "256", "--out-mb", "1", "--procs", "1"]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    assert '"status":"OK"' in p.stdout.replace(" ", ""), (p.stdout, p.stderr)
    return out.read_bytes()


def test_sentinel_key_in_parent_env_never_reaches_child(compiled, monkeypatch):
    for var in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "NEXUS_TEST_SECRET"):
        monkeypatch.setenv(var, SENTINEL)
    # 1. The normal path: judge.run only passes PATH to sudo.
    c = compiled("env_dump")
    inp = c.workdir / "empty.in"
    inp.write_text("")
    inp.chmod(0o644)
    result, out, err = judge.run(c.exe, inp, judge.DEFAULT_LIMITS, c.workdir)
    assert result["status"] == "OK" and SENTINEL.encode() not in out + err and out == b""
    # 2. Even if sudo is told to keep the secrets, nj-run's child gets an empty environment.
    env = {"PATH": "/usr/bin:/bin", **{v: os.environ[v] for v in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY",
                                                                  "NEXUS_TEST_SECRET")}}
    control = subprocess.run(["sudo", "-n", "--preserve-env=NEXUS_TEST_SECRET", "/usr/bin/env"],
                             capture_output=True, text=True, env=env).stdout
    assert SENTINEL in control, "control: sudo should pass the secret through, or case 2 proves nothing"
    got = _run_env_dump(compiled, c.workdir, env)
    assert SENTINEL.encode() not in got and got == b""


def _runner_can(*cmd: str) -> bool:
    """Whether plain nj-runner (no nj-run) succeeds at cmd. Its output is discarded, never shown: for the real
    key file, a failing check must not print the key into a test report."""
    return subprocess.run(["sudo", "-n", "-u", "nj-runner", *cmd], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


@pytest.fixture
def world_dir():
    """A /tmp dir nj-runner can traverse (0755), so each test below isolates exactly one permission layer."""
    d = Path(tempfile.mkdtemp(prefix="nj-secret-"))
    d.chmod(0o755)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_synthetic_key_file_unreadable_by_nj_runner(world_dir):
    """Credential-free: the two layers that keep the key file from nj-runner (DECISIONS.md, 2026-10-29), each
    on a synthetic key, plus a positive control showing the probe can read when neither layer is there."""
    def key_file(parent: Path, mode: int) -> Path:
        f = parent / "env"
        f.write_text(f"GEMINI_API_KEY={SENTINEL}\nGEMINI_TIER=free\n")
        f.chmod(mode)
        return f

    # Control: a 0644 file in a 0755 dir is readable, so the denials below come from the permissions.
    (open_dir := world_dir / "open").mkdir()
    open_dir.chmod(0o755)
    control = key_file(open_dir, 0o644)
    assert _runner_can("test", "-r", str(control)) and _runner_can("cat", str(control))
    # Layer 1, the file's mode: 0600 in a traversable dir.
    (mode_dir := world_dir / "mode").mkdir()
    mode_dir.chmod(0o755)
    f = key_file(mode_dir, 0o600)
    assert load_key("GEMINI_API_KEY", f) == SENTINEL  # the mode the client requires
    assert not _runner_can("test", "-r", str(f)) and not _runner_can("cat", str(f))
    assert _runner_can("ls", str(mode_dir))  # the dir was traversable: the file mode did the work
    # Layer 2, the directory: even a 0644 file can't be reached through a 0700 dir.
    (private := world_dir / "private").mkdir()
    private.chmod(0o700)
    g = key_file(private, 0o644)
    for cmd in (["test", "-r", str(g)], ["cat", str(g)], ["ls", str(private)]):
        assert not _runner_can(*cmd), cmd
    assert f.read_text().count(SENTINEL) == 1  # nothing was changed


def test_real_key_file_is_private():
    """Operational check of the real key file, when there is one (README step 4). Metadata and permission
    probes only: this process only stats it, and nj-runner's probes are `test` (stat/access(2), which open
    nothing) and a listing of the parent dir. Nothing opens or reads the file, and no probe output is kept."""
    if not KEY_FILE.exists():
        pytest.skip(f"no key file at {KEY_FILE}: credential-free run (only needed to record new LLM runs)")
    st = KEY_FILE.stat()
    assert KEY_FILE.is_file() and st.st_uid == os.getuid(), f"{KEY_FILE}: must be a file owned by uid {os.getuid()}"
    assert st.st_mode & 0o777 == 0o600, f"{KEY_FILE} is {oct(st.st_mode & 0o777)}; run chmod 600"
    assert not KEY_FILE.resolve().is_relative_to(judge.REPO), f"{KEY_FILE} is inside the project"
    for cmd in (["test", "-r", str(KEY_FILE)], ["test", "-e", str(KEY_FILE)], ["ls", str(KEY_FILE.parent)]):
        assert not _runner_can(*cmd), f"nj-runner succeeded: {cmd[0]} {cmd[-2]} {cmd[-1]}"


GEMINI_SENTINEL = "AIza-nexus-GEMINI-SENTINEL-93c1"


def _files_containing(root: Path, needle: str) -> list[str]:
    return [str(p) for p in root.rglob("*") if p.is_file() and needle.encode() in p.read_bytes()]


def test_gemini_key_never_reaches_logs_cache_results_ledger_or_child(compiled, tmp_path, monkeypatch, capsys,
                                                                     caplog):
    """A full eval through the CLI with a sentinel Gemini key (fake HTTP layer): the key is sent, as a header,
    and appears nowhere else: not in the out dir (journal, results, summary, findings, transcripts), the
    cache, the quota ledger, stdout/stderr, logging, os.environ, or a submission's environment."""
    from nexus import evaluate
    from tests.test_evaluate import NO_RUN_REPLY, _gemini_cli
    from tests.test_gemini import Transport, ok

    transport = Transport(ok(NO_RUN_REPLY))
    argv = _gemini_cli(tmp_path, monkeypatch, transport, GEMINI_SENTINEL)
    assert evaluate.main(argv) == 0
    # Control: the key really was used, so its absence below means something.
    assert transport.calls and all(c["headers"]["x-goog-api-key"] == GEMINI_SENTINEL for c in transport.calls)
    assert all(GEMINI_SENTINEL not in c["url"] and GEMINI_SENTINEL not in json.dumps(c["body"])
               for c in transport.calls)
    for d in ("run", "cache", "quota"):
        assert (tmp_path / d).is_dir() and _files_containing(tmp_path / d, GEMINI_SENTINEL) == [], d
    captured = capsys.readouterr()
    assert GEMINI_SENTINEL not in captured.out + captured.err + caplog.text
    assert GEMINI_SENTINEL not in "".join(os.environ.values())
    # A submission run after the calls still gets an empty environment.
    c = compiled("env_dump")
    inp = c.workdir / "empty.in"
    inp.write_text("")
    result, out, err = judge.run(c.exe, inp, judge.DEFAULT_LIMITS, c.workdir)
    assert result["status"] == "OK" and out == b"" and GEMINI_SENTINEL.encode() not in out + err


def test_gemini_errors_that_echo_the_key_are_scrubbed(tmp_path):
    """Even a hostile or buggy error body, or a transport error, that contains the key is scrubbed before it
    reaches an exception or the ledger."""
    from nexus.llm.real import GeminiProvider, ProviderError, TransportError
    from tests.test_gemini import MSGS, MODEL, Clock, Transport

    f = tmp_path / "env"
    f.write_text(f"GEMINI_API_KEY={GEMINI_SENTINEL}\nGEMINI_TIER=free\n")
    f.chmod(0o600)
    echo = {"error": {"status": "UNAUTHENTICATED", "message": f"API key {GEMINI_SENTINEL} not valid"}}
    clock = Clock()
    for script in ([(401, echo)], [TransportError(f"URLError: bad key {GEMINI_SENTINEL}")]):
        g = GeminiProvider(MODEL, f, rpm=100, rpd=1000, ledger_dir=tmp_path / "quota", transport=Transport(*script),
                           clock=clock, sleep=clock.sleep)
        with pytest.raises(ProviderError) as e:
            g.complete(MSGS, 100)
        assert GEMINI_SENTINEL not in str(e.value) and "<key>" in str(e.value)
    assert _files_containing(tmp_path / "quota", GEMINI_SENTINEL) == []
