"""The HTTP side: spans come in at /v1/spans, and the panel uses /api."""

from __future__ import annotations

import hmac
import json
import os
import random
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field, ValidationError
from spanbook.evals import Evaluator
from spanbook.evals.runs import Prompt, SuiteError
from spanbook.evals.stats import NotComparable, calibrate, compare, corrected_rate, holm
from starlette.concurrency import run_in_threadpool

from . import store
from .db import migrate, one, rows
from .db import pool as open_pool
from .ingest import Batch
from .ingest import store as store_spans

MAX_BODY = 50_000_000
WEB = Path(os.environ.get("SPANBOOK_WEB", Path(__file__).with_name("web")))
REPEAT_AFTER_DAYS, REPEAT_SIZE = 3, 40


class Name(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class VersionIn(BaseModel):
    items: list[dict]
    note: str = ""


class PromptIn(Name):
    text: str = Field(min_length=1)
    system: str = ""
    temperature: float = Field(default=0, ge=0, le=2)
    max_tokens: int = Field(default=400, gt=0, le=32000)


class EvaluatorIn(Name):
    kind: str
    config: dict[str, Any] = {}


class PriceIn(BaseModel):
    model: str = Field(min_length=1)
    since: date
    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cached: float | None = Field(default=None, ge=0)
    source: str = Field(min_length=1)


class RunIn(BaseModel):
    dataset: str
    number: int | None = None
    prompt: str
    model: str = Field(min_length=1)
    evaluators: list[str] = Field(min_length=1)
    repeat: int = Field(default=1, ge=1, le=20)


class LabelIn(BaseModel):
    output_id: int
    criterion: str
    labeler: str = Field(min_length=1)
    round: Literal[1, 2] = 1
    value: bool


class CalibrationIn(BaseModel):
    run_id: int
    evaluator: str
    criterion: str
    labeler: str


def create_app(pool: ConnectionPool | None = None) -> FastAPI:
    own = pool is None
    pool = pool or open_pool()
    migrate(pool)
    key = os.environ.get("SPANBOOK_KEY", "")
    hosts = {"127.0.0.1", "localhost", "[::1]", *filter(None, os.environ.get("SPANBOOK_HOSTS", "").split(","))}

    @asynccontextmanager
    async def life(_: FastAPI):
        yield
        if own:
            pool.close()

    app = FastAPI(title="spanbook", lifespan=life, docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.middleware("http")
    async def guard(request: Request, go):
        """There is no login, so other web pages must not be able to use the browser to get in."""
        host = request.headers.get("host", "")
        name = host.split("]")[0] + "]" if host.startswith("[") else host.split(":")[0]
        if name not in hosts:
            return JSONResponse({"error": "unknown host, add it to SPANBOOK_HOSTS"}, 421)
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return JSONResponse({"error": "the request is too big"}, 413)
        path = request.url.path
        if path.startswith("/api/") and request.method not in ("GET", "HEAD") and "x-spanbook" not in request.headers:
            return JSONResponse({"error": "changes need the header X-Spanbook"}, 403)
        if path.startswith("/v1/") and key:
            given = request.headers.get("authorization", "").removeprefix("Bearer ")
            if not hmac.compare_digest(given.encode(), key.encode()):
                return JSONResponse({"error": "wrong key"}, 401)
        return await go(request)

    @app.exception_handler(store.Missing)
    async def missing(_, e):
        return JSONResponse({"error": str(e)}, 404)

    @app.exception_handler(SuiteError)
    @app.exception_handler(NotComparable)
    async def refused(_, e):
        return JSONResponse({"error": str(e)}, 422)

    @app.post("/v1/spans")
    async def spans(request: Request) -> dict:
        try:
            body = json.loads(await request.body())
        except ValueError:
            return JSONResponse({"error": "the body is not JSON"}, 422)

        def save() -> dict:
            with pool.connection() as db:
                return store_spans(db, Batch.model_validate(body))

        try:
            return await run_in_threadpool(save)
        except ValidationError as e:
            return JSONResponse({"error": e.errors(include_context=False, include_input=False)}, 422)

    @app.get("/api/health")
    def health() -> dict:
        with pool.connection() as db:
            waiting = one(db, "SELECT count(*) AS n FROM job")["n"]
        return {"ok": True, "jobs": waiting}

    @app.get("/api/overview")
    def overview(hours: float = 24, app_name: str | None = None) -> dict:
        since = datetime.now(UTC) - timedelta(hours=min(max(hours, 0.1), 24 * 365))
        who = (since, app_name, app_name)
        bars = 48
        width = (datetime.now(UTC) - since) / bars
        with pool.connection() as db:
            traces = one(
                db,
                """SELECT count(*) AS traces, count(*) FILTER (WHERE status = 'error') AS errors,
                count(*) FILTER (WHERE status = 'cut') AS cut,
                percentile_disc(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,
                percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms
                FROM trace WHERE start > %s AND (%s::text IS NULL OR app = %s)""",
                *who,
            )
            models = rows(
                db,
                """SELECT model, count(*) AS calls, count(*) FILTER (WHERE s.status = 'error') AS errors,
                sum(input_tokens)::bigint AS input_tokens, sum(output_tokens)::bigint AS output_tokens,
                count(*) FILTER (WHERE output_tokens IS NULL) AS unknown_tokens,
                sum(cost_pico)::float / 1e12 AS usd, count(*) FILTER (WHERE cost_pico IS NULL) AS unknown_cost,
                percentile_disc(0.5) WITHIN GROUP (ORDER BY s.duration_ms) AS p50_ms,
                percentile_disc(0.95) WITHIN GROUP (ORDER BY s.duration_ms) AS p95_ms,
                percentile_disc(0.5) WITHIN GROUP (ORDER BY ttft_ms) AS ttft_p50_ms
                FROM span s JOIN trace t ON t.id = s.trace_id
                WHERE s.kind = 'llm' AND s.start > %s AND (%s::text IS NULL OR app = %s)
                GROUP BY model ORDER BY calls DESC""",
                *who,
            )
            stages = rows(
                db,
                """SELECT s.name, s.kind, count(*) AS calls,
                percentile_disc(0.5) WITHIN GROUP (ORDER BY s.duration_ms) AS p50_ms,
                percentile_disc(0.95) WITHIN GROUP (ORDER BY s.duration_ms) AS p95_ms
                FROM span s JOIN trace t ON t.id = s.trace_id
                WHERE s.parent_id IS NOT NULL AND s.start > %s AND (%s::text IS NULL OR app = %s)
                GROUP BY s.name, s.kind ORDER BY p50_ms DESC LIMIT 20""",
                *who,
            )
            line = rows(
                db,
                """SELECT least(%s, floor(extract(epoch FROM start - %s) / %s))::int AS bar, count(*) AS total,
                count(*) FILTER (WHERE status = 'error') AS errors
                FROM trace WHERE start > %s AND (%s::text IS NULL OR app = %s) GROUP BY bar""",
                *(bars - 1, since, width.total_seconds(), *who),
            )
            lost = one(
                db,
                """SELECT coalesce(sum(spans), 0)::int AS n FROM loss
                WHERE at > %s AND (%s::text IS NULL OR app = %s)""",
                *who,
            )
            apps = rows(db, "SELECT DISTINCT app FROM trace ORDER BY app")
        timeline = [{"at": since + width * i, "total": 0, "errors": 0} for i in range(bars)]
        for r in line:
            timeline[max(0, r["bar"])] |= {"total": r["total"], "errors": r["errors"]}
        more = {"models": models, "stages": stages, "timeline": timeline, "lost": lost["n"]}
        return traces | more | {"apps": [a["app"] for a in apps]}

    @app.get("/api/traces")
    def traces(
        app_name: str | None = None,
        status: str | None = None,
        q: str | None = None,
        before: datetime | None = None,
        limit: int = 50,
    ) -> list[dict]:
        with pool.connection() as db:
            return rows(
                db,
                """SELECT t.*, x.* FROM (SELECT * FROM trace WHERE (%s::text IS NULL OR app = %s)
                AND (%s::text IS NULL OR status = %s) AND (%s::timestamptz IS NULL OR start < %s)
                AND (%s::text IS NULL OR id = %s OR session = %s OR strpos(lower(name), lower(%s)) > 0)
                ORDER BY start DESC, id LIMIT %s) t
                CROSS JOIN LATERAL (SELECT count(*) AS spans, count(*) FILTER (WHERE kind = 'llm') AS llm_calls,
                sum(input_tokens)::bigint AS input_tokens, sum(output_tokens)::bigint AS output_tokens,
                sum(cost_pico)::float / 1e12 AS usd,
                count(*) FILTER (WHERE kind = 'llm' AND cost_pico IS NULL) AS unknown_cost
                FROM span WHERE trace_id = t.id) x ORDER BY t.start DESC, t.id""",
                *(app_name, app_name, status, status, before, before, q, q, q, q, min(max(limit, 1), 200)),
            )

    @app.get("/api/traces/{trace_id}")
    def trace(trace_id: str) -> dict:
        with pool.connection() as db:
            found = one(db, "SELECT * FROM trace WHERE id = %s", trace_id)
            if not found:
                raise store.Missing("there is no trace with that id")
            spans = rows(
                db,
                """SELECT s.*, s.cost_pico::float / 1e12 AS usd, p.input, p.output
                FROM span s LEFT JOIN payload p USING (trace_id, span_id) WHERE trace_id = %s
                ORDER BY s.start, s.duration_ms DESC""",
                trace_id,
            )
        return found | {"spans": spans}

    @app.get("/api/prices")
    def prices() -> list[dict]:
        with pool.connection() as db:
            return rows(
                db,
                "SELECT model, since, input::float, output::float, cached::float, source FROM price "
                "ORDER BY model, since DESC",
            )

    @app.post("/api/prices")
    def add_price(body: PriceIn) -> dict:
        """Counts for the spans that arrive from now on. Costs already saved don't change."""
        with pool.connection() as db:
            db.execute(
                "INSERT INTO price VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (model, since) DO UPDATE SET "
                "input = excluded.input, output = excluded.output, cached = excluded.cached, source = excluded.source",
                (body.model, body.since, str(body.input), str(body.output))
                + (None if body.cached is None else str(body.cached), body.source),
            )
        return {"ok": True}

    @app.get("/api/datasets")
    def datasets() -> list[dict]:
        with pool.connection() as db:
            return rows(
                db,
                """SELECT v.*, (SELECT count(*) FROM dataset_version_item WHERE version_id = v.id) AS items
                FROM dataset_version v ORDER BY name, number DESC""",
            )

    @app.get("/api/datasets/{name}")
    def dataset(name: str, number: int | None = None) -> dict:
        with pool.connection() as db:
            version = store.version_of(db, name, number)
            return version | {"items": store.items_of(db, version["id"])}

    @app.post("/api/datasets/{name}/versions")
    def add_version(name: str, body: VersionIn) -> dict:
        with pool.connection() as db:
            return store.save_version(db, name, body.items, body.note)

    @app.post("/api/datasets/{name}/items")
    def add_item(name: str, item: dict) -> dict:
        """A new version with one more item. Used to turn a trace into a test."""
        with pool.connection() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"dataset {name}",))
            try:
                items = store.items_of(db, store.version_of(db, name)["id"])
            except store.Missing:
                items = []
            return store.save_version(db, name, [*items, item], f"added {item.get('id', 'an item')}")

    @app.get("/api/prompts")
    def prompts() -> list[dict]:
        with pool.connection() as db:
            return rows(db, "SELECT * FROM prompt ORDER BY name, created DESC")

    @app.post("/api/prompts")
    def add_prompt(body: PromptIn) -> dict:
        with pool.connection() as db:
            return {"sha": store.save_prompt(db, Prompt(**body.model_dump()))}

    @app.get("/api/evaluators")
    def evaluators() -> list[dict]:
        with pool.connection() as db:
            return rows(
                db,
                """SELECT e.*, (SELECT result FROM calibration c WHERE c.evaluator_sha = e.sha AND c.evaluator = e.name
                ORDER BY id DESC LIMIT 1) AS calibration FROM evaluator e ORDER BY name, created DESC""",
            )

    @app.post("/api/evaluators")
    def add_evaluator(body: EvaluatorIn) -> dict:
        with pool.connection() as db:
            return {"sha": store.save_evaluator(db, _evaluator(body))}

    @app.get("/api/runs")
    def runs(limit: int = 100) -> list[dict]:
        with pool.connection() as db:
            return rows(
                db,
                """SELECT r.*, v.name AS dataset, v.number, v.sha AS dataset_sha,
                (SELECT count(*) FROM dataset_version_item WHERE version_id = v.id) * r.repeat AS total,
                (SELECT count(*) FROM output WHERE run_id = r.id AND error IS NOT NULL) AS errors,
                (SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY ms) FROM output WHERE run_id = r.id) AS p50_ms,
                (SELECT sum(cost_pico)::float / 1e12 FROM output WHERE run_id = r.id) AS usd,
                (SELECT jsonb_agg(jsonb_build_object('name', e.name, 'sha', e.sha, 'mean', x.mean, 'n', x.n,
                'unknown', x.unknown) ORDER BY e.name) FROM run_evaluator e
                CROSS JOIN LATERAL (SELECT avg(value) AS mean, count(value) AS n, count(*) - count(value) AS unknown
                FROM score s JOIN output o ON o.id = s.output_id
                WHERE o.run_id = r.id AND s.evaluator = e.name) x WHERE e.run_id = r.id) AS scores
                FROM run r JOIN dataset_version v ON v.id = r.version_id ORDER BY r.id DESC LIMIT %s""",
                min(max(limit, 1), 500),
            )

    @app.post("/api/runs")
    def add_run(body: RunIn) -> dict:
        with pool.connection() as db:
            version = store.version_of(db, body.dataset, body.number)
            chosen = [store.evaluator_of(db, e) for e in dict.fromkeys(body.evaluators)]
            prompt = store.prompt_of(db, body.prompt)
            run_id = store.new_run(db, version["id"], prompt, body.model, chosen, repeat=body.repeat)
            db.execute("INSERT INTO job (kind, run_id) VALUES ('run', %s)", (run_id,))
        return {"id": run_id}

    @app.post("/api/runs/import")
    async def add_done_run(request: Request) -> dict:
        try:
            body = json.loads(await request.body())
        except ValueError as e:
            raise SuiteError("the file is not JSON") from e
        if not isinstance(body, dict):
            raise SuiteError("the file is not a run")

        def save() -> int:
            with pool.connection() as db:
                return store.import_run(db, body)

        return {"id": await run_in_threadpool(save)}

    @app.get("/api/runs/{run_id}")
    def run(run_id: int) -> dict:
        with pool.connection() as db:
            state = one(db, "SELECT id, status, error, progress FROM run WHERE id = %s", run_id)
            return store.export_run(db, run_id, ids=True) | (state or {})

    @app.get("/api/runs/{run_id}/export")
    def export(run_id: int) -> JSONResponse:
        with pool.connection() as db:
            body = store.export_run(db, run_id)
        return JSONResponse(body, headers={"Content-Disposition": f'attachment; filename="run-{run_id}.json"'})

    @app.post("/api/runs/{run_id}/score")
    def score(run_id: int, body: Name) -> dict:
        """Asks the worker to score a finished run with one more evaluator, or with its new version."""
        with pool.connection() as db:
            found = one(db, "SELECT status FROM run WHERE id = %s", run_id)
            if not found or found["status"] != "done":
                raise store.Missing("there is no finished run with that id")
            db.execute(
                "INSERT INTO job (kind, run_id, body) VALUES ('score', %s, %s)",
                (run_id, Jsonb({"evaluator": store.evaluator_of(db, body.name).name})),
            )
        return {"ok": True}

    @app.get("/api/compare")
    def compare_runs(base: int, candidates: str, evaluator: str) -> dict:
        try:
            ids = [int(i) for i in candidates.split(",")]
        except ValueError as e:
            raise SuiteError("candidates has to be a list of run numbers") from e
        with pool.connection() as db:
            first, others = store.export_run(db, base), [store.export_run(db, i) for i in ids]
            version = next((e["sha"] for e in first["evaluators"] if e["name"] == evaluator), None)
            matrix = one(
                db,
                "SELECT result FROM calibration WHERE evaluator = %s AND evaluator_sha = %s ORDER BY id DESC LIMIT 1",
                *(evaluator, version),
            )
        results = [compare(first, other, evaluator) for other in others]
        fixed = holm([r.p_two_sided for r in results])
        out = [
            r.as_dict() | {"id": i, "p_corrected": p, "verdict": r.verdict(p=p)}
            for i, r, p in zip(ids, results, fixed, strict=True)
        ]
        is_judge = any(e["name"] == evaluator and e["kind"] == "judge" for e in first["evaluators"])
        real = {}
        if matrix:
            for i, r in zip([base, *ids], [first, *others], strict=True):
                values = [(o["scores"].get(evaluator) or {}).get("value") for o in r["outputs"]]
                known = [v for v in values if v is not None]
                real[i] = corrected_rate(round(sum(known)), len(known), matrix["result"]["matrix"])
        return {"base": base, "results": out, "judge": is_judge, "calibrated": bool(matrix), "corrected": real}

    @app.get("/api/labels/next")
    def next_label(run_id: int, criterion: str, labeler: str, round: int = Query(1, ge=1, le=2)) -> dict:
        """One output to label, without the model that wrote it or the scores it got, in an order that is not a hint."""
        with pool.connection() as db:
            run = store.export_run(db, run_id, ids=True)
            labels = rows(
                db,
                """SELECT l.* FROM label l JOIN output o ON o.id = l.output_id
                WHERE o.run_id = %s AND criterion = %s AND labeler = %s""",
                *(run_id, criterion, labeler),
            )
        done = {(x["output_id"], x["round"]) for x in labels}
        todo = [o for o in run["outputs"] if o["error"] is None]
        random.Random(f"{criterion} {round}").shuffle(todo)
        if round == 2:
            limit = datetime.now(UTC) - timedelta(days=REPEAT_AFTER_DAYS)
            old = {x["output_id"] for x in labels if x["round"] == 1 and x["created"] < limit}
            again = {x["output_id"] for x in labels if x["round"] == 2}
            todo = [o for o in todo if o["id"] in old | again]
            todo.sort(key=lambda o: o["id"] not in again)
            todo = todo[:REPEAT_SIZE]
        left = [o for o in todo if (o["id"], round) not in done]
        items = {i["id"]: i for i in run["items"]}
        shown = left and {"output_id": left[0]["id"], "text": left[0]["text"], "input": items[left[0]["item"]]["input"]}
        return {"done": len(todo) - len(left), "total": len(todo), "next": shown or None}

    @app.post("/api/labels")
    def add_label(body: LabelIn) -> dict:
        with pool.connection() as db:
            found = one(db, "SELECT run_id, item FROM output WHERE id = %s", body.output_id)
            if not found:
                raise store.Missing("there is no output with that id")
            version = one(db, "SELECT version_id FROM run WHERE id = %s", found["run_id"])["version_id"]
            item = next(i for i in store.items_of(db, version) if i["id"] == found["item"])
            db.execute(
                """INSERT INTO label (output_id, criterion, labeler, round, value, split)
                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (output_id, criterion, labeler, round)
                DO UPDATE SET value = excluded.value""",
                (body.output_id, body.criterion, body.labeler, body.round, body.value, store.split_of(item)),
            )
        return {"ok": True}

    @app.delete("/api/labels/last")
    def undo_label(run_id: int, criterion: str, labeler: str) -> dict:
        with pool.connection() as db:
            gone = db.execute(
                """DELETE FROM label WHERE (output_id, criterion, labeler, round) = (SELECT output_id, criterion,
                labeler, round FROM label JOIN output o ON o.id = output_id WHERE o.run_id = %s AND criterion = %s
                AND labeler = %s ORDER BY label.created DESC LIMIT 1)""",
                (run_id, criterion, labeler),
            ).rowcount
        return {"ok": bool(gone)}

    @app.get("/api/agreement")
    def agreement(run_id: int, criterion: str, labeler: str) -> dict:
        """How each judge of the run does on both splits, and how much the person agrees with themselves."""
        with pool.connection() as db:
            return _agreement(db, run_id, criterion, labeler)

    @app.post("/api/calibrations")
    def add_calibration(body: CalibrationIn) -> dict:
        with pool.connection() as db:
            found = _agreement(db, body.run_id, body.criterion, body.labeler)["judges"].get(body.evaluator)
            if not found or not found["test"]:
                raise store.Missing("there are no test labels for that evaluator")
            result = found["test"] | {"evaluator": body.evaluator, "evaluator_sha": found["sha"]}
            result |= {"criterion": body.criterion, "run_id": body.run_id, "labeler": body.labeler}
            db.execute(
                "INSERT INTO calibration (evaluator, evaluator_sha, criterion, run_id, result) "
                "VALUES (%s, %s, %s, %s, %s)",
                (body.evaluator, found["sha"], body.criterion, body.run_id, Jsonb(result)),
            )
        return result

    if WEB.is_dir():
        app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def page(path: str) -> FileResponse:
            if path.startswith(("api/", "v1/")):
                raise store.Missing("there is nothing at that address")
            return FileResponse(WEB / "index.html")

    return app


