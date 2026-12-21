"""Tests for free-form dreaming and the memory-selection settings behind it."""

import json
import os

import pytest
from pydantic import ValidationError

from skcapstone.dreaming import DreamingConfig, DreamingEngine
from skcapstone.memory_engine import _memory_dir


@pytest.fixture
def make_engine(tmp_path, monkeypatch):
    """Return a factory for engines over an isolated home."""
    monkeypatch.setenv("SKAGENT", "testagent")
    monkeypatch.setenv("SKCAPSTONE_AGENT", "testagent")
    monkeypatch.setenv("SKMEMORY_AGENT", "testagent")
    (tmp_path / "agents" / "testagent" / "memory").mkdir(parents=True)

    def _make(**settings):
        settings.setdefault("dream_seed_from_anchors", False)
        return DreamingEngine(home=tmp_path, config=DreamingConfig(**settings))

    return _make


def _write(home, layer, name, content, mtime=1000, intensity=5.0):
    """Write one unified memory record."""
    folder = _memory_dir(home) / layer
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    record = {"id": name, "content": content, "emotional": {"intensity": intensity}}
    path.write_text(json.dumps(record))
    os.utime(path, (mtime, mtime))


def test_defaults_keep_structured_mode():
    config = DreamingConfig()
    assert config.free_form is False
    assert config.short_term_share == 1.0
    assert config.exclude_memory_patterns == []


def test_short_term_share_is_bounded():
    with pytest.raises(ValidationError):
        DreamingConfig(short_term_share=1.5)


def test_default_gathering_is_still_all_newest_short_term(make_engine, tmp_path):
    for i in range(6):
        _write(tmp_path, "short-term", f"s{i}", f"note {i}", mtime=1000 + i)
    _write(tmp_path, "long-term", "old", "an old memory")

    short, established = make_engine(max_context_memories=4)._gather_memories()

    assert [m["memory_id"] for m in short] == ["s5", "s4", "s3", "s2"]
    assert established == []


def test_share_and_patterns_make_room_for_older_memories(make_engine, tmp_path):
    for i in range(10):
        _write(tmp_path, "short-term", f"alert{i}", "[HEALTH] disk full", mtime=2000 + i)
    for i in range(4):
        _write(tmp_path, "short-term", f"talk{i}", f"a conversation {i}", mtime=1000 + i)
        _write(tmp_path, "mid-term", f"mid{i}", f"mid {i}")
        _write(tmp_path, "long-term", f"long{i}", f"long {i}")

    engine = make_engine(
        free_form=True,
        max_context_memories=6,
        short_term_share=1 / 3,
        exclude_memory_patterns=[r"\[health\]"],
    )
    short, established = engine._gather_memories()

    assert [m["memory_id"] for m in short] == ["talk3", "talk2"]
    layers = [m["memory_id"].rstrip("0123456789") for m in established]
    assert sorted(layers) == ["long", "long", "mid", "mid"]


def test_bad_pattern_is_ignored(make_engine):
    engine = make_engine(exclude_memory_patterns=["(", "noise"])
    assert engine._is_excluded({"content": "some noise"}) is True
    assert engine._is_excluded({"content": "a quiet sea"}) is False


def test_patterns_match_tags(make_engine):
    engine = make_engine(exclude_memory_patterns=["^client$"])
    assert engine._is_excluded({"content": "a plain note", "tags": ["x", "Client"]}) is True
    assert engine._is_excluded({"content": "a plain note", "tags": ["clientele"]}) is False
    assert engine._is_excluded({"content": "a plain note", "tags": None}) is False


@pytest.mark.parametrize("free_form", [True, False])
def test_patterns_skip_seeds(make_engine, tmp_path, free_form):
    seeds = tmp_path / "agents" / "testagent" / "seeds"
    seeds.mkdir(parents=True)
    for name, summary in (("a", "a quiet sea"), ("b", "a PRIVATE matter")):
        record = {"experience": {"summary": summary}}
        (seeds / f"{name}.seed.json").write_text(json.dumps(record))

    open_prompt = make_engine(free_form=free_form)._build_prompt([], [])
    filtered = make_engine(free_form=free_form, exclude_memory_patterns=["private"])._build_prompt(
        [], []
    )

    assert "a quiet sea" in open_prompt and "a PRIVATE matter" in open_prompt
    assert "a quiet sea" in filtered
    assert "a PRIVATE matter" not in filtered


def test_free_prompt_has_no_sections_or_forbidden_themes(make_engine):
    engine = make_engine(free_form=True)
    engine._save_graduated_themes([{"theme": "never", "summary": "BANNED"}])

    prompt = engine._build_prompt([], [])

    assert "###" not in prompt
    assert "BANNED" not in prompt
    assert "do NOT repeat" not in prompt


def test_structured_prompt_is_unchanged(make_engine):
    engine = make_engine()
    engine._save_graduated_themes([{"theme": "never", "summary": "BANNED"}])

    prompt = engine._build_prompt([], [])

    assert "### INSIGHTS" in prompt
    assert "BANNED" in prompt


@pytest.mark.parametrize("free_form,expected", [(True, 1), (False, 2)])
def test_free_form_keeps_the_dream_whole(make_engine, monkeypatch, free_form, expected):
    dream = "### INSIGHTS\nfirst line\nsecond line"
    engine = make_engine(free_form=free_form)
    monkeypatch.setattr(engine, "is_idle", lambda: True)
    monkeypatch.setattr(engine, "_gather_memories", lambda: ([{"content": "a"}], []))
    monkeypatch.setattr(engine, "_build_prompt", lambda *a, **k: "prompt")
    monkeypatch.setattr(engine, "_call_llm", lambda prompt: dream)
    for side_effect in (
        "_store_insights",
        "_capture_to_gtd_someday",
        "_emit_event",
        "_run_bloom_gate",
    ):
        monkeypatch.setattr(engine, side_effect, lambda result: None)

    result = engine.dream()

    assert len(result.insights) == expected
    if free_form:
        assert result.insights == [dream]
