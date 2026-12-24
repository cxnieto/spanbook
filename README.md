# spanbook

[![ci](https://github.com/cxnieto/spanbook/actions/workflows/ci.yml/badge.svg)](https://github.com/cxnieto/spanbook/actions/workflows/ci.yml)

Tracing and evaluation for apps that use language models, on your own computer. It answers three questions: what did my app do, is the new prompt better, and can I believe the judge that says so.

![A trace](docs/trace.png)

*Invented data, from `python evals/demo.py`.*

## Start

It needs Docker. On Windows that is Docker Desktop, with WSL 2: `winget install Docker.DockerDesktop`, open it once and wait until it says that the engine is running.

```powershell
git clone https://github.com/cxnieto/spanbook
cd spanbook
docker compose up -d --build
```

The panel is at http://127.0.0.1:8321. To see it with sample data, and to check that everything works:

```powershell
pip install -e "./sdk[evals]"
python evals/demo.py
python scripts/smoke.py --ollama
```

## Record an app

```powershell
pip install "spanbook @ git+https://github.com/cxnieto/spanbook#subdirectory=sdk"
```

```python
import ollama
from spanbook import Client, wrap_ollama

sb = Client("my-app", capture=True)
llm = wrap_ollama(ollama.Client(), sb)

with sb.trace("question", session="today"):
    with sb.span("search", kind="retrieval") as span:
        span.set(output=["a passage"])
    llm.chat(model="qwen2.5", messages=[{"role": "user", "content": "hello"}])
```

`wrap_openai` does the same for clients with the shape of OpenAI, and `@sb.observe()` for your functions. The SDK has no dependencies. Prompts and answers are recorded only with `capture=True`, and deleted after 30 days. Times, tokens and costs stay.

Some things I learned from the first app I connected, [NEO](https://github.com/cxnieto/neo), a voice assistant:

- **A new thread does not know its trace.** Python does not pass the context to it, so there is `attach(span)`.
- **An answer cut in the middle has unknown tokens, not zero.** Ollama sends the count in the last piece. The span ends as `cut`, and a cost that is not known is shown as unknown.
- **The input is copied when the call is made.** Many programs keep adding messages to the same list, and a reference would show the model reading things it never saw.

### What it costs

`spanbook bench` calls a model that answers at once, with and without the SDK, in turns:

| Input | p50 | p95 | p99 |
|---|---:|---:|---:|
| 1 KB | 7.6 µs | 26.1 µs | 43.8 µs |
| 32 KB | 11.1 µs | 31.8 µs | 54.1 µs |
| 256 KB, in 64 messages | 41.3 µs | 101.2 µs | 414.4 µs |

Time added to each call, on a Linux virtual machine with 2 CPUs and Python 3.13. With the server slow or off it is about the same, because the app only puts the span in a queue. If the queue of 5,000 is full, new spans are lost and counted, and the panel says it. This test makes thousands of calls per second, so it lost about 20% of them with 1 and 32 KB.

On the Windows machine of GitHub Actions, with 32 KB, it was 13.0 µs, 30.2 µs and 49.5 µs, and nothing was lost.

On that machine the server stored 4,240 spans per second, and with 100,000 of them the overview took 93 ms (`python evals/load.py`).

## Compare prompts

![Two candidates against a base](docs/compare.png)

Datasets, prompts and evaluators have versions that never change. Two runs can only be compared if they used the same version of the dataset and of the evaluator.

| Evaluator | Gives 1 when |
|---|---|
| `rule` | All its checks pass: `equals`, `contains`, `not_contains`, `regex`, `json_keys`, `max_words` |
| `tool_call` | It called the expected tool with the expected arguments |
| `hit`, `mrr` | The expected passage was among the first k. `mrr` gives 1 / its position |
| `refusal` | It said there is no answer when there is none, and only then |
| `judge` | Another model says that the claim is supported by the passage |
| `external` | Your own code said so, in an imported run |

`hit` and `mrr` give the same 12 numbers as the code of cited-rag on its 54 questions. CI checks it (`python evals/retrieval.py`).

The test is paired, case by case, with the statistics of [evalgate](https://github.com/cxnieto/evalgate). Several versions of one question can share a `group`, and then they count once. With several candidates, p is corrected with Holm. Every comparison says how small a change could go unnoticed.

`python evals/simulate.py` checks this where the answer is known ([full tables](evals/simulation.md)):

| Cases | Real drop | Build fails, exact rules | Build fails, a judge that is right 80–90% of the time |
|---:|---:|---:|---:|
| 200 | none | 3% | 4% |
| 200 | 8 points | 53% | 31% |
| 200 | 16 points | 97% | 74% |

A judge that makes mistakes hides real drops. That is why "no clear difference" is never shown as "the same".

## Calibrate a judge

In **Judges** you label outputs with the arrow keys, without seeing which model wrote them or what the judge said. A third of the labels are for adjusting the judge's prompt and the rest only for measuring it. You get:

- **Agreement and Cohen's kappa**, with intervals. If 90% of the answers are good, a judge that always says yes agrees 90% of the time and has a kappa of 0.
- **How much you agree with yourself**, on 40 labels repeated three days later. No judge can be asked for more.
- **The corrected pass rate**, with the [Rogan-Gladen](https://arxiv.org/abs/2511.21140) formula. In the simulation, with 200 labels and a real rate of 90%, the judge says 82.8% on average and the corrected one 89.5%.

A new version of the judge loses its calibration.

There are no results with real labels yet. `evals/faithfulness` makes the claims to label from the answers of [cited-rag](https://github.com/cxnieto/cited-rag), whose own check is the score to beat.

Before labelling, each judge is tried on 40 claims whose answer is known: 20 true sentences and 20 altered copies, written for cited-rag. **These are not human labels**, so they only say if a judge is worth calibrating:

| Judge | Right | Kappa, 95% interval | True ones accepted | Altered ones rejected | Opposites rejected |
|---|---:|---|---:|---:|---:|
| Check of cited-rag, no model | 35/40 | 0.75 (0.53 to 0.95) | 19/20 | 16/20 | 1/4 |
| `gemma3:4b` | 36/40 | 0.80 (0.61 to 0.95) | 20/20 | 16/20 | 2/4 |
| `llama3.1:8b` | 38/40 | 0.90 (0.75 to 1.00) | 18/20 | 20/20 | 4/4 |
| `phi4-mini` | 38/40 | 0.90 (0.75 to 1.00) | 18/20 | 20/20 | 4/4 |

The intervals overlap, so 40 claims don't prove that one is better. The models ran with Ollama in GitHub Actions ([table by kind of change](evals/faithfulness/known.md)).

## Stop a bad change in CI

```powershell
spanbook run suite.toml --prompt new --out new.json
spanbook gate accepted.json new.json --evaluator quality --max-token-increase 0.2
```

It returns 0 if the change can go in, 1 if it is worse, and 2 if there is no answer: another dataset, a run that is not complete, or a judge without calibration. In GitHub Actions the report goes to the summary of the job. It doesn't need the server, and `spanbook push new.json` sends the run to it later. A suite is a file like this:

```toml
name = "support"
dataset = "cases.jsonl"
model = "qwen2.5:7b"

[prompts.new]
file = "new.txt"

[evaluators.quality]
kind = "rule"
config = { checks = [{ contains = "{{answer}}" }] }
```

## How it is made

```
your app ── SDK: queue ── thread ──▶ api (FastAPI and the panel) ──▶ Postgres ◀── worker ──▶ Ollama or any
                                                                                             OpenAI-like server
```

Three containers. Postgres is also the queue of jobs: if the worker dies, another one takes its job after two minutes. For a judge in the cloud with a daily limit of money, put [llm-relay](https://github.com/cxnieto/llm-relay) in front of it. The settings are in [`.env.example`](.env.example).

## Limits

- For one person on one computer. There are no users or login, so it only listens on this computer. Any program running on it can read the traces.
- A job that runs twice after a crash calls the model again.
- If a program dies suddenly, it loses the spans that it had not sent, about one second of them.
- The labels are the opinion of whoever labelled. A judge calibrated with one person agrees with that person.
- For a team there is [Langfuse](https://github.com/langfuse/langfuse), which does much more and needs more services.

## Development

```powershell
pip install -e "./sdk[evals,dev]" -e "./server[dev]"
pytest sdk
pytest server      # needs Postgres, its address is in TEST_DATABASE_URL
ruff check . ; ruff format --check .
cd web ; npm ci ; npm run lint ; npm test ; npm run build
```

MIT License
