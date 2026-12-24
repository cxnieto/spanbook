"""Datasets, prompts, evaluators and runs. Versions are never edited: the same content is the same version."""

from __future__ import annotations

import hashlib

from psycopg import Connection
from psycopg.types.json import Jsonb
from spanbook.evals import Evaluator, sha
from spanbook.evals.runs import FORMAT, Prompt, SuiteError, clean_items, dataset_sha

from .db import one, rows
from .ingest import clean


class Missing(LookupError):
    pass


def save_version(db: Connection, name: str, items: list[dict], note: str = "") -> dict:
    items = clean_items(clean(items))
    key = dataset_sha(items)
    db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"dataset {name}",))
    if found := one(db, "SELECT * FROM dataset_version WHERE name = %s AND sha = %s", name, key):
        return found | {"new": False}
    version = one(
        db,
        """INSERT INTO dataset_version (name, number, sha, note) SELECT %s, coalesce(max(number), 0) + 1, %s, %s
        FROM dataset_version WHERE name = %s RETURNING *""",
        *(name, key, note, name),
    )
    keys = [sha(i) for i in items]
    with db.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO dataset_item VALUES (%s, %s) ON CONFLICT DO NOTHING",
            [(k, Jsonb(i)) for k, i in zip(keys, items, strict=True)],
        )
        cursor.executemany(
            "INSERT INTO dataset_version_item VALUES (%s, %s, %s)", [(version["id"], n, k) for n, k in enumerate(keys)]
        )
    return version | {"new": True}


def items_of(db: Connection, version_id: int) -> list[dict]:
    found = rows(
        db,
        """SELECT body FROM dataset_version_item v JOIN dataset_item i ON i.sha = v.item_sha
        WHERE version_id = %s ORDER BY position""",
        version_id,
    )
    return [r["body"] for r in found]


def version_of(db: Connection, name: str, number: int | None = None) -> dict:
    found = one(
        db,
        """SELECT * FROM dataset_version WHERE name = %s AND (%s::int IS NULL OR number = %s)
        ORDER BY number DESC LIMIT 1""",
        *(name, number, number),
    )
    if not found:
        raise Missing(f"there is no dataset {name!r}" + (f" version {number}" if number else ""))
    return found


def save_prompt(db: Connection, prompt: Prompt) -> str:
    p = clean(prompt.as_dict())
    db.execute(
        "INSERT INTO prompt (name, sha, text, system, temperature, max_tokens) VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (p["name"], p["sha"], p["text"], p["system"], p["temperature"], p["max_tokens"]),
    )
    return p["sha"]


def prompt_of(db: Connection, name: str, key: str | None = None) -> Prompt:
    found = one(
        db,
        "SELECT * FROM prompt WHERE name = %s AND (%s::text IS NULL OR sha = %s) ORDER BY created DESC LIMIT 1",
        *(name, key, key),
    )
    if not found:
        raise Missing(f"there is no prompt {name!r}")
    return Prompt(found["name"], found["text"], found["system"], found["temperature"], found["max_tokens"])


def save_evaluator(db: Connection, e: Evaluator) -> str:
    db.execute(
        "INSERT INTO evaluator (name, sha, kind, config) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (e.name, e.sha, e.kind, Jsonb(e.config)),
    )
    return e.sha


def evaluator_of(db: Connection, name: str, key: str | None = None) -> Evaluator:
    found = one(
        db,
        "SELECT * FROM evaluator WHERE name = %s AND (%s::text IS NULL OR sha = %s) ORDER BY created DESC LIMIT 1",
        *(name, key, key),
    )
    if not found:
        raise Missing(f"there is no evaluator {name!r}")
    return Evaluator(found["name"], found["kind"], found["config"])


def new_run(db: Connection, version_id: int, prompt: Prompt, model: str, evaluators: list[Evaluator], **more) -> int:
    key = save_prompt(db, prompt)
    values = {"status": "queued", "version_id": version_id, "prompt_name": prompt.name, "prompt_sha": key}
    values |= {"model": model, "repeat": 1, **more}
    names, marks = ", ".join(values), ", ".join(["%s"] * len(values))
    run_id = one(db, f"INSERT INTO run ({names}) VALUES ({marks}) RETURNING id", *values.values())["id"]
    for e in evaluators:
        attach_evaluator(db, run_id, e)
    return run_id


