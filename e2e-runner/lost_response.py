"""Pass requests to the API and lose chosen answers on the way back.

A CI job whose upload was accepted, but whose response never arrived, is the
case an upload receipt exists for: the job cannot tell an accepted upload from
a lost one. This stands between a client and the API for the length of a
``with`` block. Every request is sent on unchanged. An answer the caller chose
to lose is kept here and the client's connection is closed without a byte;
every other answer is passed back as the API gave it.
"""

from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading

import httpx

# Headers that describe one connection, not the message. The request body is sent on
# as the client encoded it; an answer's body is passed back decoded, so its encoding
# header goes too.
ONE_CONNECTION = {"connection", "content-length", "host", "keep-alive", "transfer-encoding"}
DECODED_HERE = {"content-encoding"}


@dataclass(frozen=True)
class Answer:
    """What the API answered to one forwarded request."""

    method: str
    path: str
    status: int
    headers: dict
    body: bytes

    def receipt(self):
        """The upload the API reserved for this request: (task id, run id), or (None, None).

        An accepted upload names both in its body. An upload whose queue write
        could not be confirmed names them in headers.
        """
        if self.status == 202:
            try:
                named = json.loads(self.body)
            except ValueError:
                return None, None
            return named.get("task_id"), named.get("run_id")
        if self.status == 503:
            return self.headers.get("x-upload-task-id"), self.headers.get("x-upload-run-id")
        return None, None


def upload_with_a_receipt(answer):
    """An answer to a file upload that names the upload the API reserved."""
    return (
        answer.method == "POST"
        and answer.path.rstrip("/").endswith("/ingest/file")
        and all(answer.receipt())
    )


class LostResponse:
    """A local address that forwards to ``upstream`` and loses the answers ``lose`` picks."""

    def __init__(self, upstream, lose=upload_with_a_receipt, timeout=45, transport=None):
        self.upstream = upstream.rstrip("/")
        self.lose = lose
        self.timeout = timeout
        # The transport that reaches the API. It must not send a request twice.
        self.transport = transport
        self.lost = []       # answers the client never received
        self.passed = []     # (method, path, status) of answers passed back
        self.failures = []   # error type names of requests the API never answered
        self._server = None
        self._thread = None
        self._client = None

    @property
    def url(self):
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self):
        owner = self
        self._client = httpx.Client(timeout=self.timeout, transport=self.transport)

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):  # the runner's output holds no request lines
                return

            def _body(self):
                if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
                    parts = []
                    while True:
                        size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                        if size == 0:
                            while self.rfile.readline().strip():
                                pass
                            return b"".join(parts)
                        parts.append(self.rfile.read(size))
                        self.rfile.readline()
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def _drop(self):
                # No status line, no headers: the client sees the connection end.
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    # The client has already gone. Nothing is left to shut down, and
                    # the connection is closed either way.
                    pass

            def _forward(self):
                try:
                    reply = owner._client.request(
                        self.command,
                        owner.upstream + self.path,
                        headers=[
                            (name, value) for name, value in self.headers.items()
                            if name.lower() not in ONE_CONNECTION
                        ],
                        content=self._body(),
                    )
                except Exception as error:  # noqa: BLE001 - reported by type; the client is dropped
                    owner.failures.append(type(error).__name__)
                    self._drop()
                    return
                answer = Answer(
                    self.command, self.path.split("?")[0], reply.status_code,
                    {name.lower(): value for name, value in reply.headers.items()}, reply.content,
                )
                if owner.lose(answer):
                    owner.lost.append(answer)
                    self._drop()
                    return
                owner.passed.append((answer.method, answer.path, answer.status))
                self.send_response(answer.status)
                for name, value in reply.headers.items():
                    if name.lower() not in ONE_CONNECTION | DECODED_HERE:
                        self.send_header(name, value)
                self.send_header("Content-Length", str(len(answer.body)))
                self.end_headers()
                self.wfile.write(answer.body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _forward

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)
        self._client.close()
