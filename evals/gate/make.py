"""Invented runs that test the gate in CI: python evals/gate/make.py"""

import json
from pathlib import Path

from spanbook.evals import Evaluator, execute
from spanbook.evals.model import Reply
from spanbook.evals.runs import Prompt, clean_items

rule = Evaluator("right", "rule", {"checks": [{"equals": "{{answer}}"}]})
items = clean_items([{"id": f"{i:02}", "input": {"n": i}, "expected": {"answer": str(2 * i)}} for i in range(60)])
for name, wrong in (("accepted", {3, 17}), ("same", {3, 40}), ("worse", set(range(0, 60, 5)))):

    def double(messages, *_, wrong=wrong):
        n = int(messages[-1]["content"].split()[-1])
        return Reply(str(2 * n + (n in wrong)), 1, 10, 2)

    run = execute(items, Prompt(name, "double {{n}}"), [rule], double, dataset="doubles")
    run |= {"machine": "invented", "commit": "", "started": "2026-12-24T00:00:00+00:00"}
    Path(__file__).with_name(f"{name}.json").write_text(json.dumps(run, indent=1) + "\n", "utf-8", newline="\n")
