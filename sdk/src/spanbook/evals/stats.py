"""Statistics on top of evalgate: groups of related cases, several candidates at once, and judges that make mistakes."""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import asdict, dataclass

from evalgate.stats import detectable_drop, interval, p_lower

ROUNDS = 2000


class NotComparable(ValueError):
    pass


@dataclass(frozen=True)
class Comparison:
    cases: int
    groups: int
    skipped: int
    base: float
    candidate: float
    low: float
    high: float
    p_worse: float
    p_two_sided: float
    detectable: float
    fixed: list[str]
    broken: list[str]

    @property
    def change(self) -> float:
        return self.candidate - self.base

    def verdict(self, alpha: float = 0.05, p: float | None = None) -> str:
        if (self.p_two_sided if p is None else p) >= alpha:
            return "no clear difference"
        return "better" if self.change > 0 else "worse"

    def as_dict(self) -> dict:
        return asdict(self) | {"change": self.change, "verdict": self.verdict()}


def by_item(run: dict, evaluator: str) -> dict[str, float | None]:
    """The mean of the samples of each case. One sample without a score leaves the case without one."""
    values: dict[str, list] = defaultdict(list)
    for output in run["outputs"]:
        values[output["item"]].append((output["scores"].get(evaluator) or {}).get("value"))
    return {k: None if None in v else sum(v) / len(v) for k, v in values.items()}


def check(base: dict, candidate: dict, evaluator: str) -> None:
    """Refuses pairs of runs whose difference would not mean anything."""
    if base["dataset"]["sha"] != candidate["dataset"]["sha"]:
        raise NotComparable("the runs used different versions of the dataset")
    versions = []
    for run in (base, candidate):
        found = [e["sha"] for e in run["evaluators"] if e["name"] == evaluator]
        if not found:
            raise NotComparable(f"a run has no evaluator called {evaluator!r}")
        versions.append(found[0])
        expected = len(run["items"]) * run["repeat"]
        if len(run["outputs"]) != expected:
            raise NotComparable(f"a run is not complete: {len(run['outputs'])} of {expected} outputs")
    if versions[0] != versions[1]:
        raise NotComparable(f"the runs used different versions of {evaluator!r}")


def compare(base: dict, candidate: dict, evaluator: str) -> Comparison:
    check(base, candidate, evaluator)
    left, right = by_item(base, evaluator), by_item(candidate, evaluator)
    both = [i for i in left if left[i] is not None and right[i] is not None]
    if not both:
        raise NotComparable("no case has a score in both runs")
    group = {i["id"]: i.get("group") or i["id"] for i in base["items"]}
    diffs: dict[str, list[float]] = defaultdict(list)
    for i in both:
        diffs[group[i]].append(right[i] - left[i])
    means = [sum(d) / len(d) for d in diffs.values()]
    low, high = interval(means)
    worse, better = p_lower(means), p_lower([-m for m in means])
    return Comparison(
        cases=len(both),
        groups=len(means),
        skipped=len(left) - len(both),
        base=sum(left[i] for i in both) / len(both),
        candidate=sum(right[i] for i in both) / len(both),
        low=low,
        high=high,
        p_worse=worse,
        p_two_sided=min(1.0, 2 * min(worse, better)),
        detectable=detectable_drop(means),
        fixed=[i for i in both if right[i] > left[i]],
        broken=[i for i in both if right[i] < left[i]],
    )


def holm(ps: list[float]) -> list[float]:
    """Corrected p values for several comparisons against the same base."""
    out, top = [0.0] * len(ps), 0.0
    for place, i in enumerate(sorted(range(len(ps)), key=ps.__getitem__)):
        top = max(top, min(1.0, ps[i] * (len(ps) - place)))
        out[i] = top
    return out


def _kappa(tp: int, fp: int, fn: int, tn: int) -> float | None:
    n = tp + fp + fn + tn
    agree = (tp + tn) / n
    chance = ((tp + fn) * (tp + fp) + (fp + tn) * (fn + tn)) / n**2
    return None if chance == 1 else (agree - chance) / (1 - chance)


def _middle(values: list[float], level: float = 0.95) -> tuple[float, float]:
    values.sort()
    tail = (1 - level) / 2
    return values[int(tail * len(values))], values[min(len(values) - 1, int((1 - tail) * len(values)))]


def _beta(rng: random.Random, good: int, n: int) -> float:
    return rng.betavariate(good + 0.5, n - good + 0.5)


def calibrate(pairs: list[tuple[bool, bool]], seed: int = 0) -> dict:
    """How much a judge agrees with a person. Each pair is (person, judge)."""
    if not pairs:
        raise ValueError("there are no labels to calibrate with")
    tp = sum(h and j for h, j in pairs)
    fp = sum(j and not h for h, j in pairs)
    fn = sum(h and not j for h, j in pairs)
    tn, n = len(pairs) - tp - fp - fn, len(pairs)
    rng = random.Random(seed)
    kappas = []
    for _ in range(ROUNDS):
        cells = [0, 0, 0, 0]
        for c in rng.choices(range(4), (tp, fp, fn, tn), k=n):
            cells[c] += 1
        if (k := _kappa(*cells)) is not None:
            kappas.append(k)

    def rate(good: int, of: int) -> dict:
        if not of:
            return {"value": None, "low": None, "high": None, "n": 0}
        low, high = _middle([_beta(rng, good, of) for _ in range(ROUNDS)])
        return {"value": good / of, "low": low, "high": high, "n": of}

    low, high = _middle(kappas) if kappas else (None, None)
    return {
        "n": n,
        "matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "agreement": rate(tp + tn, n),
        "kappa": {"value": _kappa(tp, fp, fn, tn), "low": low, "high": high, "n": n},
        "sensitivity": rate(tp, tp + fn),
        "specificity": rate(tn, fp + tn),
    }


def corrected_rate(passed: int, n: int, matrix: dict, seed: int = 0) -> dict | None:
    """Rogan-Gladen: the real pass rate behind the one a judge reports, given its mistakes on labelled cases.

    None if the judge is no better than chance, because then its scores say nothing about the real rate.
    """
    good, bad = matrix["tp"] + matrix["fn"], matrix["tn"] + matrix["fp"]
    if not n or not good or not bad:
        return None

    def real(p: float, sens: float, spec: float) -> float | None:
        power = sens + spec - 1
        return min(1.0, max(0.0, (p + spec - 1) / power)) if power > 0.05 else None

    value = real(passed / n, matrix["tp"] / good, matrix["tn"] / bad)
    if value is None:
        return None
    rng, draws = random.Random(seed), []
    for _ in range(ROUNDS):
        d = real(_beta(rng, passed, n), _beta(rng, matrix["tp"], good), _beta(rng, matrix["tn"], bad))
        draws += [d] if d is not None else [0.0, 1.0]
    low, high = _middle(draws)
    return {"value": value, "low": low, "high": high, "raw": passed / n, "n": n}
