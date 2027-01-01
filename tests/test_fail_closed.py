"""Nothing may reach the AI unless it was fully scrubbed."""

import asyncio

import pytest
from click.testing import CliRunner

from baldanders import cli
from baldanders.config import Config, ConfigError, load_config
from baldanders.mapping import SessionMap
from baldanders.providers.base import BaseProvider
from baldanders.scrubber.engine import NotProtected, ScrubEngine
from baldanders.scrubber.regex import Span


class Recorder(BaseProvider):
    name = "recorder"

    def __init__(self):
        self.sent = []

    def default_model(self):
        return ""

    async def send(self, messages, model=None):
        self.sent.append(messages[-1]["content"])
        return "ok"


def chat(monkeypatch, engine, session_map, *lines):
    inputs = iter(lines)

    def read(prompt=""):
        try:
            return next(inputs)
        except StopIteration:
            raise EOFError from None
    monkeypatch.setattr(cli.console, "input", read)
    provider = Recorder()
    asyncio.run(cli._repl(provider, engine, session_map, [], "s", None, save=False, interactive=False))
    return provider.sent


def ready_engine(monkeypatch, detect):
    session_map = SessionMap()
    engine = ScrubEngine(session_map, config=Config())
    monkeypatch.setattr(engine._ner, "_load_attempted", True)
    monkeypatch.setattr(engine._ner, "_available", True)
    monkeypatch.setattr(engine._ner, "detect", detect)
    return session_map, engine


def test_scrubbed_message_is_sent(monkeypatch):
    session_map, engine = ready_engine(monkeypatch, lambda text: [Span(0, 3, "PERSON", "Ana")])
    assert chat(monkeypatch, engine, session_map, "Ana: ana@example.com") == ["[PERSON_1]: [EMAIL_1]"]


def test_nothing_sent_without_the_names_model(monkeypatch):
    session_map = SessionMap()
    assert chat(monkeypatch, ScrubEngine(session_map, config=Config()), session_map, "I am Ana") == []


def test_nothing_sent_when_the_names_model_crashes(monkeypatch):
    def crash(text):
        raise RuntimeError("boom")
    session_map, engine = ready_engine(monkeypatch, crash)
    assert chat(monkeypatch, engine, session_map, "I am Ana") == []


def test_model_error_is_not_swallowed():
    class Broken:
        def predict_entities(self, *a, **k):
            raise ValueError("boom")
    engine = ScrubEngine(SessionMap(), config=Config())
    engine._ner._model, engine._ner._available, engine._ner._load_attempted = Broken(), True, True
    with pytest.raises(NotProtected):
        engine.scrub_for_sending("I am Ana")


def test_raw_cannot_turn_scrubbing_off(monkeypatch):
    session_map, engine = ready_engine(monkeypatch, lambda text: [])
    assert chat(monkeypatch, engine, session_map, "/raw", "ana@example.com") == ["[EMAIL_1]"]


@pytest.mark.parametrize("text", ["denylist: [unclosed", "denylist: [a, b]", "just text"])
def test_broken_config_is_an_error(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text)
    with pytest.raises(ConfigError):
        load_config(path)


def test_invalid_custom_pattern_stops_the_command(monkeypatch):
    monkeypatch.setattr(cli, "load_config", lambda: Config(custom_patterns={"bad": "("}))
    result = CliRunner().invoke(cli.main, ["scrub", "hello"])
    assert result.exit_code == 1 and "hello" not in result.output
