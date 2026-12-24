"""How fast a running server stores spans, and how fast the panel answers with them: python evals/load.py [traces]

Adds invented traces of five spans, with 2 KB of text in each model call. Use a database that you can throw away.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

URL = os.environ.get("SPANBOOK_URL", "http://127.0.0.1:8321")


def ask(path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body else None
    with urllib.request.urlopen(urllib.request.Request(URL + path, data, {"Content-Type": "application/json"})) as r:
        return json.load(r)


def batch(size: int) -> dict:
    spans, now = [], time.time_ns()
    for _ in range(size):
        trace, root = os.urandom(16).hex(), os.urandom(8).hex()
        base = {"trace_id": trace, "status": "ok", "start_ns": now - int.from_bytes(os.urandom(6)) % 86_400_000_000_000}
        spans.append(base | {"span_id": root, "name": "turn", "kind": "trace", "duration_ns": 10**9})
        for i, kind in enumerate(("stage", "retrieval", "llm", "stage")):
            span = base | {"span_id": os.urandom(8).hex(), "parent_id": root, "name": f"step {i}", "kind": kind}
            span |= {"duration_ns": int.from_bytes(os.urandom(4))}
            if kind == "llm":
                span |= {"model": "m", "provider": "ollama", "input_tokens": 500, "output_tokens": 40}
                span |= {"input": "x" * 2000, "output": "y" * 200}
            spans.append(span)
    return {"app": "load", "spans": spans}


def main() -> int:
    traces, step = int(sys.argv[1]) if len(sys.argv) > 1 else 20_000, 40
    spent = 0.0
    for _ in range(traces // step):
        body = batch(step)
        start = time.perf_counter()
        assert ask("/v1/spans", body)["stored"] == step * 5
        spent += time.perf_counter() - start
    print(f"{traces * 5:,} spans stored, {traces * 5 / spent:,.0f} per second, one batch at a time")
    for name, path in (("overview", "/api/overview?hours=24"), ("list of traces", "/api/traces")):
        times = []
        for _ in range(20):
            start = time.perf_counter()
            ask(path)
            times.append((time.perf_counter() - start) * 1000)
        print(f"{name}: {sorted(times)[10]:.0f} ms, half of the times")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
