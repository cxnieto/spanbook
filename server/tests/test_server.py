import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from spanbook import Client, attach, current
from spanbook.evals import Evaluator
from spanbook.evals.model import ModelError, Reply
from spanbook_server import store
from spanbook_server.api import create_app
from spanbook_server.db import migrate
from spanbook_server.worker import Worker

T, S = "a" * 32, "b" * 16


def span(**more):
    base = {"trace_id": T, "span_id": S, "name": "turn", "kind": "trace", "status": "ok"}
    return base | {"start_ns": time.time_ns(), "duration_ns": 5_000_000} | more


def llm(**more):
    base = {"span_id": "c" * 16, "parent_id": S, "name": "chat", "kind": "llm", "model": "m", "provider": "x"}
    return span(**base | {"input_tokens": 1000, "output_tokens": 100} | more)


def send(api, *spans, **more):
    return api.post("/v1/spans", json={"app": "test", "spans": list(spans)} | more)


def test_migrations_run_once(db):
    assert migrate(db) == []


def test_the_same_batch_twice_changes_nothing(api):
    assert send(api, span(), llm()).json() == {"stored": 2, "repeated": 0, "refused": []}
    assert send(api, span(), llm()).json()["repeated"] == 2
    found = api.get("/api/traces").json()
    assert len(found) == 1 and found[0]["spans"] == 2 and found[0]["input_tokens"] == 1000


def test_children_can_arrive_first(api):
    send(api, llm())
    assert api.get("/api/traces").json()[0]["name"] is None
    send(api, span(session="s", status="cut"))
    found = api.get("/api/traces").json()[0]
    assert (found["name"], found["status"], found["session"]) == ("turn", "cut", "s")


def test_one_bad_span_does_not_lose_the_others(api):
    answer = send(api, span(), llm(kind="magic"), {"nothing": 1}, dropped=3).json()
    assert answer["stored"] == 1 and [r["index"] for r in answer["refused"]] == [1, 2]
    assert api.get("/api/overview").json()["lost"] == 5


def test_text_that_postgres_refuses(api):
    raw = '{"app":"test","spans":[%s]}'
    import json

    body = json.dumps(span(output="zero \0 half \ud83d", attrs={"a\0": 1}))
    assert api.post("/v1/spans", content=raw % body).json()["stored"] == 1
    assert api.get(f"/api/traces/{T}").json()["spans"][0]["output"] == "zero  half ?"


def test_costs(api):
    send(api, span(), llm())
    price = {"model": "m", "since": "2020-01-01", "input": 0.0375, "output": 0.15, "cached": 0.01, "source": "test"}
    assert api.post("/api/prices", json=price).status_code == 200
    send(api, llm(span_id="1" * 16), llm(span_id="2" * 16, cached_tokens=800), llm(span_id="3" * 16, provider="ollama"))
    send(api, llm(span_id="4" * 16, output_tokens=None, status="cut"))
    usd = {s["span_id"][0]: s["usd"] for s in api.get(f"/api/traces/{T}").json()["spans"]}
    assert usd["c"] is None and usd["4"] is None and usd["3"] == 0
    assert usd["1"] == pytest.approx(0.0000525) and usd["2"] == pytest.approx(0.0000305)
    model = api.get("/api/overview").json()["models"][0]
    assert model["calls"] == 5 and model["unknown_cost"] == 2 and model["unknown_tokens"] == 1


def test_who_can_enter(clean, monkeypatch):
    monkeypatch.setenv("SPANBOOK_KEY", "k")
    app = create_app(clean)
    api = TestClient(app, base_url="http://localhost")
    assert send(api, span()).status_code == 401
    assert (
        api.post("/v1/spans", json={"app": "t", "spans": []}, headers={"Authorization": "Bearer k"}).status_code == 200
    )
    assert api.post("/api/prompts", json={"name": "p", "text": "t"}).status_code == 403
    assert TestClient(app, base_url="http://evil.example").get("/api/traces").status_code == 421
    assert TestClient(app, base_url="http://localhost.evil.example").get("/api/traces").status_code == 421


def test_dataset_versions_do_not_change(api):
    one, two = {"id": "1", "input": {"q": "a"}}, {"id": "2", "input": {"q": "b"}}
    first = api.post("/api/datasets/d/versions", json={"items": [one]}).json()
    assert first["number"] == 1 and first["new"]
    assert not api.post("/api/datasets/d/versions", json={"items": [one]}).json()["new"]
    assert api.post("/api/datasets/d/items", json=two).json()["number"] == 2
    assert api.post("/api/datasets/d/versions", json={"items": [one | {"input": {"q": "c"}}]}).json()["number"] == 3
    assert [i["input"]["q"] for i in api.get("/api/datasets/d?number=1").json()["items"]] == ["a"]
    assert [i["input"]["q"] for i in api.get("/api/datasets/d?number=2").json()["items"]] == ["a", "b"]
    assert api.post("/api/datasets/d/items", json=one).status_code == 422
    assert api.get("/api/datasets/none").status_code == 404


