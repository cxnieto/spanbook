"""Compares each judge with the 40 claims whose answer is known: python evals/faithfulness/report.py [--write]

Those 40 were written for cited-rag, true sentences and altered copies. They are not labels of a person over real
answers, so this says if a judge is worth calibrating, and does not calibrate it.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from spanbook.evals.stats import calibrate

HERE = Path(__file__).parent


def main() -> int:
    run = json.loads((HERE / "data" / "known.json").read_text("utf-8"))
    items = {i["id"]: i for i in run["items"]}
    rows = ["| Judge | Right | Kappa, 95% interval | True ones accepted | Altered ones rejected | No verdict |"]
    rows.append("|---|---:|---|---:|---:|---:|")
    misses = [
        "| Judge | " + " | ".join(kinds := ["entity", "invented", "number", "opposite"]) + " |",
        "|---|" + "---:|" * 4,
    ]
    totals = Counter(i["tags"][0] for i in run["items"])
    for e in run["evaluators"]:
        pairs, unknown, caught = [], 0, Counter()
        for o in run["outputs"]:
            truth, value = items[o["item"]]["expected"]["pass"], o["scores"][e["name"]]["value"]
            if value is None:
                unknown += 1
                continue
            pairs.append((truth, value >= 0.5))
            caught[items[o["item"]]["tags"][0]] += value < 0.5
        c = calibrate(pairs)
        m, k = c["matrix"], c["kappa"]
        rows.append(
            f"| {e['name']} | {m['tp'] + m['tn']}/{c['n']} | {k['value']:.2f} ({k['low']:.2f} to {k['high']:.2f}) | "
            f"{m['tp']}/{m['tp'] + m['fn']} | {m['tn']}/{m['tn'] + m['fp']} | {unknown} |"
        )
        misses.append(f"| {e['name']} | " + " | ".join(f"{caught[t]}/{totals[t]}" for t in kinds) + " |")
    text = "\n".join(
        [__doc__.split("\n\n")[1].strip(), "", *rows, "", "Altered claims rejected, by kind:", "", *misses]
    )
    print(text)
    if "--write" in sys.argv:
        (HERE / "known.md").write_text(text + "\n", "utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
