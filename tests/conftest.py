import shutil
import subprocess
from pathlib import Path

import pytest

from nexus import judge
from nexus.offline import NetworkBlocked, block_network  # noqa: F401  (NetworkBlocked: tests import it from here)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session", autouse=True)
def engine_ready():
    if not judge.NJ_RUN.is_file():
        pytest.exit(f"{judge.NJ_RUN} not built; run the cmake build first", returncode=2)
    if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode != 0:
        pytest.exit("passwordless sudo is required to run nj-run", returncode=2)


NETWORK_ATTEMPTS: list[str] = []  # every blocked attempt, so one swallowed by a broad `except` still fails


@pytest.fixture(scope="session", autouse=True)
def no_network():
    """The suite makes zero network calls: name resolution and every non-Unix-socket connect, sendto and
    sendmsg raise NetworkBlocked, and each attempt is recorded and fails the session at teardown even if some code caught the
    exception. Same guard as `python -m nexus.offline` (nexus/offline.py, which lists what it doesn't cover:
    child processes such as nj-run, g++ and git; none of them uses the network)."""
    undo, _ = block_network(NETWORK_ATTEMPTS)
    yield
    undo()
    assert NETWORK_ATTEMPTS == [], f"network access was attempted during the tests: {NETWORK_ATTEMPTS}"


def _vm_mac_mounts() -> list[str]:
    out = subprocess.run(["mount"], capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if " on /mnt/mac" in line]


@pytest.fixture(scope="session", autouse=True)
def vm_mount_table_unchanged():
    """nj-run masks /mnt/mac only inside each child's private mount namespace: after the whole session, the
    VM's own `mount` output for /mnt/mac must be exactly what it was before."""
    before = _vm_mac_mounts()
    assert before, "expected the repo's virtiofs mount under /mnt/mac"
    yield
    assert _vm_mac_mounts() == before, "nj-run's /mnt/mac mask leaked into the VM's mount namespace"


@pytest.fixture(scope="session")
def compiled():
    """compiled('segfault') -> Compiled, compiled once per session through nj-run."""
    cache: dict[str, judge.Compiled] = {}

    def get(name: str) -> judge.Compiled:
        if name not in cache:
            cache[name] = judge.compile_cpp(FIXTURES / f"{name}.cpp")
        return cache[name]

    yield get
    for c in cache.values():
        shutil.rmtree(c.workdir, ignore_errors=True)


@pytest.fixture(scope="session")
def problems():
    """slug -> Problem, loaded once per session (compiles and ref outputs are cached)."""
    from nexus.problem import Problem
    from tests.problem_set import suite_problems

    loaded = {}
    try:
        for root in suite_problems():  # a bad folder must not leak the scratch dirs of those already loaded
            loaded[root.name] = Problem(root)
    except Exception:
        for p in loaded.values():
            p.close()
        raise
    yield loaded
    for p in loaded.values():
        p.close()
