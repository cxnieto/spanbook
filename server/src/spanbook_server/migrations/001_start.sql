CREATE TABLE trace (
    id text PRIMARY KEY,
    app text NOT NULL,
    version text NOT NULL,
    commit text NOT NULL,
    session text,
    name text,
    status text,
    error text,
    start timestamptz NOT NULL,
    duration_ms double precision
);
CREATE INDEX trace_start ON trace (start DESC, id);
CREATE INDEX trace_session ON trace (session) WHERE session IS NOT NULL;

CREATE TABLE span (
    trace_id text NOT NULL REFERENCES trace ON DELETE CASCADE,
    span_id text NOT NULL,
    parent_id text,
    name text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL,
    error text,
    start timestamptz NOT NULL,
    duration_ms double precision NOT NULL,
    ttft_ms double precision,
    model text,
    provider text,
    input_tokens bigint,
    output_tokens bigint,
    cached_tokens bigint,
    cost_pico bigint,
    attrs jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (trace_id, span_id)
);
CREATE INDEX span_llm ON span (start) WHERE kind = 'llm';

-- Apart from the span, so that content can expire and the numbers stay.
CREATE TABLE payload (
    trace_id text NOT NULL,
    span_id text NOT NULL,
    input jsonb,
    output jsonb,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (trace_id, span_id),
    FOREIGN KEY (trace_id, span_id) REFERENCES span ON DELETE CASCADE
);
CREATE INDEX payload_created ON payload (created);

CREATE TABLE loss (at timestamptz NOT NULL DEFAULT now(), app text NOT NULL, spans integer NOT NULL);

CREATE TABLE price (
    model text NOT NULL,
    since date NOT NULL,
    input numeric NOT NULL CHECK (input >= 0),
    output numeric NOT NULL CHECK (output >= 0),
    cached numeric CHECK (cached >= 0),
    source text NOT NULL,
    PRIMARY KEY (model, since)
);

CREATE TABLE prompt (
    name text NOT NULL,
    sha text NOT NULL,
    text text NOT NULL,
    system text NOT NULL,
    temperature double precision NOT NULL,
    max_tokens integer NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (name, sha)
);

CREATE TABLE dataset_version (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL,
    number integer NOT NULL,
    sha text NOT NULL,
    note text NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE (name, number),
    UNIQUE (name, sha)
);
CREATE TABLE dataset_item (sha text PRIMARY KEY, body jsonb NOT NULL);
CREATE TABLE dataset_version_item (
    version_id bigint NOT NULL REFERENCES dataset_version ON DELETE CASCADE,
    position integer NOT NULL,
    item_sha text NOT NULL REFERENCES dataset_item,
    PRIMARY KEY (version_id, position)
);

CREATE TABLE evaluator (
    name text NOT NULL,
    sha text NOT NULL,
    kind text NOT NULL,
    config jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (name, sha)
);

CREATE TABLE run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    status text NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed')),
    error text,
    version_id bigint NOT NULL REFERENCES dataset_version,
    prompt_name text NOT NULL,
    prompt_sha text NOT NULL,
    model text NOT NULL,
    repeat integer NOT NULL,
    commit text NOT NULL DEFAULT '',
    machine text NOT NULL DEFAULT '',
    started timestamptz,
    progress integer NOT NULL DEFAULT 0,
    created timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (prompt_name, prompt_sha) REFERENCES prompt
);
CREATE TABLE run_evaluator (
    run_id bigint NOT NULL REFERENCES run ON DELETE CASCADE,
    name text NOT NULL,
    sha text NOT NULL,
    PRIMARY KEY (run_id, name),
    FOREIGN KEY (name, sha) REFERENCES evaluator
);
CREATE TABLE output (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id bigint NOT NULL REFERENCES run ON DELETE CASCADE,
    item text NOT NULL,
    sample integer NOT NULL,
    text text NOT NULL,
    error text,
    ms double precision,
    input_tokens bigint,
    output_tokens bigint,
    cost_pico bigint,
    meta jsonb NOT NULL,
    UNIQUE (run_id, item, sample)
);
CREATE TABLE score (
    output_id bigint NOT NULL REFERENCES output ON DELETE CASCADE,
    evaluator text NOT NULL,
    value double precision,
    reason text NOT NULL,
    PRIMARY KEY (output_id, evaluator)
);

CREATE TABLE label (
    output_id bigint NOT NULL REFERENCES output ON DELETE CASCADE,
    criterion text NOT NULL,
    labeler text NOT NULL,
    round integer NOT NULL CHECK (round IN (1, 2)),
    value boolean NOT NULL,
    split text NOT NULL CHECK (split IN ('dev', 'test')),
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (output_id, criterion, labeler, round)
);
CREATE TABLE calibration (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    evaluator text NOT NULL,
    evaluator_sha text NOT NULL,
    criterion text NOT NULL,
    run_id bigint NOT NULL REFERENCES run ON DELETE CASCADE,
    result jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE job (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL,
    run_id bigint NOT NULL REFERENCES run ON DELETE CASCADE,
    body jsonb NOT NULL DEFAULT '{}',
    attempts integer NOT NULL DEFAULT 0,
    seen timestamptz,
    created timestamptz NOT NULL DEFAULT now()
);
