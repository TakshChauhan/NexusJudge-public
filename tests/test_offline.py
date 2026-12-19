"""nexus.offline: the Python-level network guard used by the suite (conftest) and by offline replays.

Each check runs in a fresh interpreter, so it sees the guard exactly as `python -m nexus.offline` installs it,
not the suite's own copy. Only loopback addresses and "localhost" are used, or the real functions are stubbed
out before the guard is installed (STUBS), so even a broken guard would send nothing off this machine."""

import subprocess
import sys
import textwrap

import pytest

from nexus import judge
from nexus.offline import BLOCKED_EXIT

ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}


def py(*args, extra_env=None):
    return subprocess.run([sys.executable, *args], cwd=judge.REPO, capture_output=True, text=True,
                          env={**ENV, **(extra_env or {})}, timeout=60)


def test_guard_blocks_and_records_inet_tcp_and_udp_but_not_unix_sockets(tmp_path):
    code = textwrap.dedent(f"""
        import socket
        from nexus.offline import NetworkBlocked, block_network
        orig, socket_sendto = socket.getaddrinfo, socket.socket.sendto
        undo, attempts = block_network()
        tries = [lambda: socket.getaddrinfo("localhost", 80),
                 lambda: socket.create_connection(("127.0.0.1", 9), timeout=1),
                 lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("127.0.0.1", 9)),
                 lambda: socket.socket(socket.AF_INET6, socket.SOCK_STREAM).connect_ex(("::1", 9)),
                 lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).connect(("127.0.0.1", 9)),
                 lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 9)),
                 lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendmsg([b"x"], [], 0, ("127.0.0.1", 9))]
        for t in tries:
            try:
                t()
                raise SystemExit("not blocked")
            except NetworkBlocked:
                pass
        assert len(attempts) == 7, attempts
        srv = socket.socket(socket.AF_UNIX)
        srv.bind({str(tmp_path / "s")!r}); srv.listen(1)
        cli = socket.socket(socket.AF_UNIX); cli.connect({str(tmp_path / "s")!r})   # Unix sockets still work
        a, b = socket.socketpair()  # AF_UNIX datagrams/streams still work
        a.sendmsg([b'y']); assert b.recv(1) == b'y'
        assert len(attempts) == 7
        assert issubclass(NetworkBlocked, AssertionError) and not issubclass(NetworkBlocked, OSError)
        undo()
        assert socket.getaddrinfo is orig and socket.socket.sendto is socket_sendto
        print("ok")
    """)
    p = py("-c", code)
    assert p.returncode == 0 and p.stdout.strip() == "ok", (p.stdout, p.stderr)


ATTEMPT = 'socket.getaddrinfo("localhost", 443)'
UDP = 'socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 9))'


@pytest.mark.parametrize("body", [
    # swallowed by a broad except, then a normal end
    f"try:\n    {ATTEMPT}\nexcept BaseException:\n    pass\nprint('finished normally')",
    # NetworkBlocked caught by name, then sys.exit(0)
    f"from nexus.offline import NetworkBlocked\ntry:\n    {ATTEMPT}\nexcept NetworkBlocked:\n    pass\n"
    "import sys\nsys.exit(0)",
    # then SystemExit raised directly, with a message (exit status 1 for Python)
    f"try:\n    {ATTEMPT}\nexcept BaseException:\n    pass\nraise SystemExit('done')",
    # not caught at all
    ATTEMPT,
    # caught, then an unrelated crash
    f"try:\n    {ATTEMPT}\nexcept BaseException:\n    pass\nraise RuntimeError('later failure')",
    # a UDP datagram, swallowed
    f"try:\n    {UDP}\nexcept BaseException:\n    pass",
], ids=["swallowed", "caught-then-sys-exit-0", "raise-SystemExit", "uncaught", "then-crash", "udp-sendto"])
def test_any_attempt_forces_the_blocked_exit(tmp_path, body):
    """Whatever the module does after an attempt, the run exits BLOCKED_EXIT."""
    (tmp_path / "sneaky.py").write_text("import socket\n" + body + "\n")
    p = py("-m", "nexus.offline", "sneaky", extra_env={"PYTHONPATH": str(tmp_path)})
    assert p.returncode == BLOCKED_EXIT, (p.returncode, p.stdout, p.stderr)
    assert "1 blocked network attempt" in p.stderr, p.stderr


