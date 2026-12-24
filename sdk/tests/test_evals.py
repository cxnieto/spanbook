import json
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from spanbook.cli import main
from spanbook.evals import Evaluator, Suite, execute
from spanbook.evals.evaluators import read_verdict
from spanbook.evals.gate import Rules, gate
from spanbook.evals.model import ModelError, Reply
from spanbook.evals.runs import Prompt, SuiteError, clean_items, cost_pico, dataset_sha
from spanbook.evals.stats import NotComparable, calibrate, compare, corrected_rate, holm

ITEM = {"id": "1", "input": {"q": "2+2"}, "expected": {"answer": "4"}, "tags": [], "group": ""}
RULE = Evaluator("right", "rule", {"checks": [{"contains": "{{answer}}"}]})


def out(text="", **meta):
    return {"text": text, "meta": meta}


def test_rules_and_versions():
    assert RULE.score(ITEM, out("it is 4")).value == 1
    assert RULE.score(ITEM, out("it is 5")).reason == "failed: contains"
    assert RULE.sha == Evaluator("other name", "rule", RULE.config).sha
    assert RULE.sha != Evaluator("right", "rule", {"checks": [{"equals": "{{answer}}"}]}).sha
    with pytest.raises(ValueError):
        Evaluator("x", "rule", {"checks": [{"magic": 1}]})
    with pytest.raises(ValueError):
        Evaluator("x", "judge", {})


@pytest.mark.parametrize(
    ("calls", "value"),
    [
        ([{"name": "open_app", "args": {"name": "spotify"}}], 1),
        ([{"name": "open_app", "args": {"name": "chrome"}}], 0),
        ([{"name": "close_app", "args": {"name": "spotify"}}], 0),
        ([], 0),
    ],
)
def test_tool_calls(calls, value):
    item = ITEM | {"expected": {"tool": {"name": "open_app", "args": {"name": "spotify"}}}}
    assert Evaluator("t", "tool_call").score(item, out(tool_calls=calls)).value == value
    assert Evaluator("t", "tool_call").score(ITEM, out(tool_calls=calls)).value == (not calls)


def test_rag_metrics():
    item = ITEM | {"expected": {"passage": "red fox", "source": "b.md"}}
    found = [{"source": "a.md", "text": "a red fox"}, {"source": "b.md", "text": "a red fox"}]
    assert Evaluator("h", "hit", {"k": 1}).score(item, out(retrieved=found)).value == 0
    assert Evaluator("h", "hit", {"k": 2}).score(item, out(retrieved=found)).value == 1
    assert Evaluator("m", "mrr").score(item, out(retrieved=found)).value == 0.5
    assert Evaluator("m", "mrr").score(item, out(retrieved=[])).value == 0
    assert Evaluator("h", "hit").score(ITEM, out()).value is None


def test_refusals():
    refusal, no = Evaluator("r", "refusal"), ITEM | {"expected": {"answerable": False}}
    assert refusal.score(no, out("NOT_FOUND")).value == 1 == refusal.score(ITEM, out("4")).value
    assert refusal.score(no, out("4")).value == 0 == refusal.score(ITEM, out("NOT_FOUND")).value


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ('{"reason": "it says so", "pass": true}', 1),
        ('Sure!\n```json\n{"reason": "no",\n "pass": false}\n```', 0),
        ('{"pass": true} wait {"pass": false}', 0),
        ('{"reason": "cut "quotes" here", "pass": false}', 0),
        ("yes", None),
        ('{"pass": "maybe"}', None),
        ("", None),
    ],
)
def test_verdicts(text, value):
    assert read_verdict(text).value == value


def test_a_judge_that_fails_has_no_score():
    def broken(*_):
        raise ModelError("down")

    judge = Evaluator("j", "judge", {"model": "m"})
    item = ITEM | {"input": {"passage": "p"}}
    assert judge.score(item, out("c"), broken).value is None
    assert judge.score(item, out("c")).value is None
    seen = []
    judge.score(item, out("the {{claim}}"), lambda m, *_: seen.append(m) or Reply('{"pass": true}'))
    assert "the {{claim}}" in seen[0][0]["content"]


def test_dataset_hash_ignores_order_but_not_content():
    a, b = {"id": "a", "input": {"x": 1}}, {"id": "b", "input": {"x": 2}}
    assert dataset_sha(clean_items([a, b])) == dataset_sha(clean_items([b, a]))
    assert dataset_sha(clean_items([a, b])) != dataset_sha(clean_items([a, b | {"tags": ["t"]}]))
    for bad in ([], [a, a], [{"id": "a"}], [a | {"extra": 1}]):
        with pytest.raises(SuiteError):
            clean_items(bad)