def sums(kind, name):
    def model(messages, *_):
        text = messages[-1]["content"]
        if kind == "judge":
            return Reply('{"pass": %s}' % ("true" if "Claim:\ngood" in text else "false"))
        if "boom" in text:
            raise ModelError("down")
        return Reply("good" if name == "smart" or "easy" in text else "bad", 5, 10, 2)

    return model


@pytest.fixture
def lab(api, clean):
    items = [{"id": str(i), "input": {"q": "easy" if i % 3 == 0 else "hard", "passage": "p"}} for i in range(60)]
    api.post("/api/datasets/d/versions", json={"items": items})
    api.post("/api/prompts", json={"name": "p", "text": "{{q}}"})
    rule = {"name": "good", "kind": "rule", "config": {"checks": [{"equals": "good"}]}}
    assert api.post("/api/evaluators", json=rule).status_code == 200
    assert (
        api.post("/api/evaluators", json={"name": "judge", "kind": "judge", "config": {"model": "j"}}).status_code
        == 200
    )
    api.worker = Worker(clean, sums)
    return api


def start(lab, model, evaluators=("good", "judge")):
    body = {"dataset": "d", "prompt": "p", "model": model, "evaluators": evaluators}
    run_id = lab.post("/api/runs", json=body).json()["id"]
    assert lab.worker.once()
    return run_id


def test_from_experiment_to_comparison(lab):
    small, smart, again = start(lab, "small"), start(lab, "smart"), start(lab, "small")
    listed = {r["id"]: r for r in lab.get("/api/runs").json()}
    assert listed[smart]["status"] == "done" and listed[smart]["progress"] == listed[smart]["total"] == 60
    assert {s["name"]: s["mean"] for s in listed[smart]["scores"]} == {"good": 1, "judge": 1}
    found = lab.get(f"/api/compare?base={small}&candidates={smart},{again}&evaluator=good").json()
    assert [r["verdict"] for r in found["results"]] == ["better", "no clear difference"]
    assert found["results"][0]["p_corrected"] == 2 * found["results"][0]["p_two_sided"]
    assert lab.get(f"/api/compare?base={small}&candidates={smart}&evaluator=none").status_code == 422
    assert not lab.worker.once()


def test_export_and_import_keep_everything(lab):
    run = lab.get(f"/api/runs/{start(lab, 'small')}/export").json()
    new = lab.post("/api/runs/import", json=run).json()["id"]
    copy = lab.get(f"/api/runs/{new}/export").json()
    for r in (run, copy):
        r["started"] = None
    assert copy == run
    assert len(lab.get("/api/datasets").json()) == 1
    run["items"][0]["input"]["q"] = "other"
    assert lab.post("/api/runs/import", json=run).status_code == 422
    assert lab.post("/api/runs/import", json={"format": "other"}).status_code == 422
    assert lab.post("/api/runs/import", content="nope").status_code == 422
    run["evaluators"][0]["kind"] = "magic"
    assert lab.post("/api/runs/import", json=run).status_code == 422


def test_a_new_judge_version_replaces_its_scores_and_loses_the_calibration(lab):
    run_id = start(lab, "small")
    label_all(lab, run_id, lambda o: o["text"] == "good")
    asked = {"run_id": run_id, "evaluator": "judge", "criterion": "faithful", "labeler": "me"}
    assert lab.post("/api/calibrations", json=asked).json()["kappa"]["value"] == 1
    assert lab.get(f"/api/compare?base={run_id}&candidates={run_id}&evaluator=judge").json()["calibrated"]
    lab.post("/api/evaluators", json={"name": "judge", "kind": "judge", "config": {"model": "j2"}})
    assert lab.post(f"/api/runs/{run_id}/score", json={"name": "judge"}).status_code == 200
    assert lab.worker.once()
    assert not lab.get(f"/api/compare?base={run_id}&candidates={run_id}&evaluator=judge").json()["calibrated"]


def label_all(lab, run_id, choose, **more):
    asked = {"criterion": "faithful", "labeler": "me"} | more
    seen = []
    while (found := lab.get("/api/labels/next", params={"run_id": run_id} | asked).json())["next"]:
        shown = found["next"]
        seen.append(shown)
        lab.post("/api/labels", json={"output_id": shown["output_id"], "value": choose(shown)} | asked)
    return seen