@pytest.mark.parametrize("body,code", [("import sys\nsys.exit(0)", 0), ("import sys\nsys.exit(7)", 7),
                                       ("raise SystemExit('msg')", 1), ("raise RuntimeError('x')", 1),
                                       ("print('ok')", 0)])
def test_without_attempts_the_modules_own_exit_status_is_kept(tmp_path, body, code):
    (tmp_path / "clean.py").write_text(body + "\n")
    p = py("-m", "nexus.offline", "clean", extra_env={"PYTHONPATH": str(tmp_path)})
    assert p.returncode == code and "no network attempt by clean" in p.stderr, (p.returncode, p.stderr)


def test_runner_passes_through_the_module_and_its_exit_code():
    p = py("-m", "nexus.offline", "nexus.evaluate", "--help")
    assert p.returncode == 0 and "usage: python -m nexus.evaluate" in p.stdout, p.stderr
    assert "no network attempt by nexus.evaluate" in p.stderr
    p = py("-m", "nexus.offline", "nexus.evaluate", "--arms", "no-such-arm")
    assert p.returncode == 2 and "unknown arms" in p.stderr, (p.returncode, p.stderr)
    p = py("-m", "nexus.offline")
    assert p.returncode == 2 and "usage" in p.stderr


def test_named_handler_runs_under_the_runner_and_the_exit_is_still_blocked(tmp_path):
    """`except NetworkBlocked` in the module must catch what the runner's guard raises. The exit status alone can't
    show that: an uncaught NetworkBlocked also exits 3. So the handler itself prints a marker."""
    (tmp_path / "named.py").write_text(textwrap.dedent(f"""
        import socket, sys
        from nexus.offline import NetworkBlocked
        try:
            {ATTEMPT}
        except NetworkBlocked:
            print("NAMED-HANDLER-RAN")
        print("REACHED-THE-END")
        sys.exit(0)
    """))
    p = py("-m", "nexus.offline", "named", extra_env={"PYTHONPATH": str(tmp_path)})
    assert p.stdout.splitlines() == ["NAMED-HANDLER-RAN", "REACHED-THE-END"], (p.stdout, p.stderr)
    assert p.returncode == BLOCKED_EXIT, (p.returncode, p.stderr)
    assert "1 blocked network attempt" in p.stderr and "raised" not in p.stderr, p.stderr


# Replaces every function the guard patches with a stub, before the guard is installed: whatever a broken guard
# let through would reach the stub (and fail the test), not a resolver or a socket.
STUBS = """
import os, socket, traceback
def stub(*a, **k):
    print("REAL FUNCTION REACHED"); os._exit(9)
METHODS = ("connect", "connect_ex", "sendto", "sendmsg")
FUNCTIONS = ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
             "getnameinfo", "getfqdn")
for n in METHODS: setattr(socket.socket, n, stub)
for n in FUNCTIONS: setattr(socket, n, stub)
from nexus.offline import NetworkBlocked, block_network
"""
SENTINEL = "SENTINEL7f3a9c"  # handed over in the environment, so it is in no source line unless a test puts it there


def test_every_resolver_is_blocked_without_resolving():
    p = py("-c", STUBS + textwrap.dedent("""
        undo, attempts = block_network()
        calls = {
            "getaddrinfo": lambda: socket.getaddrinfo(host="localhost", port=443),
            "gethostbyname": lambda: socket.gethostbyname("localhost"),
            "gethostbyname_ex": lambda: socket.gethostbyname_ex("localhost"),
            "gethostbyaddr": lambda: socket.gethostbyaddr("127.0.0.1"),
            "getnameinfo": lambda: socket.getnameinfo(("::1", 443, 0, 0), 0),
            "getfqdn": lambda: socket.getfqdn("localhost"),
            "getfqdn()": lambda: socket.getfqdn(),
        }
        for name, call in calls.items():
            try:
                call()
            except NetworkBlocked as e:
                print(name, "->", e)
            else:
                print(name, "NOT BLOCKED")
        assert len(attempts) == len(calls), attempts
    """))
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert p.stdout.splitlines() == [f"{name} -> network access attempted: {what}" for name, what in [
        ("getaddrinfo", "getaddrinfo(localhost:443)"), ("gethostbyname", "gethostbyname(localhost)"),
        ("gethostbyname_ex", "gethostbyname_ex(localhost)"), ("gethostbyaddr", "gethostbyaddr(127.0.0.1)"),
        ("getnameinfo", "getnameinfo([::1]:443)"), ("getfqdn", "getfqdn(localhost)"), ("getfqdn()", "getfqdn")]]


