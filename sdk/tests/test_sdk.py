import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import spanbook
from spanbook import Client, attach, current, wrap_ollama, wrap_openai


class Server:
    def __init__(self):
        self.batches, self.statuses, self.delay = [], [], 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                time.sleep(outer.delay)
                status = outer.statuses.pop(0) if outer.statuses else 200
                if status == 200:
                    outer.batches.append(body)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    @property
    def spans(self):
        return [s for b in self.batches for s in b["spans"]]


@pytest.fixture
def server():
    s = Server()
    yield s
    s.http.shutdown()


@pytest.fixture
def client(server):
    c = Client("test", server.url, capture=True, every=0.01)
    yield c
    c.close()


def sent(client, server):
    assert client.flush()
    return {s["name"]: s for s in server.spans}


def test_children_point_to_their_parent(client, server):
    with client.trace("turn", session="s1") as root:
        with client.span("route"):
            with client.span("search", kind="retrieval", k=5):
                pass
    spans = sent(client, server)
    assert spans["turn"]["parent_id"] is None and spans["turn"]["session"] == "s1"
    assert spans["route"]["parent_id"] == root.data["span_id"]
    assert spans["search"]["parent_id"] == spans["route"]["span_id"]
    assert spans["search"]["attrs"] == {"k": 5}
    assert len({s["trace_id"] for s in spans.values()}) == 1
    assert current() is None


def test_an_error_is_recorded_and_still_raised(client, server):
    with pytest.raises(ValueError):
        with client.trace("turn"):
            raise ValueError("bad")
    span = sent(client, server)["turn"]
    assert (span["status"], span["error"]) == ("error", "ValueError: bad")


def test_a_new_thread_needs_attach(client, server):
    def work(name, parent):
        with attach(parent):
            with client.span(name):
                pass

    with client.trace("turn") as root:
        for name, parent in (("lost", None), ("kept", current())):
            t = threading.Thread(target=work, args=(name, parent))
            t.start()
            t.join()
    spans = sent(client, server)
    assert spans["kept"]["parent_id"] == root.data["span_id"]
    assert spans["lost"]["trace_id"] != root.data["trace_id"]


def test_input_is_what_it_was_when_the_call_was_made(client, server):
    messages = [{"role": "user", "content": "hi", "tool_calls": [{"name": "a"}]}]
    span = client.start("chat", "llm", input=messages)
    messages[0]["tool_calls"][0]["name"] = "changed"
    messages.append({"role": "assistant", "content": "added later"})
    span.end()
    assert sent(client, server)["chat"]["input"] == [{"role": "user", "content": "hi", "tool_calls": [{"name": "a"}]}]


def test_content_stays_out_unless_asked_and_children_inherit_it(server):
    client = Client("test", server.url, every=0.01)
    with client.trace("private"):
        client.start("a", input="secret").end(output="secret")
    with client.trace("open", capture=True):
        client.start("b", input="fine").end(output="fine")
    spans = sent(client, server)
    assert "secret" not in json.dumps(spans)
    assert spans["b"]["input"] == "fine"


def test_retries_and_does_not_lose(client, server):
    server.statuses = [503, 500]
    client.start("a").end()
    assert client.flush(10)
    assert [s["name"] for s in server.spans] == ["a"] and client.dropped == 0


def test_a_refused_batch_is_counted_and_reported_later(client, server):
    server.statuses = [422]
    client.start("a").end()
    client.flush()
    client.start("b").end()
    client.flush()
    assert client.dropped == 1
    assert server.batches[0]["dropped"] == 1
    client.start("c").end()
    client.flush()
    assert server.batches[1]["dropped"] == 0


def test_no_server_no_problem():
    client = Client("test", "http://127.0.0.1:9", max_queue=50, retries=1)
    slowest = 0
    for _ in range(500):
        start = time.perf_counter()
        client.start("a").end()
        slowest = max(slowest, time.perf_counter() - start)
    assert client.dropped > 0 and slowest < 0.2
    start = time.perf_counter()
    client.close(timeout=1)
    assert time.perf_counter() - start < 2


def test_strange_values_do_not_break_the_app(client, server):
    loop = []
    loop.append(loop)
    client.start("a", input={"loop": loop, "bytes": b"\xff", 3: object(), "bad": "\ud800"}).end()
    assert client.flush()
    assert client.sent + client.dropped == 1


class Ollama:
    def __init__(self, pieces):
        self.pieces, self.closed = pieces, False

    def chat(self, model, messages, stream=False, **_):
        return self._stream() if stream else self.pieces[-1]

    def _stream(self):
        try:
            yield from self.pieces
        finally:
            self.closed = True

    def list(self):
        return ["m"]


