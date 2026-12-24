"""Checks the statistics on cases where the answer is known: python evals/simulate.py [--write]

Assumes a base pass rate of 80%, independent answers, and a judge that recognizes 90% of the good answers and 80% of
the bad ones. Real runs of two prompts tend to agree more than this, which makes a drop easier to see.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

from evalgate.stats import p_lower
from spanbook.evals.stats import calibrate, corrected_rate, holm

BASE, SENS, SPEC = 0.8, 0.9, 0.8
rng = random.Random(7)


def judged(good: bool) -> bool:
    return rng.random() < (SENS if good else 1 - SPEC)


def diffs(n: int, rate: float, judge: bool) -> list[int]:
    pairs = [(rng.random() < BASE, rng.random() < rate) for _ in range(n)]
    return [int(judged(c)) - int(judged(b)) if judge else int(c) - int(b) for b, c in pairs]


def drops(rounds: int) -> list[str]:
    rows = [
        "| Cases | Real drop | Fails the build, exact rules | Fails the build, that judge |",
        "|---:|---:|---:|---:|",
    ]
    for n in (100, 200, 300):
        for drop in (0.0, 0.08, 0.16):
            rates = [sum(p_lower(diffs(n, BASE - drop, j)) < 0.05 for _ in range(rounds)) / rounds for j in (0, 1)]
            rows.append(f"| {n} | {drop * 100:.0f} points | {rates[0]:.0%} | {rates[1]:.0%} |")
    return rows


def many(rounds: int, n: int = 200) -> list[str]:
    rows = ["| Equal candidates | One looks different, no correction | With Holm |", "|---:|---:|---:|"]
    for k in (1, 3, 5):
        plain = fixed = 0
        for _ in range(rounds):
            base = [rng.random() < BASE for _ in range(n)]
            ps = []
            for _ in range(k):
                d = [int(rng.random() < BASE) - int(b) for b in base]
                ps.append(min(1.0, 2 * min(p_lower(d), p_lower([-x for x in d]))))
            plain += min(ps) < 0.05
            fixed += min(holm(ps)) < 0.05
        rows.append(f"| {k} | {plain / rounds:.1%} | {fixed / rounds:.1%} |")
    return rows


def correction(rounds: int, labels: int = 200, n: int = 300) -> list[str]:
    rows = ["| Real pass rate | Judge says, on average | Corrected, on average | The 95% interval has the real one |"]
    rows.append("|---:|---:|---:|---:|")
    for real in (0.5, 0.7, 0.9):
        raw = fixed = inside = found = 0.0
        for _ in range(rounds):
            truth = [rng.random() < 0.7 for _ in range(labels)]
            matrix = calibrate([(t, judged(t)) for t in truth])["matrix"]
            passed = sum(judged(rng.random() < real) for _ in range(n))
            if result := corrected_rate(passed, n, matrix):
                found += 1
                raw += result["raw"]
                fixed += result["value"]
                inside += result["low"] <= real <= result["high"]
        rows.append(f"| {real:.0%} | {raw / found:.1%} | {fixed / found:.1%} | {inside / found:.0%} |")
    return rows


def main() -> int:
    report = ["## Does the gate see a real drop?", "", *drops(1000), "", "## Several candidates at once", ""]
    report += [*many(500), "", "## Correcting the judge with 200 labels", "", *correction(200)]
    text = f"<!-- python evals/simulate.py --write -->\n{__doc__.split(chr(10), 2)[2].strip()}\n\n" + "\n".join(report)
    print(text)
    if "--write" in sys.argv:
        Path(__file__).with_name("simulation.md").write_text(text + "\n", "utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