@pytest.mark.parametrize("ending", ["normal", "NetworkBlocked", "RuntimeError", "SystemExit"])
def test_undo_restores_the_original_objects(ending):
    """Every patched name gets its original object back, also when the guarded code raises. (The real functions
    here: identity only, nothing is called but a guarded getfqdn.)"""
    p = py("-c", textwrap.dedent(f"""
        import socket
        from nexus.offline import _FUNCTIONS, _METHODS, NetworkBlocked, block_network
        names = [(socket.socket, n) for n in ("connect", "connect_ex", "sendto", "sendmsg")] + [
            (socket, n) for n in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex",
                                  "gethostbyaddr", "getnameinfo", "getfqdn")]
        assert {{n for _, n in names}} == set(_METHODS + _FUNCTIONS)   # this list covers all that is patched
        before = [getattr(o, n) for o, n in names]
        undo, _ = block_network()
        caught = "normal"
        try:
            for (o, n), orig in zip(names, before):
                assert getattr(o, n) is not orig, n
            if {ending!r} == "NetworkBlocked":
                socket.getfqdn("localhost")
            elif {ending!r} != "normal":
                raise {{"RuntimeError": RuntimeError, "SystemExit": SystemExit}}[{ending!r}]("x")
        except (NetworkBlocked, RuntimeError, SystemExit) as e:
            caught = type(e).__name__
        finally:
            undo()
        assert caught == {ending!r}, caught
        for (o, n), orig in zip(names, before):
            assert getattr(o, n) is orig, n
        print("restored", len(names))
    """))
    assert p.returncode == 0 and p.stdout.strip() == "restored 11", (p.stdout, p.stderr)


def test_diagnostics_never_hold_a_payload_or_a_url():
    """Payloads, URLs and credentials in any argument, and in an exception being handled at the time, stay out of
    the exception (message, args, chain, locals of the guard's frames) and of the recorded attempts."""
    p = py("-c", STUBS + textwrap.dedent("""
        import sys, urllib.request
        S = os.environ["SENTINEL"]; data = S.encode(); url = f"https://localhost/v1/x?key={S}"
        udp = lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        lo = ("127.0.0.1", 9)
        calls = [   # (call, what may be reported)
            (lambda: udp().sendto(data, lo), "sendto(127.0.0.1:9)"),
            (lambda: udp().sendto(data, 0, lo), "sendto(127.0.0.1:9)"),
            (lambda: udp().sendto(data), "sendto"),
            (lambda: udp().sendmsg([data]), "sendmsg"),
            (lambda: udp().sendmsg([data], [(1, 1, data)]), "sendmsg"),
            (lambda: udp().sendmsg([b"a", data], [], 0, lo), "sendmsg(127.0.0.1:9)"),
            (lambda: udp().sendmsg([data], [], 0, None), "sendmsg"),
            (lambda: udp().connect((url, 443)), "connect(<host withheld>:443)"),
            (lambda: udp().connect_ex(url), "connect_ex"),
            (lambda: socket.create_connection(address=(f"user:{S}@localhost", 80)),
             "create_connection(<host withheld>:80)"),
            (lambda: socket.getaddrinfo(url, 443), "getaddrinfo(<host withheld>:443)"),
            (lambda: socket.getaddrinfo(data + b"\\0\\xff", 443), "getaddrinfo(<host withheld>:443)"),
            (lambda: socket.getaddrinfo("localhost", S), "getaddrinfo(localhost)"),
            (lambda: socket.getaddrinfo(f"::1%{S}", 443), "getaddrinfo([::1]:443)"),
            (lambda: socket.gethostbyname(f"key={S}"), "gethostbyname(<host withheld>)"),
            (lambda: socket.gethostbyname_ex(url), "gethostbyname_ex(<host withheld>)"),
            (lambda: socket.gethostbyaddr(url), "gethostbyaddr(<host withheld>)"),
            (lambda: socket.getnameinfo((url, 443), 0), "getnameinfo(<host withheld>:443)"),
            (lambda: socket.getfqdn(name=url), "getfqdn(<host withheld>)"),
            # through urllib: the URL and the body never reach the guard, only the host and port do
            (lambda: urllib.request.urlopen(f"http://localhost:9/v1/x?key={S}", data=data, timeout=1),
             "create_connection(localhost:9)"),
        ]
        undo, attempts = block_network()
        for i, (call, what) in enumerate(calls):
            try:
                try:
                    raise ValueError(url)      # what the caller is handling when it goes to the network
                except ValueError:
                    call()
            except NetworkBlocked as e:
                assert e.__cause__ is None and e.__context__ is None, i
                assert str(e) == f"network access attempted: {what}", (i, str(e))
                guard_locals = []
                tb = e.__traceback__
                while tb:
                    if tb.tb_frame.f_code.co_filename.endswith("offline.py"):
                        guard_locals.append(repr(tb.tb_frame.f_locals))
                    tb = tb.tb_next
                assert len(guard_locals) == 2, i
                seen = [str(e), repr(e), repr(e.args), *guard_locals, *traceback.format_exception(e)]
                assert not any(S in text for text in seen), i
            else:
                raise SystemExit(f"call {i} not blocked")
        assert attempts == [what for _, what in calls]
        assert S not in repr(attempts)
        print("ok", len(calls))
    """), extra_env={"SENTINEL": SENTINEL})
    assert SENTINEL not in p.stdout + p.stderr, (p.stdout, p.stderr)
    assert p.returncode == 0 and p.stdout.strip() == "ok 20", (p.stdout, p.stderr)