def test_labels_are_blind_and_split(lab, clean):
    run_id = start(lab, "small")
    wrong = iter(range(1000))
    seen = label_all(lab, run_id, lambda o: (o["text"] == "good") != (next(wrong) % 6 == 0))
    assert len(seen) == 60 and set(seen[0]) == {"output_id", "text", "input"}
    found = lab.get(f"/api/agreement?run_id={run_id}&criterion=faithful&labeler=me").json()
    assert sum(found["labels"].values()) == 60 and found["labels"]["test"] > found["labels"]["dev"] > 0
    judge = found["judges"]["judge"]
    assert judge["dev"]["n"] + judge["test"]["n"] == 60
    assert found["self"] is None

    second = {"run_id": run_id, "criterion": "faithful", "labeler": "me", "round": 2}
    assert lab.get("/api/labels/next", params=second).json()["total"] == 0
    with clean.connection() as db:
        db.execute("UPDATE label SET created = now() - interval '4 days'")
    assert len(label_all(lab, run_id, lambda o: o["text"] == "good", round=2)) == 40
    assert lab.get(f"/api/agreement?run_id={run_id}&criterion=faithful&labeler=me").json()["self"]["n"] == 40
    assert lab.delete("/api/labels/last", params=second).json()["ok"]


def test_related_cases_go_to_the_same_side():
    sides = {store.split_of({"id": str(i), "group": "g"}) for i in range(20)}
    assert len(sides) == 1
    many = [store.split_of({"id": str(i), "group": ""}) for i in range(3000)]
    assert 0.29 < many.count("dev") / 3000 < 0.38


def test_a_failed_model_is_a_failed_run_or_a_noted_case(lab):
    lab.post("/api/prompts", json={"name": "p", "text": "boom"})
    run_id = start(lab, "small", ["good"])
    listed = next(r for r in lab.get("/api/runs").json() if r["id"] == run_id)
    assert listed["status"] == "failed" and "down" in listed["error"]


def test_a_job_survives_a_dead_worker(lab, clean):
    body = {"dataset": "d", "prompt": "p", "model": "smart", "evaluators": ["good"]}
    run_id = lab.post("/api/runs", json=body).json()["id"]
    assert lab.worker.take()["attempts"] == 1
    assert not lab.worker.once()
    with clean.connection() as db:
        db.execute("UPDATE job SET seen = now() - interval '3 minutes'")
    assert lab.worker.once()
    assert lab.get(f"/api/runs/{run_id}").json()["status"] == "done"


def test_two_workers_never_take_the_same_job(lab, clean):
    for _ in range(10):
        lab.post("/api/runs", json={"dataset": "d", "prompt": "p", "model": "smart", "evaluators": ["good"]})
    taken = []

    def take():
        while job := Worker(clean, sums).take():
            taken.append(job["id"])

    threads = [threading.Thread(target=take) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(taken) == len(set(taken)) == 10


def test_content_expires_and_numbers_stay(api, clean):
    send(api, span(), llm(input="q", output="a"))
    with clean.connection() as db:
        db.execute("UPDATE payload SET created = now() - interval '31 days'")
    assert Worker(clean).clean() == 1
    last = api.get(f"/api/traces/{T}").json()["spans"][-1]
    assert last["input"] is None and last["input_tokens"] == 1000


def test_evaluator_mistakes_are_explained(api):
    for bad in ({"kind": "magic"}, {"kind": "rule"}, {"kind": "rule", "config": {"checks": [{}]}}, {"kind": "judge"}):
        assert api.post("/api/evaluators", json={"name": "x"} | bad).status_code == 422
    assert Evaluator("x", "judge", {"model": "m"}).sha


def test_the_real_sdk_against_the_real_server(clean):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(clean), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.01)
    client = Client("neo", f"http://127.0.0.1:{port}", capture=True, version="2", every=0.05)

    def speak(parent):
        with attach(parent), client.span("speak"):
            client.start("ollama.chat", "llm", provider="ollama", model="q", input="hola").end(output="sí 😀")

    for _ in range(300):
        with client.trace("turn"):
            t = threading.Thread(target=speak, args=(current(),))
            t.start()
            t.join()
    assert client.flush(20) and client.dropped == 0 and client.sent == 900
    api = TestClient(create_app(clean), base_url="http://localhost")
    found = api.get("/api/overview").json()
    assert found["traces"] == 300 and found["models"][0]["calls"] == 300
    first = api.get("/api/traces?limit=1").json()[0]
    spans = api.get(f"/api/traces/{first['id']}").json()["spans"]
    assert [s["name"] for s in spans] == ["turn", "speak", "ollama.chat"] and spans[2]["output"] == "sí 😀"
    client.close()
    server.should_exit = True