def _evaluator(body: EvaluatorIn) -> Evaluator:
    try:
        return Evaluator(body.name, body.kind, body.config)
    except (ValueError, TypeError, StopIteration) as e:
        raise SuiteError(str(e)) from e


def _agreement(db, run_id: int, criterion: str, labeler: str) -> dict:
    labels = rows(
        db,
        """SELECT l.output_id, l.round, l.value, l.split FROM label l JOIN output o ON o.id = l.output_id
        WHERE o.run_id = %s AND criterion = %s AND labeler = %s""",
        *(run_id, criterion, labeler),
    )
    scores = rows(
        db,
        """SELECT s.output_id, s.evaluator, s.value, e.sha FROM score s JOIN output o ON o.id = s.output_id
        JOIN run_evaluator e ON e.run_id = o.run_id AND e.name = s.evaluator WHERE o.run_id = %s""",
        run_id,
    )
    first = {x["output_id"]: x for x in labels if x["round"] == 1}
    second = {x["output_id"]: x["value"] for x in labels if x["round"] == 2}
    judges: dict[str, dict] = {}
    for s in scores:
        entry = judges.setdefault(s["evaluator"], {"sha": s["sha"], "dev": [], "test": [], "unknown": 0})
        if label := first.get(s["output_id"]):
            if s["value"] is None:
                entry["unknown"] += 1
            else:
                entry[label["split"]].append((label["value"], s["value"] >= 0.5))
    for entry in judges.values():
        for split in ("dev", "test"):
            entry[split] = calibrate(entry[split]) if entry[split] else None
    pairs = [(first[i]["value"], v) for i, v in second.items() if i in first]
    counts = {s: sum(x["split"] == s for x in first.values()) for s in ("dev", "test")}
    return {"labels": counts, "judges": judges, "self": calibrate(pairs) if pairs else None}
