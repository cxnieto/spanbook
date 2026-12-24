"""Records spans in memory and sends them from a thread. The app never waits for the network and never sees an error."""

from __future__ import annotations

import atexit
import functools
import http.client
import inspect
import json
import logging
import os
import threading
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger("spanbook")
_current: ContextVar[Span | None] = ContextVar("spanbook_span", default=None)

KINDS = ("trace", "llm", "tool", "retrieval", "stage")
FIELDS = ("model", "provider", "input_tokens", "output_tokens", "cached_tokens", "ttft_ms", "prompt")
_ATOMS = (str, int, float, bool, type(None))


def freeze(value: Any, depth: int = 12) -> Any:
    """A copy that later changes to the original can't reach. Strings are shared, so long prompts cost nothing."""
    if isinstance(value, _ATOMS):
        return value
    if depth == 0:
        return str(value)
    if isinstance(value, dict):
        return {str(k): freeze(v, depth - 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset, deque)):
        return [freeze(v, depth - 1) for v in value]
    if callable(dump := getattr(value, "model_dump", None)):
        return freeze(dump(exclude_none=True), depth - 1)
    return str(value)


def current() -> Span | None:
    """The open span of this thread or task. Pass it to `attach` in a new thread, which starts without one."""
    return _current.get()


@contextmanager
def attach(span: Span | None):
    token = _current.set(span)
    try:
        yield span
    finally:
        _current.reset(token)


class Span:
    """Use it with `with`, or call `end` yourself when the work outlives the block, as streaming does."""

    __slots__ = ("client", "data", "_begin", "_token", "_done", "capture")

    def __init__(self, client: Client, name: str, kind: str, parent: Span | None, capture: bool | None, attrs: dict):
        now, began = time.perf_counter_ns(), attrs.pop("began", None)
        self._begin = now if began is None else int(began * 1e9)
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}, use one of {', '.join(KINDS)}")
        self.client = client
        self.capture = (parent.capture if parent else client.capture) if capture is None else capture
        self.data = {
            "trace_id": parent.data["trace_id"] if parent else os.urandom(16).hex(),
            "span_id": os.urandom(8).hex(),
            "parent_id": parent.data["span_id"] if parent else None,
            "name": name,
            "kind": kind,
            "status": "ok",
            "start_ns": time.time_ns() - (now - self._begin),
        }
        self._token, self._done = None, False
        self.set(**attrs)

    def set(self, **values: Any) -> Span:
        """Known fields go in their own column, `input` and `output` only if capture is on, the rest in attributes."""
        for key, value in values.items():
            if value is None:
                continue
            if key in ("input", "output"):
                if self.capture:
                    self.data[key] = freeze(value)
            elif key in FIELDS or key in ("status", "error", "session"):
                self.data[key] = freeze(value)
            else:
                self.data.setdefault("attrs", {})[key] = freeze(value)
        return self

    def first_token(self) -> None:
        self.data.setdefault("ttft_ms", self.elapsed_ms())

    def elapsed_ms(self) -> float:
        return (time.perf_counter_ns() - self._begin) / 1e6

    def end(
        self,
        status: str | None = None,
        error: BaseException | str | None = None,
        ended: float | None = None,
        **values: Any,
    ) -> None:
        """`ended` is a value of `time.perf_counter()`, for work that finished before now."""
        if self._done:
            return
        self._done = True
        self.data["duration_ns"] = max(0, (time.perf_counter_ns() if ended is None else int(ended * 1e9)) - self._begin)
        self.set(**values)
        if error is not None:
            self.data["error"] = f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else error
        self.data["status"] = status or ("error" if error is not None else self.data["status"])
        self.client._put(self.data)

    def __enter__(self) -> Span:
        self._token = _current.set(self)
        return self

    def __exit__(self, kind, error, _) -> None:
        if self._token is not None:
            _current.reset(self._token)
            self._token = None
        cut = kind is not None and issubclass(kind, (GeneratorExit, KeyboardInterrupt))
        self.end("cut" if cut else None, None if cut else error)