SEND = 'socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendmsg([S.encode()], [], 0, ("127.0.0.1", 9))'
GET = 'urllib.request.urlopen("http://localhost:9/v1/x?key=" + S, data=S.encode(), timeout=1)'


@pytest.mark.parametrize("body,reported", [
    (f"try:\n    {SEND}\nexcept BaseException:\n    pass", "sendmsg(127.0.0.1:9)"),
    (f"try:\n    {GET}\nexcept BaseException:\n    pass", "create_connection(localhost:9)"),
    (GET, "create_connection(localhost:9)"),
    # the source line of an uncaught attempt holds the payload
    (SEND.replace("S.encode()", f"b'{SENTINEL}'"), "sendmsg(127.0.0.1:9)"),
    # attempted while handling an error whose text holds the URL
    (f"try:\n    raise ValueError('?key=' + S)\nexcept ValueError:\n    {SEND}", "sendmsg(127.0.0.1:9)"),
    # the module puts the URL into its own error, or exit message, after the attempt
    (f"try:\n    {SEND}\nexcept BaseException:\n    raise RuntimeError('failed: ?key=' + S)", "sendmsg(127.0.0.1:9)"),
    (f"try:\n    {SEND}\nexcept BaseException:\n    raise SystemExit('failed: ?key=' + S)", "sendmsg(127.0.0.1:9)"),
], ids=["swallowed-payload", "swallowed-url", "uncaught-url", "uncaught-literal-payload", "while-handling-url-error",
        "then-crash-with-url", "then-exit-message-with-url"])
def test_runner_output_never_holds_a_payload_or_a_url(tmp_path, body, reported):
    (tmp_path / "leaky.py").write_text(f"import os, socket, urllib.request\nS = os.environ['SENTINEL']\n{body}\n")
    p = py("-m", "nexus.offline", "leaky", extra_env={"PYTHONPATH": str(tmp_path), "SENTINEL": SENTINEL})
    assert SENTINEL not in p.stdout + p.stderr and "?key=" not in p.stderr, (p.stdout, p.stderr)
    assert p.returncode == BLOCKED_EXIT, (p.returncode, p.stderr)
    assert f"1 blocked network attempt(s): ['{reported}']" in p.stderr, p.stderr


def test_runner_keeps_the_modules_traceback_when_nothing_was_attempted(tmp_path):
    (tmp_path / "crash.py").write_text("raise RuntimeError('useful detail')\n")
    p = py("-m", "nexus.offline", "crash", extra_env={"PYTHONPATH": str(tmp_path)})
    assert p.returncode == 1 and "RuntimeError: useful detail" in p.stderr, (p.returncode, p.stderr)
