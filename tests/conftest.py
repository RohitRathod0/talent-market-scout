"""Shared fakes: scripted chat models, settings and an isolated Adzuna client. No test touches the network."""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel

from scout import config, llm
from scout.tools import adzuna

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeLLM:
    """A chat model double.

    ``with_structured_output(Schema)`` answers from a per-schema queue. Queue entries may be a model
    instance, a dict, an Exception (raised), or a callable ``(messages) -> any of those``. When a
    schema's queue is empty, ``responders[SchemaName]`` (a callable) is used if set.

    ``bind_tools(...)`` returns a runnable that pops scripted ``AIMessage``s (or callables
    ``(messages) -> AIMessage``); when the script is empty it answers "done" with no tool calls.
    """

    def __init__(self, name: str = "fake:primary"):
        self.name = name
        self.queues: dict[str, deque] = defaultdict(deque)
        self.responders: dict[str, Callable] = {}
        self.tool_script: deque = deque()
        self.calls: list[tuple[str, list]] = []

    # scripting helpers
    def queue(self, schema: type[BaseModel] | str, *items: Any) -> FakeLLM:
        key = schema if isinstance(schema, str) else schema.__name__
        self.queues[key].extend(items)
        return self

    def respond(self, schema: type[BaseModel] | str, fn: Callable) -> FakeLLM:
        key = schema if isinstance(schema, str) else schema.__name__
        self.responders[key] = fn
        return self

    def script_tools(self, *messages: Any) -> FakeLLM:
        self.tool_script.extend(messages)
        return self

    def count(self, key: str) -> int:
        return sum(1 for k, _ in self.calls if k == key)

    # chat-model surface
    def with_structured_output(self, schema: type[BaseModel], **_: Any) -> RunnableLambda:
        key = schema.__name__

        def run(messages: Any) -> Any:
            self.calls.append((key, messages))
            if self.queues[key]:
                item = self.queues[key].popleft()
            elif key in self.responders:
                item = self.responders[key]
            else:
                raise RuntimeError(f"{self.name}: no scripted output for {key}")
            if callable(item) and not isinstance(item, BaseModel | type):
                item = item(messages)
            if isinstance(item, BaseException):
                raise item
            return schema.model_validate(item) if isinstance(item, dict) else item

        return RunnableLambda(run)

    def bind_tools(self, tools: Any, **_: Any) -> RunnableLambda:
        def run(messages: Any) -> AIMessage:
            self.calls.append(("tools", messages))
            if not self.tool_script:
                return AIMessage(content="done")
            item = self.tool_script.popleft()
            if callable(item):
                item = item(messages)
            if isinstance(item, BaseException):
                raise item
            return item

        return RunnableLambda(run)


@pytest.fixture
def fake_models(monkeypatch):
    """Install a primary and a fallback FakeLLM; returns (primary, fallback)."""
    primary, fallback = FakeLLM("fake:primary"), FakeLLM("fake:fallback")
    models = {"fake:primary": primary, "fake:fallback": fallback}
    monkeypatch.setattr(llm, "RETRY_WAIT", False)
    llm.set_model_factory(lambda spec: models[spec])
    settings = config.Settings(
        _env_file=None,
        primary_model="fake:primary",
        fallback_model="fake:fallback",
        adzuna_app_id="id",
        adzuna_app_key="key",
        adzuna_cache=False,
    )
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(llm, "get_settings", lambda: settings)
    yield primary, fallback
    llm.set_model_factory(None)


@pytest.fixture
def no_network_adzuna(tmp_path):
    """An Adzuna client that never sleeps; pair with respx to mock responses."""
    c = adzuna.AdzunaClient("id", "key", cache_enabled=False, cache_dir=tmp_path / "adzuna", sleep=lambda s: None)
    adzuna.set_client(c)
    yield c
    adzuna.set_client(None)
