"""Wrappers for the clients of Ollama and of any library with the shape of OpenAI (openai, groq)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from .core import Client, Span


def _get(value: Any, *path: str | int) -> Any:
    for key in path:
        if value is None:
            return None
        try:
            value = value[key]
        except (KeyError, IndexError, TypeError):
            value = getattr(value, key, None) if isinstance(key, str) else None
    return value


class Stream:
    """Passes the pieces along. Closing it early ends the span as `cut`, with the tokens unknown and not zero."""

    def __init__(self, source: Any, span: Span, read: Callable[[Any, dict], None]):
        self._source, self._pieces, self._span, self._read = source, iter(source), span, read
        self._seen: dict[str, Any] = {"text": [], "calls": [], "done": False}

    def __iter__(self) -> Iterator:
        return self

    def __next__(self) -> Any:
        try:
            piece = next(self._pieces)
        except StopIteration:
            self._finish("ok" if self._seen["done"] else "cut")
            raise
        except BaseException as e:
            self._finish("error", e)
            raise
        self._read(piece, self._seen)
        if self._seen["text"] or self._seen["calls"]:
            self._span.first_token()
        return piece

    def close(self) -> None:
        self._finish("ok" if self._seen["done"] else "cut")
        if callable(close := getattr(self._source, "close", None)):
            close()

    def __enter__(self) -> Stream:
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def __del__(self) -> None:
        self._finish("cut")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._source, name)

    def _finish(self, status: str, error: BaseException | None = None) -> None:
        seen = self._seen
        output = {"content": "".join(seen["text"])} | ({"tool_calls": seen["calls"]} if seen["calls"] else {})
        self._span.end(status, error, output=output, **seen.get("usage", {}))


class _Proxy:
    def __init__(self, target: Any, **replaced: Any):
        self._target = target
        self.__dict__.update(replaced)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target, name)


def _recorded(client: Client, call: Callable, name: str, provider: str, whole: Callable, piece: Callable) -> Callable:
    def run(*args: Any, **kwargs: Any) -> Any:
        model = kwargs.get("model") or (args[0] if args else None)
        messages = kwargs.get("messages", args[1] if len(args) > 1 else None)
        asked = {k: kwargs[k] for k in ("options", "temperature", "max_tokens", "think") if kwargs.get(k) is not None}
        if tools := kwargs.get("tools"):
            asked["tools"] = len(tools)
        span = client.start(name, "llm", model=model, provider=provider, input=messages, **asked)
        try:
            answer = call(*args, **kwargs)
        except BaseException as e:
            span.end("error", e)
            raise
        if kwargs.get("stream"):
            return Stream(answer, span, piece)
        span.end(**whole(answer))
        return answer

    return run


def _ollama_usage(answer: Any) -> dict:
    return {
        "input_tokens": _get(answer, "prompt_eval_count"),
        "output_tokens": _get(answer, "eval_count"),
        "cached_tokens": _get(answer, "prompt_eval_cached_count"),
    }


def _ollama_whole(answer: Any) -> dict:
    return {"output": _get(answer, "message")} | _ollama_usage(answer)


def _ollama_piece(piece: Any, seen: dict) -> None:
    if text := _get(piece, "message", "content"):
        seen["text"].append(text)
    seen["calls"] += _get(piece, "message", "tool_calls") or []
    if _get(piece, "done"):
        seen["done"], seen["usage"] = True, _ollama_usage(piece)


def wrap_ollama(ollama: Any, client: Client) -> Any:
    """The same client, with `chat` recorded."""
    return _Proxy(ollama, chat=_recorded(client, ollama.chat, "ollama.chat", "ollama", _ollama_whole, _ollama_piece))


def _openai_usage(answer: Any) -> dict:
    return {
        "input_tokens": _get(answer, "usage", "prompt_tokens"),
        "output_tokens": _get(answer, "usage", "completion_tokens"),
        "cached_tokens": _get(answer, "usage", "prompt_tokens_details", "cached_tokens"),
    }


def _openai_whole(answer: Any) -> dict:
    return {"output": _get(answer, "choices", 0, "message")} | _openai_usage(answer)


def _openai_piece(piece: Any, seen: dict) -> None:
    if text := _get(piece, "choices", 0, "delta", "content"):
        seen["text"].append(text)
    seen["calls"] += _get(piece, "choices", 0, "delta", "tool_calls") or []
    if _get(piece, "choices", 0, "finish_reason"):
        seen["done"] = True
    if _get(piece, "usage"):
        seen["usage"] = _openai_usage(piece)


def wrap_openai(openai: Any, client: Client, provider: str = "openai") -> Any:
    """The same client, with `chat.completions.create` recorded. In streams, ask for usage to get the tokens."""
    done = openai.chat.completions
    create = _recorded(client, done.create, f"{provider}.chat", provider, _openai_whole, _openai_piece)
    return _Proxy(openai, chat=_Proxy(openai.chat, completions=_Proxy(done, create=create)))
