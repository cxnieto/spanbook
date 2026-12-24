"""One call to any server with the chat format of OpenAI: Ollama, llm-relay, llama.cpp, Groq and others."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

RETRY = (408, 429, 500, 502, 503, 504)


class ModelError(RuntimeError):
    pass


@dataclass(frozen=True)
class Reply:
    text: str
    ms: float = 0.0
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class Model:
    name: str
    url: str = "http://localhost:11434/v1"
    key: str = ""
    timeout: float = 180
    retries: int = 2

    def __call__(self, messages: list[dict], temperature: float = 0, max_tokens: int = 400, seed: int = 0) -> Reply:
        body = {"model": self.name, "messages": messages, "temperature": temperature}
        body |= {"max_tokens": max_tokens, "seed": seed}
        headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {self.key}"} if self.key else {})
        request = urllib.request.Request(f"{self.url.rstrip('/')}/chat/completions", json.dumps(body).encode(), headers)
        for attempt in range(self.retries + 1):
            start = time.perf_counter()
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.load(response)
                usage = data.get("usage") or {}
                text = data["choices"][0]["message"].get("content") or ""
                ms = (time.perf_counter() - start) * 1000
                return Reply(text, ms, usage.get("prompt_tokens"), usage.get("completion_tokens"))
            except urllib.error.HTTPError as e:
                if e.code not in RETRY or attempt == self.retries:
                    raise ModelError(f"{self.url}: HTTP {e.code} {e.read()[:200].decode(errors='replace')}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt == self.retries:
                    raise ModelError(f"no answer from {self.url}: {e}") from e
            except (KeyError, IndexError, ValueError, AttributeError) as e:
                raise ModelError(f"{self.url}: that is not a chat answer") from e
            time.sleep(2**attempt)
        raise AssertionError("unreachable")
