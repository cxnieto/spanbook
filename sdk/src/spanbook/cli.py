from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _read(path: str) -> dict:
    return json.loads(Path(path).read_text("utf-8"))


def _run(ns) -> int:
    from .evals.model import Model
    from .evals.runs import Suite, execute, judge_model, rate

    suite = Suite.load(ns.suite, ns.prompt, ns.model)
    key = os.environ.get("SPANBOOK_LLM_KEY", "")
    result = execute(
        suite.items,
        suite.prompt,
        suite.evaluators,
        Model(suite.model, ns.url, key),
        lambda e: judge_model(e, ns.judge_url or ns.url, os.environ.get("SPANBOOK_JUDGE_KEY", key)),
        repeat=ns.repeat or suite.repeat,
        workers=ns.workers,
        dataset=suite.name,
        prices=suite.prices,
    )
    Path(ns.out).parent.mkdir(parents=True, exist_ok=True)
    Path(ns.out).write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", "utf-8", newline="\n")
    errors = sum(o["error"] is not None for o in result["outputs"])
    print(f"{suite.name} / {suite.prompt.name}: {len(result['outputs'])} outputs, {errors} errors -> {ns.out}")
    for e in suite.evaluators:
        value, known, unknown = rate(result, e.name)
        shown = "-" if value is None else f"{value:.1%}"
        print(f"  {e.name}: {shown} of {known}" + (f", {unknown} without a score" if unknown else ""))
    return 2 if errors else 0


def _gate(ns) -> int:
    from .evals.gate import Rules, gate

    rules = Rules(ns.alpha, ns.min_rate, ns.max_token_increase, ns.max_cost_increase, ns.min_kappa)
    calibration = _read(ns.calibration) if ns.calibration else None
    code, report = gate(_read(ns.base), _read(ns.candidate), ns.evaluator, rules, calibration)
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")
    if ns.report:
        Path(ns.report).write_text(report, "utf-8", newline="\n")
    return code


def _push(ns) -> int:
    key = os.environ.get("SPANBOOK_KEY", "")
    headers = {"Content-Type": "application/json", "X-Spanbook": "1"}
    headers |= {"Authorization": f"Bearer {key}"} if key else {}
    for path in ns.runs:
        request = urllib.request.Request(f"{ns.server}/api/runs/import", Path(path).read_bytes(), headers)
        with urllib.request.urlopen(request, timeout=60) as response:
            print(f"{path} -> run {json.load(response)['id']}")
    return 0


def _bench(ns) -> int:
    from .bench import main

    return main(ns)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spanbook", description="Run evaluations, gate changes, measure the SDK.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="run a prompt over a dataset and save the result")
    p.add_argument("suite", help="TOML file")
    p.add_argument("--prompt", help="one of the prompts of the suite, the first by default")
    p.add_argument("--model")
    p.add_argument("--url", default=os.environ.get("SPANBOOK_LLM_URL", "http://localhost:11434/v1"))
    p.add_argument("--judge-url", help="server of the judge, the same by default")
    p.add_argument("--repeat", type=int)
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--out", required=True)
    p.set_defaults(run=_run)

    p = sub.add_parser("gate", help="compare two runs: 0 passes, 1 is worse, 2 is broken")
    p.add_argument("base")
    p.add_argument("candidate")
    p.add_argument("--evaluator", required=True)
    p.add_argument("--alpha", type=float, default=0.05)
    p.add_argument("--min-rate", type=float, default=0.0)
    p.add_argument("--max-token-increase", type=float, help="0.2 is 20%%")
    p.add_argument("--max-cost-increase", type=float)
    p.add_argument("--min-kappa", type=float)
    p.add_argument("--calibration", help="JSON downloaded from the panel, needed for a judge")
    p.add_argument("--report", help="also write the report to this Markdown file")
    p.set_defaults(run=_gate)

    p = sub.add_parser("push", help="send saved runs to the server")
    p.add_argument("runs", nargs="+")
    p.add_argument("--server", default=os.environ.get("SPANBOOK_URL", "http://127.0.0.1:8321"))
    p.set_defaults(run=_push)

    p = sub.add_parser("bench", help="measure what the SDK adds to each call")
    p.add_argument("--calls", type=int, default=20000)
    p.add_argument("--json", help="also save the numbers here")
    p.set_defaults(run=_bench)

    ns = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        return ns.run(ns)
    except ModuleNotFoundError as e:
        print(f'error: {e}. Install the evaluators with: pip install "spanbook[evals]"', file=sys.stderr)
    except urllib.error.HTTPError as e:
        print(f"error: HTTP {e.code}: {e.read()[:500].decode(errors='replace')}", file=sys.stderr)
    except (OSError, KeyError, ValueError) as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