def test_cost_keeps_small_prices_exact():
    assert cost_pico((0.0375, 0.0028), 1_000_000, 0) == 37_500_000_000
    assert cost_pico((0.0375, 0.0028), 0, 1_000_000) == 2_800_000_000
    assert cost_pico(None, 1, 1) is None is cost_pico((1, 1), None, 1)


def run_of(values, repeat=1, evaluator=RULE, groups=None, **extra):
    items = clean_items([{"id": f"c{i}", "input": {}, "group": (groups or {}).get(i, "")} for i in range(len(values))])
    outputs = [
        {"item": f"c{i}", "sample": s, "ms": 10, "input_tokens": 10, "output_tokens": 10, "cost_pico": None}
        | {"scores": {evaluator.name: {"value": v}}}
        | extra
        for i, v in enumerate(values)
        for s in range(repeat)
    ]
    return {
        "dataset": {"name": "d", "sha": dataset_sha(items)},
        "prompt": {"name": "p"},
        "repeat": repeat,
        "evaluators": [evaluator.as_dict()],
        "items": items,
        "outputs": outputs,
    }


def test_compare_is_mcnemar():
    result = compare(run_of([1] * 10 + [0] * 10), run_of([0] * 6 + [1] * 4 + [0] * 10), "right")
    assert result.p_worse == 1 / 64 and result.p_two_sided == 1 / 32
    assert result.verdict() == "worse" and result.broken == [f"c{i}" for i in range(6)]


def test_ten_versions_of_a_question_count_once():
    base, worse = [1] * 10 + [0] * 5, [0] * 15
    groups = {i: "same" for i in range(10)}
    alone, grouped = (compare(run_of(base, groups=g), run_of(worse, groups=g), "right") for g in (None, groups))
    assert alone.p_worse < 0.01 and grouped.p_worse == 0.5 and grouped.groups == 6


def test_runs_that_cannot_be_compared():
    base = run_of([1, 0])
    other_rule = Evaluator("right", "rule", {"checks": [{"equals": "x"}]})
    half = run_of([1, 0])
    half["outputs"].pop()
    for candidate, why in (
        (run_of([1, 0, 1]), "dataset"),
        (run_of([1, 0], evaluator=other_rule), "versions of 'right'"),
        (half, "not complete"),
        (run_of([1, 0], evaluator=Evaluator("x", "mrr")), "no evaluator"),
    ):
        with pytest.raises(NotComparable, match=why):
            compare(base, candidate, "right")
        assert gate(base, candidate, "right")[0] == 2


def test_missing_scores_are_left_out_not_zero():
    result = compare(run_of([1, 1, None, 0]), run_of([1, None, 1, 0]), "right")
    assert (result.cases, result.skipped, result.base) == (2, 2, 0.5)
    assert gate(run_of([1, 1, None, 0]), run_of([1, None, 1, 0]), "right")[0] == 2


def test_gate():
    good, bad = run_of([1] * 20), run_of([0] * 8 + [1] * 12)
    assert gate(good, good, "right")[0] == 0
    code, report = gate(good, bad, "right")
    assert code == 1 and "quality dropped" in report and "`c0`" in report
    assert gate(bad, good, "right")[0] == 0
    assert gate(bad, bad, "right", Rules(min_rate=0.9))[0] == 1
    long = run_of([1] * 20, input_tokens=100)
    assert gate(good, long, "right")[0] == 0
    assert gate(good, long, "right", Rules(max_token_increase=0.5))[0] == 1
    assert gate(good, good, "right", Rules(max_cost_increase=0.5))[0] == 2


def test_gate_does_not_trust_a_judge_without_calibration():
    judge = Evaluator("j", "judge", {"model": "m"})
    run = run_of([1] * 20, evaluator=judge)
    fine = calibrate([(True, True)] * 20 + [(False, False)] * 20) | {"evaluator_sha": judge.sha}
    poor = calibrate([(True, True)] * 20 + [(False, True)] * 20) | {"evaluator_sha": judge.sha}
    assert gate(run, run, "j")[0] == 2
    assert gate(run, run, "j", Rules(min_kappa=0.6), fine)[0] == 0
    assert gate(run, run, "j", Rules(min_kappa=0.6), poor)[0] == 2
    assert "changed" in gate(run, run, "j", Rules(), fine | {"evaluator_sha": "old"})[1]