class Client:
    def __init__(
        self,
        app: str,
        url: str | None = None,
        key: str | None = None,
        version: str = "",
        commit: str = "",
        capture: bool = False,
        max_queue: int = 5000,
        batch: int = 200,
        every: float = 1.0,
        retries: int = 5,
        timeout: float = 5.0,
        enabled: bool = True,
    ):
        self.app, self.version, self.commit, self.capture = app, version, commit, capture
        self.url = (url or os.environ.get("SPANBOOK_URL", "http://127.0.0.1:8321")).rstrip("/")
        self.key = key or os.environ.get("SPANBOOK_KEY", "")
        self.batch, self.every, self.retries, self.timeout = batch, every, retries, timeout
        self.max_queue, self.enabled = max_queue, enabled
        self.dropped = self.sent = 0
        self._queue: deque[dict] = deque()
        self._wake, self._stop, self._idle = threading.Event(), threading.Event(), threading.Event()
        self._idle.set()
        self._thread: threading.Thread | None = None
        self._starting = threading.Lock()
        self._http: http.client.HTTPConnection | None = None
        self._unreported = 0
        atexit.register(self.close)

    def start(
        self, name: str, kind: str = "stage", parent: Span | None = None, capture: bool | None = None, **attrs
    ) -> Span:
        """A span that does not become the current one. Close it with `end`."""
        return Span(self, name, kind, parent or _current.get(), capture, attrs)

    def span(self, name: str, kind: str = "stage", **options) -> Span:
        return self.start(name, kind, **options)

    def trace(self, name: str, session: str | None = None, capture: bool | None = None, **attrs) -> Span:
        """A new trace, even inside another one. With `began=time.perf_counter()` a span can start in the past."""
        return Span(self, name, "trace", None, capture, {"session": session, **attrs})

    def observe(self, name: str | None = None, kind: str = "stage"):
        """Decorator. Records the arguments and the result if capture is on."""

        def wrap(fn):
            label = name or fn.__qualname__
            if inspect.iscoroutinefunction(fn):

                @functools.wraps(fn)
                async def run(*args, **kwargs):
                    with self.span(label, kind, input={"args": args, "kwargs": kwargs}) as span:
                        result = await fn(*args, **kwargs)
                        span.set(output=result)
                        return result
            else:

                @functools.wraps(fn)
                def run(*args, **kwargs):
                    with self.span(label, kind, input={"args": args, "kwargs": kwargs}) as span:
                        result = fn(*args, **kwargs)
                        span.set(output=result)
                        return result

            return run

        return wrap

    def _put(self, data: dict) -> None:
        if not self.enabled or self._stop.is_set():
            return
        if len(self._queue) >= self.max_queue:
            self.dropped += 1
            self._unreported += 1
            return
        self._queue.append(data)
        if self._thread is None:
            self._launch()
        if len(self._queue) >= self.batch and not self._wake.is_set():
            self._wake.set()

    def _launch(self) -> None:
        with self._starting:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="spanbook", daemon=True)
                self._thread.start()

    def _work(self) -> None:
        while not self._stop.is_set() or self._queue:
            if not self._stop.is_set() and len(self._queue) < self.batch:
                self._wake.wait(self.every)
            self._wake.clear()
            self._idle.clear()
            while self._queue:
                spans = [self._queue.popleft() for _ in range(min(self.batch, len(self._queue)))]
                self._deliver(spans)
            self._idle.set()

    def _deliver(self, spans: list[dict]) -> None:
        lost = self._unreported
        body = {"app": self.app, "version": self.version, "commit": self.commit, "dropped": lost, "spans": spans}
        try:
            data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8", "replace")
        except Exception:
            log.warning("could not encode %d spans", len(spans), exc_info=True)
            self._lose(len(spans))
            return
        for attempt in range(self.retries + 1):
            status = self._post(data)
            if status == 200:
                self.sent += len(spans)
                self._unreported -= lost
                return
            if status in (400, 401, 403, 404, 413, 422) or self._stop.is_set() or attempt == self.retries:
                break
            self._stop.wait(min(30.0, 0.5 * 2**attempt))
        log.debug("lost %d spans, last status %s", len(spans), status)
        self._lose(len(spans))

    def _lose(self, n: int) -> None:
        self.dropped += n
        self._unreported += n

    def _post(self, data: bytes) -> int:
        """Reuses the connection. Returns 0 if there was no answer."""
        try:
            if self._http is None:
                where = urlsplit(self.url)
                kind = http.client.HTTPSConnection if where.scheme == "https" else http.client.HTTPConnection
                self._http = kind(where.hostname, where.port, timeout=self.timeout)
            headers = {"Content-Type": "application/json"}
            if self.key:
                headers["Authorization"] = f"Bearer {self.key}"
            self._http.request("POST", urlsplit(self.url).path + "/v1/spans", data, headers)
            response = self._http.getresponse()
            response.read()
            return response.status
        except (OSError, http.client.HTTPException):
            if self._http:
                self._http.close()
            self._http = None
            return 0

    def flush(self, timeout: float = 5.0) -> bool:
        """Waits until everything recorded so far was sent or lost."""
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            if not self._queue and self._idle.is_set():
                return True
            self._wake.set()
            time.sleep(0.005)
        return False

    def close(self, timeout: float = 2.0) -> None:
        """Sends what is left, for at most `timeout` seconds. Runs by itself when the program ends."""
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout)
        atexit.unregister(self.close)
