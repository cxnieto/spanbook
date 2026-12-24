"""Checks a server that is running, with the real SDK: python scripts/smoke.py [--ollama]

It needs only Python. `--ollama` also checks that the worker, inside Docker, reaches the Ollama of this computer.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "sdk" / "src"))
from spanbook import Client  # noqa: E402

URL = os.environ.get("SPANBOOK_URL", "http://127.0.0.1:8321")
ASK = "import os,urllib.request as u; print(u.urlopen(os.environ['SPANBOOK_LLM_URL'] + '/models', timeout=5).status)"


def get(path: str):
    with urllib.request.urlopen(URL + path, timeout=10) as r:
        body = r.read().decode()
    return json.loads(body) if path.startswith("/api") else body


def main() -> int:
    try:
        assert get("/api/health")["ok"]
    except OSError as e:
        print(f"NOT ok: nothing answers at {URL} ({e}).\nIs Docker running? Start spanbook with: docker compose up -d")
        return 1
    assert "<title>spanbook</title>" in get("/")
    client = Client("smoke", URL, version=str(time.time_ns()), capture=True)
    with client.trace("smoke test") as root:
        client.start("ask", "llm", model="none", provider="none", input="ñandú 😀").end(output="ok")
    assert client.flush(15) and client.dropped == 0, "the spans did not arrive"
    spans = get(f"/api/traces/{root.data['trace_id']}")["spans"]
    assert [s["name"] for s in spans] == ["smoke test", "ask"] and spans[1]["input"] == "ñandú 😀"
    print("ok: server, database, panel and SDK")
    if "--ollama" in sys.argv:
        done = subprocess.run(["docker", "compose", "exec", "-T", "worker", "python", "-c", ASK], capture_output=True)
        if done.stdout.strip() != b"200":
            print("NOT ok: the worker can't reach Ollama. Is it running?\n" + done.stderr.decode()[-300:])
            return 1
        print("ok: the worker reaches Ollama")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
