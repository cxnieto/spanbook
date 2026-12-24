"""Takes jobs from Postgres, one at a time: runs experiments, scores them, and deletes old content."""

from __future__ import annotations

import logging
import os
import signal
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from psycopg_pool import ConnectionPool
from spanbook.env import machine
from spanbook.evals.evaluators import Evaluator
from spanbook.evals.model import Model
from spanbook.evals.runs import execute

from . import store
from .db import one

log = logging.getLogger("spanbook.worker")
LEASE = "2 minutes"
ATTEMPTS = 3


def servers() -> dict[str, tuple[str, str]]:
    """Addresses come only from the environment, so that nobody can point the worker somewhere else from the panel."""
    llm = os.environ.get("SPANBOOK_LLM_URL", "http://localhost:11434/v1"), os.environ.get("SPANBOOK_LLM_KEY", "")
    judge = os.environ.get("SPANBOOK_JUDGE_URL") or llm[0], os.environ.get("SPANBOOK_JUDGE_KEY") or llm[1]
    return {"llm": llm, "judge": judge}


def make_model(kind: str, name: str) -> Model:
    return Model(name, *servers()[kind])


class Worker:
    def __init__(self, pool: ConnectionPool, model: Callable[[str, str], Callable] = make_model):
        self.pool, self.model, self.stop = pool, model, threading.Event()
        self.keep_days = int(os.environ.get("SPANBOOK_KEEP_DAYS", "30"))
        self.workers = int(os.environ.get("SPANBOOK_PARALLEL", "2"))
        self._cleaned = 0.0

    def take(self) -> dict | None:
        """A job that nobody has, or whose worker has given no signs of life for a while."""
        with self.pool.connection() as db:
            return one(
                db,
                f"""UPDATE job SET seen = now(), attempts = attempts + 1 WHERE id = (SELECT id FROM job
                WHERE seen IS NULL OR seen < now() - interval '{LEASE}' ORDER BY id
                FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *""",
            )

    def once(self) -> bool:
        job = self.take()
        if job is None:
            return False
        done = threading.Event()
        beat = threading.Thread(target=self._beat, args=(job["id"], done), daemon=True)
        beat.start()
        error = None
        try:
            if job["attempts"] > ATTEMPTS:
                raise RuntimeError(f"the worker stopped {ATTEMPTS} times in the middle of this job")
            {"run": self.run, "score": self.score}[job["kind"]](job)
        except Exception as e:
            log.exception("job %s failed", job["id"])
            error = f"{type(e).__name__}: {e}"
        finally:
            done.set()
            beat.join()
        with self.pool.connection() as db:
            if error and job["kind"] == "run":
                db.execute("UPDATE run SET status = 'failed', error = %s WHERE id = %s", (error, job["run_id"]))
            elif error:
                db.execute("UPDATE run SET error = %s WHERE id = %s", (error, job["run_id"]))
            db.execute("DELETE FROM job WHERE id = %s", (job["id"],))
        return True

    def _beat(self, job_id: int, done: threading.Event) -> None:
        while not done.wait(20):
            with self.pool.connection() as db:
                db.execute("UPDATE job SET seen = now() WHERE id = %s", (job_id,))

    def _judge(self, e: Evaluator) -> Callable | None:
        return self.model("judge", e.config["model"]) if e.kind == "judge" else None

    def run(self, job: dict) -> None:
        run_id = job["run_id"]
        with self.pool.connection() as db:
            db.execute(
                "UPDATE run SET status = 'running', started = now(), progress = 0, machine = %s WHERE id = %s",
                (machine(), run_id),
            )
            plan = store.export_run(db, run_id)
            p = plan["prompt"]
            prompt = store.prompt_of(db, p["name"], p["sha"])
            price = one(
                db,
                "SELECT input::float, output::float FROM price WHERE model = %s AND since <= %s "
                "ORDER BY since DESC LIMIT 1",
                *(plan["model"], datetime.now(UTC).date()),
            )

        def progress(_: dict) -> None:
            with self.pool.connection() as db:
                db.execute("UPDATE run SET progress = progress + 1 WHERE id = %s", (run_id,))

        result = execute(
            plan["items"],
            prompt,
            [Evaluator(e["name"], e["kind"], e["config"]) for e in plan["evaluators"]],
            self.model("llm", plan["model"]),
            self._judge,
            repeat=plan["repeat"],
            workers=self.workers,
            prices=(price["input"], price["output"]) if price else None,
            done=progress,
        )
        failed = [o["error"] for o in result["outputs"] if o["error"]]
        if len(failed) == len(result["outputs"]):
            raise RuntimeError(f"no call to the model worked: {failed[0]}")
        with self.pool.connection() as db:
            store.save_outputs(db, run_id, result["outputs"])
            db.execute("UPDATE run SET status = 'done', error = NULL WHERE id = %s", (run_id,))

    def score(self, job: dict) -> None:
        with self.pool.connection() as db:
            evaluator = store.evaluator_of(db, job["body"]["evaluator"])
            run = store.export_run(db, job["run_id"], ids=True)
        items, model, scores = {i["id"]: i for i in run["items"]}, self._judge(evaluator), []
        for o in run["outputs"]:
            if o["error"] is None:
                s = evaluator.score(items[o["item"]], o, model)
                scores.append((o["id"], evaluator.name, s.value, s.reason))
        with self.pool.connection() as db:
            store.attach_evaluator(db, job["run_id"], evaluator)
            store.save_scores(db, scores)
            db.execute("UPDATE run SET error = NULL WHERE id = %s", (job["run_id"],))

    def clean(self) -> int:
        """Content expires, the numbers stay."""
        with self.pool.connection() as db:
            return db.execute(
                "DELETE FROM payload WHERE created < now() - make_interval(days => %s)", (self.keep_days,)
            ).rowcount

    def forever(self) -> None:
        while not self.stop.is_set():
            try:
                if time.monotonic() - self._cleaned > 3600 or not self._cleaned:
                    self._cleaned = time.monotonic()
                    self.clean()
                if not self.once():
                    self.stop.wait(1)
            except Exception:
                log.exception("the worker could not reach the database")
                self.stop.wait(5)


def main(pool: ConnectionPool) -> None:
    worker = Worker(pool)
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: worker.stop.set())
    log.info("ready, models at %s, judge at %s", *(url for url, _ in servers().values()))
    worker.forever()


__all__ = ["Worker", "main"]