def pieces(*texts):
    out = [{"message": {"role": "assistant", "content": t}, "done": False} for t in texts]
    return [*out, {"message": {"content": ""}, "done": True, "prompt_eval_count": 7, "eval_count": 2}]


def test_ollama_whole(client, server):
    ollama = wrap_ollama(Ollama(pieces("hi")), client)
    ollama.chat(model="m", messages=[{"role": "user", "content": "q"}], options={"num_ctx": 8})
    span = sent(client, server)["ollama.chat"]
    assert (span["model"], span["input_tokens"], span["output_tokens"]) == ("m", 7, 2)
    assert span["attrs"]["options"] == {"num_ctx": 8}
    assert ollama.list() == ["m"]


def test_ollama_stream_to_the_end(client, server):
    text = "".join(
        p["message"]["content"] for p in wrap_ollama(Ollama(pieces("a", "b")), client).chat("m", [], stream=True)
    )
    span = sent(client, server)["ollama.chat"]
    assert text == span["output"]["content"] == "ab"
    assert span["status"] == "ok" and span["output_tokens"] == 2 and span["ttft_ms"] >= 0


@pytest.mark.parametrize("how", ["close", "forget"])
def test_a_stream_cut_short_has_unknown_tokens(client, server, how):
    ollama = Ollama(pieces("a", "b", "c"))
    chunks = iter(wrap_ollama(ollama, client).chat(model="m", messages=[], stream=True))
    next(chunks)
    if how == "close":
        chunks.close()
        assert ollama.closed
    del chunks
    span = sent(client, server)["ollama.chat"]
    assert span["status"] == "cut" and span["output"]["content"] == "a"
    assert "output_tokens" not in span and "input_tokens" not in span


def test_a_stream_inside_a_generator_leaves_the_context_alone(client, server):
    ollama = wrap_ollama(Ollama(pieces("a", "b")), client)

    def talk():
        yield from ollama.chat(model="m", messages=[], stream=True)

    with client.trace("turn") as root:
        talking = talk()
        next(talking)
        assert current() is root
        list(talking)
    assert sent(client, server)["ollama.chat"]["parent_id"] == root.data["span_id"]


def test_openai_shape(client, server):
    class Thing:
        def __init__(self, **k):
            self.__dict__.update(k)

    def create(model, messages, stream=False):
        if not stream:
            usage = Thing(prompt_tokens=5, completion_tokens=1, prompt_tokens_details=Thing(cached_tokens=4))
            return Thing(choices=[Thing(message={"content": "ok"})], usage=usage)
        delta = Thing(choices=[Thing(delta=Thing(content="ok", tool_calls=None), finish_reason=None)], usage=None)
        last = Thing(choices=[Thing(delta=Thing(content=None, tool_calls=None), finish_reason="stop")], usage=None)
        return iter([delta, last, Thing(choices=[], usage=Thing(prompt_tokens=5, completion_tokens=1))])

    openai = wrap_openai(Thing(chat=Thing(completions=Thing(create=create)), models="x"), client, "groq")
    assert openai.chat.completions.create(model="m", messages=[]).choices[0].message == {"content": "ok"}
    list(openai.chat.completions.create(model="m", messages=[], stream=True))
    assert openai.models == "x" and client.flush()
    whole, stream = server.spans
    assert (whole["input_tokens"], whole["cached_tokens"], whole["provider"]) == (5, 4, "groq")
    assert (stream["status"], stream["output_tokens"], stream["output"]["content"]) == ("ok", 1, "ok")


def test_observe_sync_and_async(client, server):
    @client.observe(kind="tool")
    def add(a, b):
        return a + b

    @client.observe("later")
    async def later(a):
        await asyncio.sleep(0)
        return add(a, 1)

    assert asyncio.run(later(1)) == 2
    spans = sent(client, server)
    child = next(s for n, s in spans.items() if n.endswith("add"))
    assert child["output"] == 2 and child["kind"] == "tool"
    assert child["parent_id"] == spans["later"]["span_id"]


def test_the_sdk_needs_nothing_else():
    import subprocess
    import sys

    code = "import sys, spanbook; print([m for m in sys.modules if m.split('.')[0] in ('evalgate', 'yaml', 'numpy')])"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() == "[]"
    assert spanbook.__version__


def test_work_that_happened_before(client, server):
    began = time.perf_counter() - 2
    root = client.trace("turn", began=began)
    client.start("stt", parent=root, began=began).end(ended=began + 0.5)
    root.end()
    spans = sent(client, server)
    assert spans["stt"]["duration_ns"] == pytest.approx(5e8, rel=1e-3)
    assert spans["turn"]["duration_ns"] >= 2e9
    assert abs(spans["turn"]["start_ns"] - spans["stt"]["start_ns"]) < 5e7
    assert abs(time.time_ns() - 2e9 - spans["turn"]["start_ns"]) < 1e9
