"""pytest plugin: refuse every non-loopback socket connection and DNS lookup (simulated offline)."""

import socket

_LOCAL = ("127.0.0.1", "::1", "localhost")
_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_getaddrinfo = socket.getaddrinfo
BLOCKED = []


def _check(address):
    host = address[0] if isinstance(address, tuple) else address
    if isinstance(host, str) and host not in _LOCAL:
        BLOCKED.append(host)
        raise OSError(f"offline: blocked connection to {host}")


def connect(self, address):
    _check(address)
    return _connect(self, address)


def connect_ex(self, address):
    _check(address)
    return _connect_ex(self, address)


def getaddrinfo(host, *args, **kwargs):
    if host not in _LOCAL and host is not None:
        BLOCKED.append(host)
        raise socket.gaierror(f"offline: blocked DNS lookup of {host}")
    return _getaddrinfo(host, *args, **kwargs)


socket.socket.connect = connect
socket.socket.connect_ex = connect_ex
socket.getaddrinfo = getaddrinfo


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"offline plugin: blocked {len(BLOCKED)} external attempt(s)")
