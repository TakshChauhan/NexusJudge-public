"""Network denial for this Python process: the test suite's guard, and a runner for offline replays.

    python -m nexus.offline nexus.evaluate --provider gemini ... --replay ...

runs the module as `python -m` would, with the guard installed. It exits 3 if anything tried the network,
whatever the module did afterwards: caught NetworkBlocked or any exception, called sys.exit(0), raised
SystemExit or crashed.

What it intercepts, in *this* Python process, for every socket family except AF_UNIX:
- socket.socket.connect / connect_ex: TCP, and UDP "connect";
- socket.socket.sendto / sendmsg: UDP datagrams to an address;
- socket.create_connection, and name resolution: socket.getaddrinfo, gethostbyname, gethostbyname_ex,
  gethostbyaddr, getnameinfo and getfqdn.

urllib, http.client, ssl and the Gemini client all go through these.

What it reports: the operation, and the destination's host and port when they are plainly that. Never a payload,
a URL, any other argument, or an exception that was being handled at the time. Once an attempt was made, the
runner also withholds the module's own traceback text and exit message. (What the module itself prints is not
filtered.)

What it does NOT cover:
- child processes and native binaries: g++/gcc, git, sudo, tar, nj-run and the submissions it runs;
- networking done inside C code (a C extension's own resolver or HTTP client), or through ctypes or raw syscalls;
- the low-level `_socket` module used directly, and sockets connected before the guard was installed;
- functions imported by name before the guard was installed (`from socket import getaddrinfo`): that reference is
  still the original;
- os._exit(): it ends the process before the attempt check, so the exit status is not forced (the attempt itself
  still raised NetworkBlocked at the call site). The same goes for attempts made after the module has returned,
  in an atexit handler or a thread still running;
- attempts in a forked child (its record isn't the parent's).

It is a tripwire for our own Python code (defense in depth for replays), not a sandbox and not OS-level network
isolation.
"""

from __future__ import annotations

import ipaddress
import re
import runpy
import socket
import sys
import traceback
from collections.abc import Callable

BLOCKED_EXIT = 3


class NetworkBlocked(AssertionError):
    """Not an OSError on purpose: urllib and the Gemini client catch OSError, and this must not be retried or
    reported as a transport error."""


_METHODS = ("connect", "connect_ex", "sendto", "sendmsg")  # of socket.socket
_FUNCTIONS = ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
              "getnameinfo", "getfqdn")  # of the socket module
_HOSTNAME = re.compile(r"(?=.{1,253}\Z)[A-Za-z0-9_-]{1,63}(\.[A-Za-z0-9_-]{1,63})*\.?")


def _safe_host(host) -> str:
    """The host if it is an IP address or has the form of a host name. Anything else (a URL, user:password@host,
    key=value, raw bytes) is withheld whole: no attempt to cut the secret part out."""
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if isinstance(host, str):
        try:
            ip = ipaddress.ip_address(host.partition("%")[0])  # without the zone id, which is free text
            return f"[{ip}]" if ip.version == 6 else str(ip)
        except ValueError:
            if _HOSTNAME.fullmatch(host):
                return host
    return "<host withheld>"


def _describe(op: str, a: tuple, k: dict) -> str:
    """`op(host:port)`, or `op` alone if the call has no such destination. Reads only the argument that holds the
    destination, by its position in op's signature, never "the last one": sendmsg([payload]) has no address."""
    if op == "sendto":                                   # (data, address) or (data, flags, address)
        dest = a[-1] if len(a) > 1 else None
    elif op == "sendmsg":                                # (buffers, ancdata, flags, address)
        dest = a[3] if len(a) > 3 else None
    elif op in ("connect", "connect_ex", "create_connection", "getnameinfo"):
        dest = a[0] if a else k.get("address")
    else:                                                # a resolver: (host, ...), getaddrinfo(host, port, ...)
        host = a[0] if a else k.get("host", k.get("name"))
        port = (a[1] if len(a) > 1 else k.get("port")) if op == "getaddrinfo" else None
        dest = None if host is None else (host, port)
    if not isinstance(dest, tuple) or len(dest) < 2:
        return op
    port = f":{dest[1]}" if type(dest[1]) is int and 0 <= dest[1] <= 65535 else ""
    return f"{op}({_safe_host(dest[0])}{port})"


def block_network(attempts: list[str] | None = None) -> tuple[Callable[[], None], list[str]]:
    """Install the guard. -> (undo, attempts): attempts (the given list, or a new one) records every blocked call,
    so one swallowed by a broad `except` is still seen."""
    attempts = [] if attempts is None else attempts
    real = [(owner, name, getattr(owner, name))
            for owner, names in ((socket.socket, _METHODS), (socket, _FUNCTIONS)) for name in names]

    def blocked(what):
        attempts.append(what)
        try:
            raise NetworkBlocked(f"network access attempted: {what}")
        except NetworkBlocked as e:
            e.__context__ = None  # the caller may be handling an error whose text holds a URL or a key
            raise

    def guard(owner, name, fn):
        def wrapper(*a, **k):
            is_method = owner is socket.socket
            if is_method and a[0].family == socket.AF_UNIX:
                return fn(*a, **k)
            what = _describe(name, a[1:] if is_method else a, k)
            del a, k  # so that a traceback printed with its locals doesn't show the payload in this frame
            return blocked(what)
        wrapper.__name__ = name
        return wrapper

    for owner, name, fn in real:
        setattr(owner, name, guard(owner, name, fn))

    def undo():
        for owner, name, fn in real:
            setattr(owner, name, fn)

    return undo, attempts


def main(argv: list[str]) -> int:
    if not argv or argv[0].startswith("-"):
        print("usage: python -m nexus.offline MODULE [ARGS...]", file=sys.stderr)
        return 2
    module, args = argv[0], argv[1:]
    _, attempts = block_network()  # never undone: the process ends next, and its exit handlers stay blocked too
    code = 0
    sys.argv = [module, *args]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if not isinstance(e.code, int) and e.code is not None:
            print("nexus.offline: exit message withheld" if attempts else e.code, file=sys.stderr)
    except KeyboardInterrupt:
        code = 130
    except BaseException as e:  # still check the attempts below, which matter more than this traceback
        if attempts:  # locations only: its message, its chain and its source lines may hold a URL or a payload
            print(f"nexus.offline: {module} raised {type(e).__name__} (text withheld) at:", file=sys.stderr)
            for f in traceback.extract_tb(e.__traceback__):
                print(f"  {f.filename}:{f.lineno} in {f.name}", file=sys.stderr)
        else:
            traceback.print_exc()
        code = 1
    if attempts:
        print(f"nexus.offline: {len(attempts)} blocked network attempt(s): {attempts[:5]}", file=sys.stderr)
        return BLOCKED_EXIT
    print(f"nexus.offline: no network attempt by {module} (Python-level guard; child processes not covered)",
          file=sys.stderr)
    return code


if __name__ == "__main__":
    # `python -m nexus.offline` runs this file as `__main__`. Run the guard from the importable module instead, so
    # that the NetworkBlocked it raises is the class that `from nexus.offline import NetworkBlocked` gives.
    from nexus.offline import main as canonical_main

    sys.exit(canonical_main(sys.argv[1:]))
