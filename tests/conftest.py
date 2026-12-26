"""A real local HTTP server stands in for the Fathom backend, so the SDK is tested over the wire."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fathom_sdk import FathomClient


class FakeBackend:
    def __init__(self):
        self.requests: list[tuple[str, dict]] = []
        self.reply = lambda path, body: 201  # tests override this to simulate failures
        self.keys: list[str | None] = []  # the Authorization header of every request
        self.answers: dict[str, list] = {}  # path ending -> bodies to answer with, in order
        backend = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # keep connections open, as the real backend does

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                backend.keys.append(self.headers["Authorization"])
                status = backend.reply(self.path, body)
                if status < 400:
                    backend.requests.append((self.path, body))
                queued = next((q for end, q in backend.answers.items() if self.path.endswith(end) and q), None)
                payload = json.dumps(queued.pop(0) if queued else {"id": body.get("id")}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/v1"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    @property
    def spans(self) -> list[dict]:
        return [s for path, body in self.requests if path.endswith("/spans/batch") for s in body["spans"]]

    def span(self, name: str) -> dict:
        (match,) = [s for s in self.spans if s["name"] == name]
        return match

    def posts_to(self, suffix: str) -> list[dict]:
        return [body for path, body in self.requests if path.endswith(suffix)]


@pytest.fixture
def backend():
    fake = FakeBackend()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def client(backend):
    client = FathomClient(endpoint=backend.url, flush_interval_s=0.02, retry_wait_s=0.01)
    yield client
    backend.reply = lambda path, body: 201
    client.shutdown()
