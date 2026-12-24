"""Makes the claims that a person labels and the judges score.

    python evals/faithfulness/build.py answers --cited-rag ../cited-rag --model qwen2.5:7b --out answers/a.json
    python evals/faithfulness/build.py claims --cited-rag ../cited-rag --answers answers --out data

A claim is one sentence of an answer, next to the passages it cites, or next to all the ones the model was given if it
cites none. The answers come from cited-rag, before its own
checks remove the sentences it does not trust, so that there are bad ones too.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

from spanbook.evals import Evaluator, execute
from spanbook.evals.model import Model, ModelError, Reply
from spanbook.evals.runs import Prompt, clean_items

SIZE = 300
CITED_RAG = "ce58ed3"


def save(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", "utf-8", newline="\n")


def index_of(root: Path):
    from cited_rag.embed import E5
    from cited_rag.index import Index

    index = Index(":memory:", E5())
    index.update(root / "evals" / "corpus")
    return index


def answers(root: Path, model: Model, out: Path) -> None:
    from cited_rag.answer import build_messages

    index = index_of(root)
    questions = json.loads((root / "evals" / "questions.json").read_text("utf-8"))
    rows = []
    for i, q in enumerate(questions):
        hits = index.search(q["question"])
        reply = model(build_messages(q["question"], hits), 0, 300, 0)
        passages = [h.chunk.indexed for h in hits]
        rows.append({"group": f"q{i:02}", "question": q["question"], "passages": passages, "reply": reply.text})
        print(f"{i + 1}/{len(questions)} {reply.ms / 1000:.0f} s", flush=True)
    save(out, {"model": model.name, "rows": rows})


def external(name: str) -> Evaluator:
    return Evaluator(name, "external", {"source": "github.com/cxnieto/cited-rag", "commit": CITED_RAG})


def as_run(name: str, claims: list[dict], results: list[tuple[bool, str]]) -> dict:
    """A run whose outputs were written before. cited-rag's check goes with them, as the score to beat."""
    items = clean_items([{k: c[k] for k in ("id", "input", "group", "expected", "tags")} for c in claims])
    run = execute(items, Prompt("claims", "{{question}}"), [], lambda *_: Reply(""), dataset=name)
    check = external("cited_rag_check")
    run["evaluators"], run["model"] = [check.as_dict()], "several"
    for output, claim, (good, why) in zip(run["outputs"], claims, results, strict=True):
        output |= {"text": claim["text"], "ms": None}
        output["scores"] = {check.name: {"value": float(good), "reason": why}}
    return run


def tidy(sentence: str) -> str:
    """The sentence without its citations and without the punctuation they leave behind."""
    text = " ".join(re.sub(r"\[\d+\]", "", sentence).split())
    return re.sub(r"(?:\s*[,;:])*\s*([.!?])$", r"\1", re.sub(r"\s+([.,;:!?])", r"\1", text)).strip()


def whole(text: str) -> bool:
    """Leaves out pieces that nobody could judge, such as the end of a command cut at its dot."""
    return len(re.findall(r"\w+", text)) >= 3 and text.count("`") % 2 == 0 and text[0] not in "-)]}"


