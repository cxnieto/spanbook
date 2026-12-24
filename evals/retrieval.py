"""Scores the search of cited-rag with the evaluators of spanbook: python evals/retrieval.py --cited-rag ../cited-rag

cited-rag has its own table of the same numbers, calculated by other code. If both agree, `hit` and `mrr` are right.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from spanbook.evals import Evaluator, execute
from spanbook.evals.model import Reply
from spanbook.evals.runs import Prompt, clean_items, rate

KS = (1, 3, 5)


def lines_of(root: Path, chunk) -> str:
    """The text of the file, not the one that was indexed, because that is where the expected passage is."""
    source = (root / "evals" / "corpus" / chunk.path).read_text("utf-8").splitlines()
    return "\n".join(source[chunk.start - 1 : chunk.end])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cited-rag", type=Path, default=Path("../cited-rag"))
    parser.add_argument("--write", action="store_true")
    root = (ns := parser.parse_args()).cited_rag

    from cited_rag.embed import E5
    from cited_rag.index import Index

    index = Index(":memory:", E5())
    index.update(root / "evals" / "corpus")
    questions = json.loads((root / "evals" / "questions.json").read_text("utf-8"))
    rows = [
        {"id": f"q{i:02}", "input": {"question": q["question"]}}
        | {"expected": {"passage": q["passage"], "source": q["file"]}, "tags": [q["lang"]]}
        for i, q in enumerate(questions)
        if q["file"]
    ]
    items = clean_items(rows)
    evaluators = [Evaluator(f"hit@{k}", "hit", {"k": k}) for k in KS] + [Evaluator("mrr", "mrr")]
    table = ["| Search | Hit@1 | Hit@3 | Hit@5 | MRR |", "|---|---:|---:|---:|---:|"]
    for mode in ("bm25", "dense", "hybrid"):
        run = execute(items, Prompt(mode, "{{question}}"), [], lambda *_: Reply(""), dataset="cited-rag")
        for item, output in zip(items, run["outputs"], strict=True):
            hits = index.search(item["input"]["question"], 10, mode)
            output["meta"]["retrieved"] = [{"source": h.chunk.path, "text": lines_of(root, h.chunk)} for h in hits]
            for e in evaluators:
                output["scores"][e.name] = {"value": e.score(item, output).value}
        table.append(f"| {mode} | " + " | ".join(f"{rate(run, e.name)[0]:.2f}" for e in evaluators) + " |")

    theirs = (root / "evals" / "results.md").read_text("utf-8").splitlines()
    theirs = [line for line in theirs if "| All (" in line]
    text = "\n".join([f"{len(items)} questions, this machine:", "", *table, "", "Published by cited-rag:", "", *theirs])
    print(text)
    if ns.write:
        Path(__file__).with_name("retrieval.md").write_text(text + "\n", "utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
