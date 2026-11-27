"""Shell snippets and a local HTTP server for the ch12 hook tests (real processes)."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mycoder.tools.bash import IS_WINDOWS


def ps_str(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def sh_str(text: str) -> str:
    return "'" + text.replace("'", "'\"'\"'") + "'"


def save_stdin(path) -> str:
    """Write stdin (the payload JSON) to ``path`` unchanged."""
    if IS_WINDOWS:
        return f"[IO.File]::WriteAllText({ps_str(str(path))}, [Console]::In.ReadToEnd())"
    return f"cat > {sh_str(str(path))}"


def block(reason: str) -> str:
    """Print ``reason`` to stderr and exit 2."""
    if IS_WINDOWS:
        return f"[Console]::Error.WriteLine({ps_str(reason)}); exit 2"
    return f"echo {sh_str(reason)} >&2; exit 2"


def touch(path) -> str:
    if IS_WINDOWS:
        return f"[IO.File]::WriteAllText({ps_str(str(path))}, 'x')"
    return f"echo x > {sh_str(str(path))}"


def sleep_then_touch(seconds: float, path) -> str:
    if IS_WINDOWS:
        return f"Start-Sleep -Milliseconds {int(seconds * 1000)}; " + touch(path)
    return f"sleep {seconds}; " + touch(path)


def exit_code(code: int) -> str:
    return f"exit {code}"


class Recorder(BaseHTTPRequestHandler):
    server: HookServer

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8") if length else ""
        self.server.requests.append((self.command, self.path, dict(self.headers), body))
        if self.path.startswith("/slow"):
            time.sleep(2)
        status, reply = 200, b"{}"
        if self.path.startswith("/block"):
            reply = json.dumps({"decision": "block", "reason": "network policy"}).encode()
        elif self.path.startswith("/check"):  # block bash only
            data = json.loads(body or "{}")
            if data.get("tool_name") == "bash":
                reply = json.dumps({"decision": "block", "reason": "network policy"}).encode()
        elif self.path.startswith("/500"):
            status = 500
        elif self.path.startswith("/text"):
            reply = b"not json"
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    do_POST = do_GET = do_PUT = _handle

    def log_message(self, *args) -> None:  # keep test output clean
        pass


class HookServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Recorder)
        self.requests: list[tuple[str, str, dict, str]] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def __enter__(self) -> HookServer:
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.shutdown()
        self.server_close()
