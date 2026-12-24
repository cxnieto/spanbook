"""Runs a prompt over a dataset and saves everything that can change the result in one JSON."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evalgate.suite import fill

from ..env import commit, machine
from .evaluators import Evaluator, sha
from .model import Model, ModelError

FORMAT = "spanbook.run/1"


class SuiteError(ValueError):
    pass


def clean_items(rows: list[dict]) -> list[dict]:
    """The one shape items have everywhere, so that equal datasets have equal hashes."""
    items, seen = [], set()
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not isinstance(row.get("input"), dict):
            raise SuiteError(f"item {n}: `input` has to be an object")
        if unknown := set(row) - {"id", "input", "expected", "tags", "group"}:
            raise SuiteError(f"item {n}: unknown field: {', '.join(sorted(unknown))}")
        key = str(row.get("id") or n)
        if key in seen:
            raise SuiteError(f"item {n}: repeated id {key!r}")
        seen.add(key)
        items.append(
            {
                "id": key,
                "input": row["input"],
                "expected": row.get("expected") or {},
                "tags": sorted(row.get("tags") or []),
                "group": row.get("group") or "",
            }
        )
    if not items:
        raise SuiteError("the dataset has no items")
    return items


def dataset_sha(items: list[dict]) -> str:
    return sha(sorted(items, key=lambda i: i["id"]))


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str
    system: str = ""
    temperature: float = 0.0
    max_tokens: int = 400

    def as_dict(self) -> dict:
        body = {"text": self.text, "system": self.system}
        body |= {"temperature": self.temperature, "max_tokens": self.max_tokens}
        return {"name": self.name, **body, "sha": sha(body)}

    def messages(self, values: dict) -> list[dict]:
        system = [{"role": "system", "content": self.system}] if self.system else []
        return [*system, {"role": "user", "content": fill(self.text, values)}]


@dataclass(frozen=True)
class Suite:
    name: str
    items: list[dict]
    prompt: Prompt
    evaluators: list[Evaluator]
    model: str
    repeat: int = 1
    prices: tuple[float, float] | None = None

    @classmethod
    def load(cls, path: str | Path, prompt: str | None = None, model: str | None = None) -> Suite:
        path = Path(path)
        try:
            data = tomllib.loads(path.read_text("utf-8"))
            prompts = data["prompts"]
            chosen = prompt or next(iter(prompts))
            spec = prompts[chosen]
            lines = (path.parent / data["dataset"]).read_text("utf-8").splitlines()
            return cls(
                name=data.get("name", path.stem),
                items=clean_items([json.loads(line) for line in lines if line.strip()]),
                prompt=Prompt(
                    chosen,
                    (path.parent / spec["file"]).read_text("utf-8").strip(),
                    spec.get("system", ""),
                    spec.get("temperature", 0.0),
                    spec.get("max_tokens", 400),
                ),
                evaluators=[Evaluator(n, **e) for n, e in data["evaluators"].items()],
                model=model or data["model"],
                repeat=data.get("repeat", 1),
                prices=tuple(data["prices"]) if "prices" in data else None,
            )
        except (KeyError, TypeError, tomllib.TOMLDecodeError, json.JSONDecodeError) as e:
            raise SuiteError(f"{path}: {type(e).__name__}: {e}") from e


def cost_pico(prices: tuple[float, float] | None, input_tokens: int | None, output_tokens: int | None) -> int | None:
    """In millionths of a millionth of a dollar. Prices are in dollars per million tokens. Unknown stays unknown."""
    if prices is None or input_tokens is None or output_tokens is None:
        return None
    return input_tokens * round(prices[0] * 1_000_000) + output_tokens * round(prices[1] * 1_000_000)


def without_thoughts(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def judge_model(evaluator: Evaluator, url: str, key: str = "") -> Model | None:
    return Model(evaluator.config["model"], url, key) if evaluator.kind == "judge" else None


def execute(
    items: list[dict],
    prompt: Prompt,
    evaluators: list[Evaluator],
    model: Callable[..., Any],
    judge: Callable[[Evaluator], Callable | None] = lambda _: None,
    *,
    repeat: int = 1,
    workers: int = 2,
    dataset: str = "dataset",
    prices: tuple[float, float] | None = None,
    done: Callable[[dict], None] = lambda _: None,
) -> dict:
    """A case whose model call fails keeps its error and has no scores."""
    if len({e.name for e in evaluators}) != len(evaluators):
        raise SuiteError("two evaluators have the same name")
    judges = {e.name: judge(e) for e in evaluators}

    def one(job: tuple[dict, int]) -> dict:
        item, sample = job
        output = {"item": item["id"], "sample": sample, "text": "", "error": None, "meta": {}, "scores": {}}
        try:
            reply = model(prompt.messages(item["input"]), prompt.temperature, prompt.max_tokens, sample)
        except ModelError as e:
            output |= {"error": str(e), "ms": None, "input_tokens": None, "output_tokens": None, "cost_pico": None}
        else:
            output |= {"text": without_thoughts(reply.text), "ms": round(reply.ms, 1)}
            output |= {"input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens}
            output["cost_pico"] = cost_pico(prices, reply.input_tokens, reply.output_tokens)
            for e in evaluators:
                score = e.score(item, output, judges[e.name])
                output["scores"][e.name] = {"value": score.value, "reason": score.reason}
        done(output)
        return output

    started = datetime.now(UTC).isoformat(timespec="seconds")
    with ThreadPoolExecutor(workers) as pool:
        outputs = list(pool.map(one, [(i, s) for i in items for s in range(repeat)]))
    return {
        "format": FORMAT,
        "dataset": {"name": dataset, "sha": dataset_sha(items)},
        "prompt": prompt.as_dict(),
        "model": getattr(model, "name", "function"),
        "repeat": repeat,
        "evaluators": [e.as_dict() for e in evaluators],
        "started": started,
        "commit": commit(),
        "machine": machine(),
        "items": items,
        "outputs": outputs,
    }


def rate(run: dict, evaluator: str) -> tuple[float | None, int, int]:
    """Mean score, cases with a score, and cases without one."""
    values = [(o["scores"].get(evaluator) or {}).get("value") for o in run["outputs"]]
    known = [v for v in values if v is not None]
    return (sum(known) / len(known) if known else None), len(known), len(values) - len(known)
