"""Delivers runs and spans to the Fathom backend without slowing the traced program.

Everything goes into one ordered queue that a background thread sends in batches.
If the backend is down the queue is kept and sent later. Tracing never raises
into the program being traced.

    client = FathomClient(endpoint="http://localhost:8000/api/v1")

    with client.run("nightly report"):
        my_agent()

    client.shutdown()  # sends whatever is left
"""

import atexit
import logging
import os
import threading
from collections import deque
from contextlib import contextmanager
from contextvars import Context
from uuid import UUID, uuid4

import httpx

from fathom_sdk.context import current_run_id
from fathom_sdk.serialize import to_jsonable
from fathom_sdk.types import SpanData

logger = logging.getLogger("fathom_sdk")

# The backend understood the request and will never accept it. Anything else is worth retrying.
_REJECTED = {400, 404, 405, 409, 413, 422}


class FathomClient:
    """Buffers trace data and ships it to a Fathom backend.

    Args:
        endpoint: Base URL of the Fathom API.
        flush_interval_s: How often the background thread sends.
        max_batch_size: Most spans in one request (the backend accepts up to 100).
        max_retries: Attempts made by `flush` and `shutdown` before giving up.
        retry_wait_s: First wait between those attempts; doubles each time.
        max_buffer: Most items kept while the backend is down. The oldest go first.
        api_key: The server's access key, if it has one. Read from FATHOM_API_KEY when left out.
        enabled: False sends nothing, for recording and replaying without a backend.
    """

    def __init__(
        self,
        endpoint: str = "http://localhost:8000/api/v1",
        flush_interval_s: float = 1.0,
        max_batch_size: int = 100,
        max_retries: int = 3,
        retry_wait_s: float = 0.1,
        max_buffer: int = 10_000,
        enabled: bool = True,
        api_key: str | None = None,
    ):
        self.endpoint = endpoint.rstrip("/")
        self.flush_interval_s = flush_interval_s
        self.max_batch_size = max_batch_size
        self.max_retries = max_retries
        self.retry_wait_s = retry_wait_s
        self.max_buffer = max_buffer
        self.enabled = enabled

        self._queue: deque[tuple[str, dict]] = deque()  # (path, body); spans have path SPANS
        self._send_lock = threading.Lock()
        self._start_lock = threading.Lock()
        self._flush_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        api_key = api_key or os.environ.get("FATHOM_API_KEY")
        self._http_client = httpx.Client(
            timeout=10.0, headers={"Authorization": f"Bearer {api_key}"} if api_key else None
        )
        self._current_run_id: UUID | None = None
        self._dropped = 0
        self._key_refused = False

    _SPANS = "/traces/spans/batch"

    def __deepcopy__(self, memo):
        return self  # one queue, whatever copies of an agent there are

    # ── Lifecycle ──

    def start(self):
        """Start sending in the background. Happens by itself when the first item is queued."""
        with self._start_lock:
            if self._running:
                return
            self._stop_event = threading.Event()
            thread = threading.Thread(target=self._flush_loop, args=(self._stop_event,), name="fathom-flush", daemon=True)
            Context().run(thread.start)  # outside the agent's run, whose threads are counted
            self._flush_thread = thread
            atexit.register(self.shutdown)

    def shutdown(self):
        """Send everything still in the queue and stop the background thread."""
        atexit.unregister(self.shutdown)
        self._stop_event.set()
        if self._running:
            self._flush_thread.join(timeout=5.0)
        self.flush()

    @property
    def _running(self) -> bool:
        return self._flush_thread is not None and self._flush_thread.is_alive()

    # ── Runs ──

    @property
    def current_run_id(self) -> UUID | None:
        """The run opened with `create_run`, if any."""
        return self._current_run_id

    def create_run(self, name: str, metadata: dict | None = None) -> UUID:
        """Open a run and make it the default for traced calls. Close it with `finish_run`."""
        self._current_run_id = self._open_run(name, metadata)
        return self._current_run_id

    def finish_run(self, run_id: UUID, status: str = "completed"):
        """Mark a run as completed or failed."""
        self.post(f"/traces/runs/{run_id}/finish", {"status": status})
        if self._current_run_id == run_id:
            self._current_run_id = None

    @contextmanager
    def run(self, name: str, metadata: dict | None = None):
        """Group everything traced inside the block into one run."""
        run_id = self._open_run(name, metadata)
        token = current_run_id.set(run_id)
        status = "failed"
        try:
            yield run_id
            status = "completed"
        finally:
            current_run_id.reset(token)
            self.finish_run(run_id, status)

    def _open_run(self, name: str, metadata: dict | None = None) -> UUID:
        run_id = uuid4()
        self.post("/traces/runs", {"id": str(run_id), "name": name[:255], "metadata": to_jsonable(metadata or {})})
        return run_id

    # ── Delivery ──

    def buffer_span(self, span: SpanData):
        """Queue one span."""
        self.post(self._SPANS, span.to_dict())

    def flush(self) -> bool:
        """Send the whole queue now. Returns False if the backend could not be reached."""
        for attempt in range(self.max_retries):
            if self._drain():
                return True
            if attempt + 1 < self.max_retries:
                threading.Event().wait(self.retry_wait_s * 2**attempt)
        logger.error("Fathom backend unreachable at %s: %d items not sent", self.endpoint, len(self._queue))
        return False

    def request(self, path: str, body: dict) -> dict:
        """Post now and return the answer. Raises if the backend cannot be reached or refuses."""
        response = self._http_client.post(self.endpoint + path, json=body)
        response.raise_for_status()
        return response.json()

    def post(self, path: str, body: dict):
        """Queue one item, sent after everything queued before it."""
        if not self.enabled:
            return
        self._queue.append((path, body))
        while len(self._queue) > self.max_buffer:
            self._queue.popleft()
            self._dropped += 1
            if self._dropped == 1 or self._dropped % 1000 == 0:
                logger.warning("Fathom buffer is full: %d items dropped so far", self._dropped)
        if not self._running:
            try:
                self.start()
            except RuntimeError:  # the interpreter is exiting; the exit handler sends what is queued
                pass

    def _flush_loop(self, stop: threading.Event):
        while not stop.wait(self.flush_interval_s):
            self._drain()

    def _drain(self) -> bool:
        """Send queued items in order. Stops at the first one the backend cannot take right now."""
        with self._send_lock:
            while self._queue:
                path, bodies = self._next_request()
                try:
                    delivered = self._send(path, bodies)
                except Exception as error:  # tracing must never break the traced program
                    logger.warning("Fathom could not send trace data: %s", error)
                    delivered = False
                if not delivered:
                    self._queue.extendleft((path, body) for body in reversed(bodies))
                    return False
            return True

    def _next_request(self) -> tuple[str, list[dict]]:
        path, body = self._queue.popleft()
        bodies = [body]
        while path == self._SPANS and len(bodies) < self.max_batch_size and self._queue and self._queue[0][0] == path:
            bodies.append(self._queue.popleft()[1])
        return path, bodies

    def _send(self, path: str, bodies: list[dict]) -> bool:
        payload = {"spans": bodies} if path == self._SPANS else bodies[0]
        status = self._http_client.post(self.endpoint + path, json=payload).status_code
        if status < 400:
            return True
        if status == 401 and not self._key_refused:
            self._key_refused = True
            logger.error("Fathom backend needs an access key: set FATHOM_API_KEY or pass api_key")
        if status not in _REJECTED:
            return False
        if len(bodies) > 1:  # one bad span must not take the good ones with it
            half = len(bodies) // 2
            return self._send(path, bodies[:half]) and self._send(path, bodies[half:])
        logger.error("Fathom backend rejected %s with HTTP %d; item dropped", path, status)
        return True
