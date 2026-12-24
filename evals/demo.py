"""Fills a local server with invented data, to see the panel without a model: python evals/demo.py

Everything here is made up, including times and scores. It goes to the app `demo` and the datasets that start with it.
"""

from __future__ import annotations

import json
import os
import random
import time
import urllib.request

from spanbook import Client, Span
from spanbook.evals import Evaluator, execute
from spanbook.evals.model import Reply
from spanbook.evals.runs import Prompt, clean_items

URL = os.environ.get("SPANBOOK_URL", "http://127.0.0.1:8321")
rng = random.Random(3)
FACTS = [("Emberwisp", "a candle"), ("Moplight", "a mop"), ("Seedsort", "a tree"), ("Gridflare", "a grid")]


def post(path: str, body: dict) -> dict:
    headers = {"Content-Type": "application/json", "X-Spanbook": "1"}
    with urllib.request.urlopen(urllib.request.Request(URL + path, json.dumps(body).encode(), headers)) as r:
        return json.load(r)


def finish(span: Span, ms: float, status: str) -> None:
    ended = span._begin / 1e9 + ms / 1e3
    span.end(status, "TimeoutError: no answer" if status == "error" else None, ended)


def traces(n: int = 160) -> None:
    client = Client("demo", URL, key=os.environ.get("SPANBOOK_KEY"), version="0.1", capture=True)
    now = time.time_ns()
    for i in range(n):
        began, at = now - int(rng.random() ** 1.5 * 23 * 3600e9), 0.0
        name, thing = rng.choice(FACTS)
        fails = rng.random() < 0.06
        cut = not fails and rng.random() < 0.08
        root = client.start("voice turn", "trace", session=f"day-{i % 4}")
        parts = []
        for step, kind, ms in (
            ("transcribe", "stage", rng.gauss(210, 30)),
            ("search notes", "retrieval", rng.gauss(24, 6)),
            ("answer", "llm", rng.gauss(900, 260)),
            ("speak", "stage", rng.gauss(140, 20)),
        ):
            span, ms = client.start(step, kind, parent=root), max(5.0, ms)
            span.data["start_ns"], at = began + int(at * 1e6), at + ms
            parts.append((span, ms))
            if kind == "retrieval":
                span.set(input=f"What do you carry in {name}?", output=[{"source": f"{name}.md", "text": thing}])
            if kind == "llm":
                span.set(model="demo-model", provider="demo", ttft_ms=ms * 0.2)
                span.set(input=[{"role": "user", "content": f"What do you carry in {name}?"}])
                if fails:
                    break
                span.set(output={"content": f"You carry {thing}."})
                if not cut:
                    span.set(input_tokens=rng.randint(300, 900), output_tokens=rng.randint(8, 60))
        for span, ms in parts:
            bad = span.data["kind"] == "llm" and (fails or cut)
            span.end(
                ("error" if fails else "cut") if bad else "ok", "TimeoutError: no answer" if bad and fails else None
            )
            span.data["duration_ns"] = int(ms * 1e6)
        root.data["start_ns"] = began
        finish(root, at, "error" if fails else "cut" if cut else "ok")
    client.flush(20)
    client.close()


def runs() -> None:
    items = []
    for i in range(120):
        name, thing = FACTS[i % 4]
        items.append({"input": {"question": f"What do you carry in {name}? ({i})", "passage": f"You carry {thing}."}})
        items[-1] |= {"id": f"q{i:03}", "expected": {"answer": thing}}
    evaluators = [
        Evaluator("has_answer", "rule", {"checks": [{"contains": "{{answer}}"}]}),
        Evaluator("faithful", "judge", {"model": "demo-judge", "criterion": "faithful"}),
    ]

    def model(skill: float):
        def answer(messages, *_):
            question, right = messages[-1]["content"], rng.random() < skill
            thing = next(t for n, t in FACTS if n in question)
            return Reply(f"You carry {thing if right else 'a sword'}.", rng.gauss(700, 90), 200, 9)

        answer.name = "demo-model"
        return answer

    def judge(messages, *_):
        text = messages[-1]["content"]
        right = "a sword" not in text.split("Claim:")[1]
        said = right if rng.random() < 0.9 else not right
        return Reply(json.dumps({"reason": "invented for the demo", "pass": said}))

    for name, text, skill in (
        ("short", "{{question}}", 0.62),
        ("cited", "Cite: {{question}}", 0.86),
        ("polite", "Please: {{question}}", 0.64),
    ):
        run = execute(
            clean_items(items), Prompt(name, text), evaluators, model(skill), lambda _: judge, dataset="demo-questions"
        )
        print("run", post("/api/runs/import", run)["id"])


if __name__ == "__main__":
    price = {
        "model": "demo-model",
        "since": "2026-01-01",
        "input": 0.15,
        "output": 0.6,
        "source": "invented for the demo",
    }
    post("/api/prices", price)
    traces()
    runs()
    print(f"ready: {URL}")
