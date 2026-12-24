"""What the SDK costs the app. The same call with and without it, in turns, so both see the same noise."""

from __future__ import annotations

import gc
import json
import platform
import threading
import time
import tracemalloc
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .core import Client
from .env import commit, machine
from .wrap import wrap_ollama

SIZES = (("1 KB", 1), ("32 KB", 8), ("256 KB", 64))


class _Ollama:
    """Answers at once, so what is left is the cost of recording."""

    def __init__(self, reply: dict):
        self.reply = reply

    def chat(self, **_):
        return self.reply


def _serve(delay: float) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(delay)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _at(values: list[int], q: float) -> float:
    return values[min(len(values) - 1, int(q * len(values)))] / 1000


def measure(calls: int, messages: list[dict], url: str, pause: float = 0.001) -> dict:
    """Times each call. The pause between calls lets the sending thread work, as in a real app."""
    reply = {"message": {"role": "assistant", "content": "ok"}, "prompt_eval_count": 9, "eval_count": 1, "done": True}
    plain = _Ollama(reply)
    client = Client("bench", url, capture=True, retries=0, timeout=2)
    traced = wrap_ollama(plain, client)
    clock, off, on = time.perf_counter_ns, [], []
    began = clock()
    for i in range(calls):
        for target, times in ((plain, off), (traced, on)) if i % 2 else ((traced, on), (plain, off)):
            start = clock()
            target.chat(model="m", messages=messages)
            times.append(clock() - start)
        if pause and i % 10 == 0:
            time.sleep(pause)
    rate = calls / ((clock() - began) / 1e9)
    start = clock()
    client.close(timeout=5)
    closing = (clock() - start) / 1e6
    off.sort(), on.sort()
    base = _at(off, 0.5)
    added = {name: _at(on, q) - base for name, q in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99))}
    return added | {"calls": calls, "undelivered": calls - client.sent, "close_ms": closing, "rate": rate}


def memory_per_span(messages: list[dict]) -> float:
    """Bytes that a span waiting to be sent holds, besides the text, which belongs to the app."""
    client = Client("bench", capture=True, max_queue=10**6)
    client._thread = threading.current_thread()
    client.batch = 10**6
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    for _ in range(1000):
        client.start("chat", "llm", model="m", input=messages).end(output="ok")
    used = (tracemalloc.get_traced_memory()[0] - before) / 1000
    tracemalloc.stop()
    client._queue.clear()
    client._thread = None
    return used


def main(ns) -> int:
    gc.collect()
    rows = []
    for state, delay in (("on", 0.0), ("slow, 500 ms", 0.5), ("off", None)):
        server, url = _serve(delay) if delay is not None else (None, "http://127.0.0.1:9")
        for size, turns in SIZES if state == "on" else SIZES[1:2]:
            each = int(size.split()[0]) * 1024 // turns
            messages = [{"role": "user", "content": "x" * each} for _ in range(turns)]
            rows.append({"server": state, "input": size} | measure(ns.calls, messages, url))
        if server:
            server.shutdown()
    memory = memory_per_span([{"role": "user", "content": "x" * 4096} for _ in range(8)])

    print(f"{platform.python_implementation()} {platform.python_version()}, {machine()}, commit {commit() or '?'}\n")
    print("| Server | Input | Calls per second | p50 | p95 | p99 | Not delivered | Closing |")
    print("|---|---|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        print(
            f"| {r['server']} | {r['input']} | {r['rate']:,.0f} | {r['p50']:.1f} µs | {r['p95']:.1f} µs | "
            f"{r['p99']:.1f} µs | {r['undelivered'] / r['calls']:.0%} | {r['close_ms']:.0f} ms |"
        )
    print("\nTime added to each call. At this rate the queue of 5,000 can fill up, and the rest is lost.")
    print(f"A span waiting to be sent holds {memory / 1024:.1f} KB besides its text.")
    if ns.json:
        body = {"python": platform.python_version(), "machine": machine(), "commit": commit()}
        body |= {"memory_per_span_bytes": memory, "rows": rows}
        Path(ns.json).write_text(json.dumps(body, indent=1) + "\n", "utf-8", newline="\n")
    return 0