def claims(root: Path, folder: Path, out: Path) -> None:
    from cited_rag.answer import Sentence, check, parse
    from cited_rag.index import Hit

    index = index_of(root)
    by_text = {c.indexed: c for c in index.chunks}
    found, uncited, broken, seen = {}, 0, 0, set()
    for file in sorted(folder.rglob("*.json")):
        data = json.loads(file.read_text("utf-8"))
        for row in data["rows"]:
            if "NOT_FOUND" in row["reply"]:
                continue
            hits = [Hit(by_text[p], 1, 1) for p in row["passages"]]
            for sentence in parse(row["reply"]):
                cited = [n for n in sentence.citations if 1 <= n <= len(hits)]
                uncited += not cited
                cited = cited or list(range(1, len(hits) + 1))
                text, passage = tidy(sentence.text), "\n\n".join(row["passages"][n - 1] for n in cited)
                if not text or not whole(text):
                    broken += 1
                elif (row["group"], text) not in seen:
                    seen.add((row["group"], text))
                    problem = check(Sentence(sentence.text, tuple(cited)), hits, index)
                    claim = {"text": text, "group": row["group"], "expected": {}, "tags": [data["model"]]}
                    claim["input"] = {"passage": passage, "question": row["question"]}
                    found.setdefault(data["model"], []).append((claim, (problem is None, problem or "")))
    rng = random.Random(0)
    for group in found.values():
        rng.shuffle(group)
    chosen, turn = [], 0
    while len(chosen) < SIZE and any(found.values()):
        group = found[sorted(found)[turn % len(found)]]
        chosen += [group.pop()] if group else []
        turn += 1
    rng.shuffle(chosen)
    for i, (claim, _) in enumerate(chosen):
        claim["id"] = f"c{i:03}"
    save(out / "claims.json", as_run("faithfulness", [c for c, _ in chosen], [r for _, r in chosen]))
    print(f"{len(chosen)} claims, {broken} broken pieces left out, {uncited} sentences had no citation")

    known, results = [], []
    for i, c in enumerate(json.loads((root / "evals" / "claims.json").read_text("utf-8"))):
        source = (root / "evals" / "corpus" / c["file"]).read_text("utf-8").splitlines()
        chunk = next(
            x for x in index.chunks if x.path == c["file"] and c["passage"] in "\n".join(source[x.start - 1 : x.end])
        )
        problem = check(Sentence(f"{c['claim']} [1]", (1,)), [Hit(chunk, 1, 1)], index)
        item = {"id": f"k{i:02}", "group": c["passage"], "tags": [c["change"] or "true"], "text": c["claim"]}
        known.append(item | {"input": {"passage": chunk.indexed, "question": ""}, "expected": {"pass": c["true"]}})
        results.append((problem is None, problem or ""))
    save(out / "known.json", as_run("faithfulness-known", known, results))


def judge(files: list[Path], name: str, url: str, out: Path) -> None:
    evaluator = Evaluator("judge_" + name.replace(":", "_"), "judge", {"model": name, "criterion": "faithful"})
    model = Model(name, url, timeout=600)
    result = {"evaluator": evaluator.as_dict(), "scores": {}}
    for file in files:
        run = json.loads(file.read_text("utf-8"))
        items, scores = {i["id"]: i for i in run["items"]}, {}
        for n, o in enumerate(run["outputs"], 1):
            score = evaluator.score(items[o["item"]], o, model)
            scores[o["item"]] = {"value": score.value, "reason": score.reason}
            print(f"{file.stem} {n}/{len(run['outputs'])} {score.value}", flush=True)
        result["scores"][file.name] = scores
    save(out, result)


def merge(data: Path, folder: Path) -> None:
    for name in ("claims.json", "known.json"):
        run = json.loads((data / name).read_text("utf-8"))
        for file in sorted(folder.rglob("*.json")):
            one = json.loads(file.read_text("utf-8"))
            run["evaluators"] = [e for e in run["evaluators"] if e["name"] != one["evaluator"]["name"]]
            run["evaluators"].append(one["evaluator"])
            for o in run["outputs"]:
                o["scores"][one["evaluator"]["name"]] = one["scores"][name][o["item"]]
        save(data / name, run)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["answers", "claims", "judge", "merge"])
    parser.add_argument("--cited-rag", type=Path, default=Path("../cited-rag"))
    parser.add_argument("--model")
    parser.add_argument("--url", default="http://localhost:11434/v1")
    parser.add_argument("--answers", type=Path, default=Path("answers"))
    parser.add_argument("--judges", type=Path, default=Path("judges"))
    parser.add_argument("--data", type=Path, default=Path(__file__).with_name("data"))
    parser.add_argument("--out", type=Path)
    ns = parser.parse_args()
    try:
        if ns.step == "answers":
            answers(ns.cited_rag, Model(ns.model, ns.url, timeout=600), ns.out)
        elif ns.step == "claims":
            claims(ns.cited_rag, ns.answers, ns.out or ns.data)
        elif ns.step == "judge":
            judge([ns.data / "claims.json", ns.data / "known.json"], ns.model, ns.url, ns.out)
        else:
            merge(ns.data, ns.judges)
    except ModelError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
