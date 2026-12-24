"""Stores the batches of the SDK. A bad span is refused alone, and the same batch twice changes nothing."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ValidationError

from .db import one

BIG = 2**62
Count = Field(default=None, ge=0, lt=BIG)


class SpanIn(BaseModel):
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    span_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    parent_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    name: str = Field(min_length=1, max_length=300)
    kind: Literal["trace", "llm", "tool", "retrieval", "stage"]
    status: Literal["ok", "error", "cut"]
    error: str | None = None
    session: str | None = None
    start_ns: int = Field(ge=0, lt=BIG)
    duration_ns: int = Field(ge=0, lt=BIG)
    ttft_ms: float | None = Field(default=None, ge=0)
    model: str | None = None
    provider: str | None = None
    input_tokens: int | None = Count
    output_tokens: int | None = Count
    cached_tokens: int | None = Count
    attrs: dict[str, Any] = {}
    input: Any = None
    output: Any = None


class Batch(BaseModel):
    app: str = Field(min_length=1, max_length=100)
    version: str = ""
    commit: str = ""
    dropped: int = Field(default=0, ge=0, lt=2**31)
    spans: list[dict] = Field(max_length=5000)


def clean(value: Any) -> Any:
    """Postgres can't store the character zero or half of a surrogate pair."""
    if isinstance(value, str):
        return value.replace("\0", "").encode("utf-8", "replace").decode()
    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def cost(db: Connection, span: SpanIn, day: datetime) -> int | None:
    """In millionths of a millionth of a dollar. Without a price or without tokens it is unknown, not zero."""
    if span.provider == "ollama":
        return 0
    if span.model is None or span.input_tokens is None or span.output_tokens is None:
        return None
    price = one(
        db, "SELECT * FROM price WHERE model = %s AND since <= %s ORDER BY since DESC LIMIT 1", span.model, day.date()
    )
    if price is None:
        return None
    cached = min(span.cached_tokens or 0, span.input_tokens)
    dollars = (span.input_tokens - cached) * price["input"] + span.output_tokens * price["output"]
    dollars += cached * (price["input"] if price["cached"] is None else price["cached"])
    return round(dollars * Decimal(1_000_000))


def store(db: Connection, batch: Batch) -> dict:
    good, bad = [], []
    for i, raw in enumerate(batch.spans):
        try:
            good.append(SpanIn.model_validate(clean(raw)))
        except ValidationError as e:
            bad.append({"index": i, "error": str(e.errors()[0]["msg"])})
    app, version, commit = clean([batch.app, batch.version, batch.commit])
    new = 0
    for s in sorted(good, key=lambda s: s.trace_id):
        start = datetime.fromtimestamp(s.start_ns / 1e9, UTC)
        ms = s.duration_ns / 1e6
        root = s.parent_id is None
        db.execute(
            """INSERT INTO trace AS t (id, app, version, commit, session, name, status, error, start, duration_ms)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET
            session = coalesce(excluded.session, t.session), name = coalesce(excluded.name, t.name),
            status = coalesce(excluded.status, t.status), error = coalesce(excluded.error, t.error),
            start = least(excluded.start, t.start), duration_ms = coalesce(excluded.duration_ms, t.duration_ms)""",
            (s.trace_id, app, version, commit, s.session)
            + ((s.name, s.status, s.error, start, ms) if root else (None, None, None, start, None)),
        )
        added = db.execute(
            """INSERT INTO span (trace_id, span_id, parent_id, name, kind, status, error, start, duration_ms, ttft_ms,
            model, provider, input_tokens, output_tokens, cached_tokens, cost_pico, attrs)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
            (s.trace_id, s.span_id, s.parent_id, s.name, s.kind, s.status, s.error, start, ms, s.ttft_ms)
            + (s.model, s.provider, s.input_tokens, s.output_tokens, s.cached_tokens)
            + (cost(db, s, start) if s.kind == "llm" else None, Jsonb(s.attrs)),
        ).rowcount
        new += added
        if added and (s.input is not None or s.output is not None):
            db.execute(
                "INSERT INTO payload (trace_id, span_id, input, output) VALUES (%s, %s, %s, %s)",
                (s.trace_id, s.span_id, Jsonb(s.input), Jsonb(s.output)),
            )
    if lost := batch.dropped + len(bad):
        db.execute("INSERT INTO loss (app, spans) VALUES (%s, %s)", (app, lost))
    return {"stored": new, "repeated": len(good) - new, "refused": bad}