def test_holm():
    assert holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert holm([0.5, 0.9]) == [1.0, 1.0] and holm([]) == []


def test_calibration():
    pairs = [(True, True)] * 45 + [(True, False)] * 15 + [(False, True)] * 25 + [(False, False)] * 15
    result = calibrate(pairs)
    assert result["agreement"]["value"] == 0.6
    assert result["kappa"]["value"] == pytest.approx(0.1304, abs=1e-4)
    assert result["sensitivity"]["value"] == 0.75 and result["specificity"]["value"] == 0.375
    assert result["kappa"]["low"] < 0.1304 < result["kappa"]["high"]


def test_always_yes_agrees_a_lot_and_has_no_kappa():
    result = calibrate([(True, True)] * 90 + [(False, True)] * 10)
    assert result["agreement"]["value"] == 0.9 and result["kappa"]["value"] == 0
    assert corrected_rate(100, 100, result["matrix"]) is None


def test_corrected_rate_finds_the_real_one():
    matrix = {"tp": 900, "fn": 100, "fp": 200, "tn": 800}
    result = corrected_rate(690, 1000, matrix)
    assert result["value"] == pytest.approx(0.7)
    assert result["low"] < 0.7 < result["high"]


def test_execute_keeps_errors_and_removes_thoughts():
    def model(messages, *_):
        if "3" in messages[-1]["content"]:
            raise ModelError("down")
        return Reply("<think>5?</think>4", 12.3, 10, 1)

    items = clean_items([ITEM, {"id": "2", "input": {"q": "3"}, "expected": {"answer": "3"}}])
    run = execute(items, Prompt("p", "{{q}}", "be brief"), [RULE], model, repeat=2, prices=(1, 2))
    assert [o["text"] for o in run["outputs"]] == ["4", "4", "", ""]
    assert run["outputs"][0]["cost_pico"] == 12_000_000
    assert run["outputs"][2]["error"] == "down" and run["outputs"][2]["scores"] == {}


@pytest.fixture
def llm():
    """Knows sums. Told to be careless, it gets most of them wrong."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = body["messages"][-1]["content"]
            a, b = (int(x) for x in text.split(":")[1].split("+"))
            wrong = "careless" in text and random.Random(text).random() < 0.7
            answer = {"choices": [{"message": {"content": str(a + b + wrong)}}]}
            data = json.dumps(answer | {"usage": {"prompt_tokens": 9, "completion_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}/v1"
    http.shutdown()


def test_command_line_from_suite_to_gate(tmp_path, llm, capsys):
    (tmp_path / "good.txt").write_text("sum:{{sum}}")
    (tmp_path / "bad.txt").write_text("careless sum:{{sum}}")
    rows = [{"id": str(i), "input": {"sum": f"{i}+1"}, "expected": {"answer": str(i + 1)}} for i in range(30)]
    (tmp_path / "cases.jsonl").write_text("\n".join(map(json.dumps, rows)))
    (tmp_path / "suite.toml").write_text(
        'name = "sums"\ndataset = "cases.jsonl"\nmodel = "m"\nprices = [0.0375, 0.15]\n'
        '[prompts.good]\nfile = "good.txt"\n[prompts.bad]\nfile = "bad.txt"\n'
        '[evaluators.right]\nkind = "rule"\nconfig = { checks = [{ equals = "{{answer}}" }] }\n'
    )
    for name in ("good", "bad"):
        args = ["run", f"{tmp_path}/suite.toml", "--prompt", name, "--url", llm, "--out", f"{tmp_path}/{name}.json"]
        assert main(args) == 0
    good, bad = f"{tmp_path}/good.json", f"{tmp_path}/bad.json"
    assert main(["gate", good, good, "--evaluator", "right"]) == 0
    assert main(["gate", good, bad, "--evaluator", "right", "--report", f"{tmp_path}/r.md"]) == 1
    assert "FAIL" in (tmp_path / "r.md").read_text("utf-8")
    assert main(["gate", good, bad, "--evaluator", "nothing"]) == 2
    assert main(["gate", good, "missing.json", "--evaluator", "right"]) == 2
    with pytest.raises(SuiteError):
        Suite.load(tmp_path / "suite.toml", "unknown")