def attach_evaluator(db: Connection, run_id: int, e: Evaluator) -> None:
    db.execute(
        "INSERT INTO run_evaluator VALUES (%s, %s, %s) ON CONFLICT (run_id, name) DO UPDATE SET sha = excluded.sha",
        (run_id, e.name, save_evaluator(db, e)),
    )


def save_scores(db: Connection, scores: list[tuple[int, str, float | None, str]]) -> None:
    with db.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO score VALUES (%s, %s, %s, %s) ON CONFLICT (output_id, evaluator) DO UPDATE "
            "SET value = excluded.value, reason = excluded.reason",
            clean([list(s) for s in scores]),
        )


def save_outputs(db: Connection, run_id: int, outputs: list[dict]) -> None:
    db.execute("DELETE FROM output WHERE run_id = %s", (run_id,))
    scores = []
    for o in clean(outputs):
        output_id = one(
            db,
            """INSERT INTO output (run_id, item, sample, text, error, ms, input_tokens, output_tokens, cost_pico, meta)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            *(run_id, o["item"], o["sample"], o["text"], o.get("error"), o.get("ms")),
            *(o.get("input_tokens"), o.get("output_tokens"), o.get("cost_pico"), Jsonb(o.get("meta") or {})),
        )["id"]
        scores += [(output_id, name, s["value"], s.get("reason") or "") for name, s in o["scores"].items()]
    save_scores(db, scores)


def import_run(db: Connection, run: dict) -> int:
    """Takes a file made by `spanbook run`. The hashes are calculated again, not believed."""
    if run.get("format") != FORMAT:
        raise SuiteError(f"this is not a {FORMAT} file")
    try:
        p = run["prompt"]
        prompt = Prompt(p["name"], p["text"], p["system"], p["temperature"], p["max_tokens"])
        evaluators = [Evaluator(e["name"], e["kind"], e["config"]) for e in run["evaluators"]]
        version = save_version(db, run["dataset"]["name"], run["items"], "imported with a run")
        if version["sha"] != run["dataset"]["sha"]:
            raise SuiteError("the items are not the ones the run says it used")
        run_id = new_run(
            *(db, version["id"], prompt, run["model"], evaluators),
            status="done",
            repeat=run["repeat"],
            commit=run["commit"],
            machine=run["machine"],
            started=run["started"],
            progress=len(run["outputs"]),
        )
        save_outputs(db, run_id, run["outputs"])
    except SuiteError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise SuiteError(f"the file is not a good run: {type(e).__name__} {e}") from e
    return run_id


def export_run(db: Connection, run_id: int, ids: bool = False) -> dict:
    """The same shape as the file of `spanbook run`."""
    run = one(
        db,
        """SELECT r.*, v.name AS dataset, v.sha AS dataset_sha, v.number FROM run r
        JOIN dataset_version v ON v.id = r.version_id WHERE r.id = %s""",
        run_id,
    )
    if not run:
        raise Missing(f"there is no run {run_id}")
    evaluators = rows(
        db,
        "SELECT name, kind, config, sha FROM run_evaluator JOIN evaluator USING (name, sha) "
        "WHERE run_id = %s ORDER BY name",
        run_id,
    )
    outputs = rows(
        db,
        """SELECT o.*, coalesce((SELECT jsonb_object_agg(evaluator, jsonb_build_object('value', value, 'reason',
        reason)) FROM score WHERE output_id = o.id), '{}') AS scores FROM output o WHERE run_id = %s ORDER BY id""",
        run_id,
    )
    for o in outputs:
        del o["run_id"]
        if not ids:
            del o["id"]
    return {
        "format": FORMAT,
        "dataset": {"name": run["dataset"], "sha": run["dataset_sha"], "number": run["number"]},
        "prompt": prompt_of(db, run["prompt_name"], run["prompt_sha"]).as_dict(),
        "model": run["model"],
        "repeat": run["repeat"],
        "evaluators": evaluators,
        "started": run["started"].isoformat() if run["started"] else None,
        "commit": run["commit"],
        "machine": run["machine"],
        "items": items_of(db, run["version_id"]),
        "outputs": outputs,
    }


def split_of(item: dict) -> str:
    """One third to adjust the judge, two thirds to measure it. Related cases always go to the same side."""
    key = item.get("group") or item["id"]
    return "dev" if hashlib.sha256(key.encode()).digest()[0] % 3 == 0 else "test"
