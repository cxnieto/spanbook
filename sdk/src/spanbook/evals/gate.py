"""Decides if a candidate can go in. 0 passes, 1 is worse, 2 means there is no answer because something is broken."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median

from .runs import rate
from .stats import NotComparable, compare

MAX_UNSCORED = 0.05


@dataclass(frozen=True)
class Rules:
    alpha: float = 0.05
    min_rate: float = 0.0
    max_token_increase: float | None = None
    max_cost_increase: float | None = None
    min_kappa: float | None = None


def _middle(run: dict, *fields: str) -> float | None:
    rows = [[o.get(f) for f in fields] for o in run["outputs"]]
    rows = [sum(r) for r in rows if None not in r]
    return median(rows) if rows else None


def _judge_problem(run: dict, evaluator: str, calibration: dict | None, rules: Rules) -> str | None:
    version = next(e for e in run["evaluators"] if e["name"] == evaluator)
    if version["kind"] != "judge":
        return None
    if calibration is None:
        return "the judge has no calibration against human labels"
    if calibration["evaluator_sha"] != version["sha"]:
        return "the judge changed after its calibration"
    kappa = calibration["kappa"]["value"]
    if rules.min_kappa is not None and (kappa is None or kappa < rules.min_kappa):
        return f"the judge does not agree enough with people: kappa {kappa}, the minimum is {rules.min_kappa}"
    return None


def gate(
    base: dict, candidate: dict, evaluator: str, rules: Rules = Rules(), calibration: dict | None = None
) -> tuple[int, str]:
    title = f"### spanbook: `{base['prompt']['name']}` → `{candidate['prompt']['name']}` on `{evaluator}`"
    try:
        result = compare(base, candidate, evaluator)
    except NotComparable as e:
        return 2, f"{title}\n\n**Broken:** {e}.\n"
    if problem := _judge_problem(candidate, evaluator, calibration, rules):
        return 2, f"{title}\n\n**Broken:** {problem}.\n"
    total = result.cases + result.skipped
    if result.skipped > MAX_UNSCORED * total:
        return 2, f"{title}\n\n**Broken:** {result.skipped} of {total} cases have no score.\n"

    fails = []
    if result.p_worse < rules.alpha:
        fails.append(f"quality dropped more than chance explains (p {result.p_worse:.4f})")
    if result.candidate < rules.min_rate:
        fails.append(f"the score is under the minimum of {rules.min_rate:.0%}")
    rows = [
        f"| Score | {result.base:.1%} | {result.candidate:.1%} | {result.change * 100:+.1f} points, "
        f"95% interval {result.low * 100:+.1f} to {result.high * 100:+.1f} |"
    ]
    for label, fields, limit in (
        ("Tokens per call", ("input_tokens", "output_tokens"), rules.max_token_increase),
        ("Cost per call, µ$", ("cost_pico",), rules.max_cost_increase),
        ("Latency, ms (not a rule)", ("ms",), None),
    ):
        a, b = _middle(base, *fields), _middle(candidate, *fields)
        if a is None or b is None:
            if limit is not None:
                return 2, f"{title}\n\n**Broken:** there is a limit for `{label}` but a run does not have it.\n"
            continue
        scale = 1e6 if "µ" in label else 1
        change = f"{(b / a - 1):+.0%}" if a else "-"
        rows.append(f"| {label} | {a / scale:,.1f} | {b / scale:,.1f} | {change} |")
        if limit is not None and b > a * (1 + limit):
            fails.append(f"{label.lower()} went up more than {limit:.0%}")

    lines = [title, "", f"**{'FAIL' if fails else 'PASS'}**" + "".join(f"\n- {f}" for f in fails), ""]
    lines += ["| | Base | Candidate | Change |", "|---|---:|---:|---|", *rows, ""]
    note = f"{result.cases} cases in {result.groups} groups"
    note += f", {result.skipped} without a score" if result.skipped else ""
    lines += [f"{note}. A drop under {result.detectable * 100:.0f} points could go unnoticed.", ""]
    for name, ids in (("Broken", result.broken), ("Fixed", result.fixed)):
        if ids:
            more = f" and {len(ids) - 15} more" if len(ids) > 15 else ""
            lines += [f"{name} ({len(ids)}): {', '.join(f'`{i}`' for i in ids[:15])}{more}", ""]
    return int(bool(fails)), "\n".join(lines)


__all__ = ["Rules", "gate", "rate"]
