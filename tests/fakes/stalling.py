"""A stalled upstream: the connection is accepted and nothing is sent back.

The other fakes answer -- 401, 404, a redirect, an error status -- so a client
that meets an upstream with no answer at all had no fake to meet. This one
models exactly that failure: the socket is open, the request has arrived, and
no status line ever follows. A client can then be observed against a real read
timeout instead of against its own configuration.

Standard library only, so any test package can import it through ``sys.path``.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class StallingServer:
    """An HTTP server that accepts every request and never answers it.

    Every request line is recorded in ``requests`` and its handler then waits
    on an event, so the caller sees a connected socket that stays silent. The
    handler writes no status line, no header and no body: only a read timeout
    (or its own bound) can end the call, never a refused connection and never
    an error status.
    """

    def __init__(self) -> None:
        self.requests: list[str] = []
        self._release = threading.Event()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> "StallingServer":
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                owner._stall(self)

            do_POST = do_PUT = do_DELETE = do_GET

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # A stalled handler outlives its client; the test must not wait for it.
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        self._thread.start()
        return self

    def _stall(self, handler) -> None:
        self.requests.append(handler.path)
        self._release.wait(30.0)

    @property
    def base_url(self) -> str:
        assert self._httpd is not None, "the server is not running"
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def stop(self) -> None:
        self._release.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> "StallingServer":
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.stop()
