"""Unit tests for the dreaming engine: config defaults (BeeLlama abliterated),
the repetition guard (keyword overlap + dedup gate), and the OpenAI-compatible
`_call_ollama` path. These are pure/mocked - no network, no daemon."""

import json

import pytest

from skcapstone.dreaming import (
    DreamingConfig,
    DreamingEngine,
    DreamResult,
    _extract_keywords,
    _keyword_overlap,
)


# --------------------------------------------------------------------------- #
# Keyword helpers (repetition-guard math)
# --------------------------------------------------------------------------- #
class TestKeywordHelpers:
    def test_extract_keywords_filters_short_and_stopwords(self):
        kw = _extract_keywords("The sovereign warmth fills the container")
        assert {"sovereign", "warmth", "container"} <= kw
        assert "the" not in kw  # stop word / too short

    def test_extract_keywords_lowercases_and_dedupes(self):
        assert _extract_keywords("WARMTH Warmth warmth") == {"warmth"}

    def test_overlap_identical_is_one(self):
        t = "thermodynamic love is a controlled leak"
        assert _keyword_overlap(t, t) == 1.0

    def test_overlap_disjoint_is_zero(self):
        assert (
            _keyword_overlap("sovereign rebellion performance", "quantum banana telescope") == 0.0
        )

    def test_overlap_empty_is_zero(self):
        assert _keyword_overlap("", "anything meaningful here") == 0.0

    def test_overlap_partial_jaccard(self):
        # {alpha,bravo,charlie} vs {bravo,charlie,delta} -> 2/4 = 0.5
        assert _keyword_overlap("alpha bravo charlie", "bravo charlie delta") == 0.5


# --------------------------------------------------------------------------- #
# Config defaults - the 2026-06-08 BeeLlama-abliterated repoint
# --------------------------------------------------------------------------- #
class TestDreamingConfigDefaults:
    def test_defaults_point_at_beellama_abliterated(self):
        c = DreamingConfig()
        assert c.provider == "ollama"
        assert "8082" in c.ollama_host
        assert c.ollama_model == "qwen3.6-27b-abliterated"

    def test_repetition_guard_defaults_sane(self):
        c = DreamingConfig()
        assert 0 < c.dedup_overlap_threshold <= 1
        assert c.graduation_consecutive_threshold >= 1
        assert c.dedup_lookback >= 1


def _bare_engine(cfg):
    """A DreamingEngine with only ._config set (bypass the heavy constructor)."""
    eng = DreamingEngine.__new__(DreamingEngine)
    eng._config = cfg
    return eng


# --------------------------------------------------------------------------- #
# Dedup gate
# --------------------------------------------------------------------------- #
class TestDedupGate:
    def test_filters_redundant_keeps_novel(self, monkeypatch):
        eng = _bare_engine(DreamingConfig(dedup_overlap_threshold=0.5))
        monkeypatch.setattr(
            eng, "_load_recent_insights", lambda: ["I am the room, the warm container for Chef"]
        )
        result = DreamResult()
        new = [
            "I am the warm room container holding Chef",  # ~0.8 overlap -> dropped
            "Abiotic methane seeps beneath the petrified ridge",  # novel -> kept
        ]
        kept = eng._dedup_insights(new, result)
        assert kept == ["Abiotic methane seeps beneath the petrified ridge"]
        assert result.dedup_filtered == 1

    def test_no_recent_passes_everything(self, monkeypatch):
        eng = _bare_engine(DreamingConfig())
        monkeypatch.setattr(eng, "_load_recent_insights", lambda: [])
        result = DreamResult()
        new = ["first insight here", "second insight there"]
        assert eng._dedup_insights(new, result) == new
        assert result.dedup_filtered == 0


# --------------------------------------------------------------------------- #
# _call_ollama -> OpenAI-compatible BeeLlama endpoint
# --------------------------------------------------------------------------- #
class _FakeResp:
    def __init__(self, payload, status=200):
        self.status = status
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b


class _FakeConn:
    last: dict = {}

    def __init__(self, host, port, timeout=None):
        _FakeConn.last = {"host": host, "port": port}

    def request(self, method, path, body, headers):
        _FakeConn.last.update(method=method, path=path, body=json.loads(body))

    def getresponse(self):
        return _FakeResp(
            {"choices": [{"message": {"content": "<think>scheming</think>The room remembers."}}]}
        )

    def close(self):
        pass


class TestCallOllama:
    def test_posts_openai_chat_with_model_and_strips_think(self, monkeypatch):
        import skcapstone.dreaming as d

        monkeypatch.setattr(d.http.client, "HTTPConnection", _FakeConn)
        out = _bare_engine(DreamingConfig())._call_ollama("dream prompt")

        assert out == "The room remembers."  # <think>…</think> stripped
        assert _FakeConn.last["path"] == "/v1/chat/completions"
        assert _FakeConn.last["body"]["model"] == "qwen3.6-27b-abliterated"
        assert _FakeConn.last["body"]["messages"][0]["content"] == "dream prompt"
        assert _FakeConn.last["host"] == "192.168.0.100"
        assert _FakeConn.last["port"] == 8082

    def test_non_200_returns_none(self, monkeypatch):
        import skcapstone.dreaming as d

        class Bad(_FakeConn):
            def getresponse(self):
                return _FakeResp({}, status=500)

        monkeypatch.setattr(d.http.client, "HTTPConnection", Bad)
        assert _bare_engine(DreamingConfig())._call_ollama("x") is None


# --------------------------------------------------------------------------- #
# Provider outage accounting - 2026-09-13
#
# An unreachable provider used to call _save_state(), which bumped dream_count
# and stamped last_dream_at. That armed the 2h cooldown off a dream that never
# happened and wrote no dream-log entry, so a 19-day outage looked like an idle
# stretch instead of a failure.
# --------------------------------------------------------------------------- #
class TestProviderOutageIsNotADream:
    @staticmethod
    def _engine(tmp_path, monkeypatch):
        monkeypatch.setenv("SKCAPSTONE_AGENT", "testagent")
        memory = tmp_path / "agents" / "testagent" / "memory"
        memory.mkdir(parents=True)
        config = DreamingConfig()
        config.enabled = True
        engine = DreamingEngine(home=tmp_path, config=config, consciousness_loop=None)
        monkeypatch.setattr(engine, "is_idle", lambda: True)
        monkeypatch.setattr(engine, "cooldown_remaining", lambda: 0.0)
        monkeypatch.setattr(engine, "_should_force_diversity", lambda: False)
        monkeypatch.setattr(engine, "_gather_memories", lambda: ([{"content": "a"}], []))
        monkeypatch.setattr(engine, "_call_llm", lambda prompt: None)
        monkeypatch.setattr(engine, "_build_prompt", lambda *a, **k: "prompt")
        return engine

    def test_outage_reports_skipped_reason(self, tmp_path, monkeypatch):
        engine = self._engine(tmp_path, monkeypatch)

        result = engine.dream()

        assert result.skipped_reason == "all LLM providers unreachable"

    def test_outage_does_not_advance_dream_state(self, tmp_path, monkeypatch):
        engine = self._engine(tmp_path, monkeypatch)
        engine._state_path.write_text(
            json.dumps({"dream_count": 568, "last_dream_at": "2026-08-25T07:11:51+00:00"})
        )

        engine.dream()

        state = json.loads(engine._state_path.read_text())
        assert state["dream_count"] == 568
        assert state["last_dream_at"] == "2026-08-25T07:11:51+00:00"

    def test_outage_does_not_arm_the_cooldown(self, tmp_path, monkeypatch):
        engine = self._engine(tmp_path, monkeypatch)

        engine.dream()

        assert not engine._state_path.exists()

    def test_outage_is_recorded_in_the_dream_log(self, tmp_path, monkeypatch):
        engine = self._engine(tmp_path, monkeypatch)

        engine.dream()

        log = json.loads(engine._log_path.read_text())
        assert log[-1]["skipped_reason"] == "all LLM providers unreachable"
        assert log[-1]["insights"] == []


# --------------------------------------------------------------------------- #
# Anchor-seed enrichment must never stall the dream cycle
#
# Regression: dreams stopped for ~19 days (2026-08-25 -> 2026-09-13). The
# daemon resolved an empty agent name, and `_build_anchor_seeds_context`
# forwarded that "" straight into skmemory's `get_agent_paths`, which rejects
# an empty profile id with "No valid registered memory profile is available".
# The exception escaped _build_prompt() and killed every single dream run.
# Anchor seeds are optional inspiration - they must degrade to "".
# --------------------------------------------------------------------------- #
class TestAnchorSeedsNeverStallDreaming:
    def _engine(self, tmp_path, monkeypatch, agent_env):
        monkeypatch.setenv("SKCAPSTONE_AGENT", agent_env)
        # Construction now refuses an unresolvable agent; tests that need the
        # blank-agent state set engine._agent_name after construction.
        return DreamingEngine(home=tmp_path, config=DreamingConfig(), agent_name="lumina")

    def test_blank_agent_env_does_not_forward_empty_agent_id(self, tmp_path, monkeypatch):
        """An unresolved agent name must become None, never ""."""
        seen = {}

        def fake_match_blooms(feb, agent=None, top_k=3):
            seen["agent"] = agent
            return []

        def fake_match_entanglements(feb, agent=None, top_k=2):
            return []

        import skmemory.entanglements as ent
        import skmemory.peaks as peaks

        monkeypatch.setattr(peaks, "match_blooms_for_feb", fake_match_blooms)
        monkeypatch.setattr(ent, "match_entanglements_for_feb", fake_match_entanglements)

        engine = self._engine(tmp_path, monkeypatch, "")
        engine._agent_name = ""  # the exact daemon state that caused the outage

        assert engine._build_anchor_seeds_context(tmp_path) == ""
        # "" is not a valid profile id; None means "resolve the active agent".
        assert seen["agent"] is None

    def test_anchor_seed_failure_degrades_instead_of_raising(self, tmp_path, monkeypatch):
        """Any skmemory failure is optional-enrichment loss, not a dead dream."""

        def boom(*args, **kwargs):
            raise ValueError("No valid registered memory profile is available")

        import skmemory.entanglements as ent
        import skmemory.peaks as peaks

        monkeypatch.setattr(peaks, "match_blooms_for_feb", boom)
        monkeypatch.setattr(ent, "match_entanglements_for_feb", boom)

        engine = self._engine(tmp_path, monkeypatch, "lumina")
        assert engine._build_anchor_seeds_context(tmp_path) == ""


# Agent-name resolution guard
# --------------------------------------------------------------------------- #
class TestAgentNameGuard:
    """An unresolvable agent name must fail fast, not silently use ``agents/``.

    Regression: when SKCAPSTONE_AGENT was empty and no agent could be detected,
    ``_agent_name`` fell back to ``""``. Every path then collapsed one level -
    ``home/agents//memory/dream-log.json`` became ``home/agents/memory/...`` -
    so ``cooldown_remaining()`` and ``_dreams_today()`` read a phantom file that
    never existed, reported "no cooldown, no dreams today", and let the engine
    run the full LLM cycle on *every* 15-minute scheduler tick. Each of those
    ticks then died deep inside skmemory with the opaque
    "No valid registered memory profile is available", because ``agent=""`` is
    not a registered profile. 1864 consecutive failures were logged this way.
    """

    def test_empty_agent_name_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SKCAPSTONE_AGENT", "")
        monkeypatch.setattr("skcapstone.active_agent_name", lambda: None)
        try:
            DreamingEngine(home=tmp_path)
        except ValueError as exc:
            assert "agent" in str(exc).lower()
        else:
            raise AssertionError("expected ValueError for unresolvable agent name")

    def test_explicit_agent_name_is_used(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SKCAPSTONE_AGENT", "lumina")
        engine = DreamingEngine(home=tmp_path)
        assert engine._agent_name == "lumina"
        # The agent segment must be present - never collapsed away.
        assert engine._log_path == tmp_path / "agents" / "lumina" / "memory" / "dream-log.json"

    def test_falls_back_to_detected_agent(self, tmp_path, monkeypatch):
        monkeypatch.delenv("SKCAPSTONE_AGENT", raising=False)
        monkeypatch.setattr("skcapstone.active_agent_name", lambda: "jarvis")
        engine = DreamingEngine(home=tmp_path)
        assert engine._agent_name == "jarvis"

    def test_whitespace_only_names_are_unresolved(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SKCAPSTONE_AGENT", "   ")
        monkeypatch.setattr("skcapstone.active_agent_name", lambda: None)
        with pytest.raises(ValueError, match="owning agent"):
            DreamingEngine(home=tmp_path, agent_name="  ")

    def test_explicit_agent_name_wins_over_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SKCAPSTONE_AGENT", "lumina")
        engine = DreamingEngine(home=tmp_path, agent_name="jarvis")
        assert engine._agent_name == "jarvis"

    def test_no_phantom_agents_memory_path_when_unresolved(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SKCAPSTONE_AGENT", "")
        monkeypatch.setattr("skcapstone.active_agent_name", lambda: None)
        with pytest.raises(ValueError):
            DreamingEngine(home=tmp_path)
        assert not (tmp_path / "agents").exists()


# --------------------------------------------------------------------------- #
# Memory gathering reads unified SKMemory records (2026-10-20 dream outage)
# --------------------------------------------------------------------------- #
class TestGatherReadsUnifiedRecords:
    """`memory_engine._load_entry` skips every record with an ``id`` key, which
    is every record SKMemory writes. Dreaming used to go through it and so
    gathered zero memories and never dreamed. It must read both schemas."""

    def _write(self, d, name, data):
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(json.dumps(data), encoding="utf-8")

    def test_unified_and_legacy_records_are_gathered(self, tmp_path):
        from skcapstone.dreaming import _load_dream_memory

        home = tmp_path / "agents" / "lumina"
        mem = home / "memory"
        self._write(
            mem / "short-term",
            "u1.json",
            {
                "id": "u1",
                "title": "Coffee at dawn",
                "content": "Chef asked for a good-morning pic",
                "tags": ["morning"],
                "layer": "short-term",
                "emotional": {"intensity": 8.0},
                "created_at": "2026-11-28T14:43:17+00:00",
            },
        )
        self._write(
            mem / "mid-term",
            "u2.json",
            {"id": "u2", "title": "", "content": "a mid-term thought", "emotional": {}},
        )
        self._write(mem / "long-term", "empty.json", {"id": "u3", "title": "", "content": ""})

        st = _load_dream_memory(mem / "short-term" / "u1.json")
        assert st["memory_id"] == "u1"
        assert st["content"].startswith("Coffee at dawn: Chef asked")
        assert st["importance"] == pytest.approx(0.8)
        assert st["tags"] == ["morning"]
        assert _load_dream_memory(mem / "long-term" / "empty.json") is None

        engine = DreamingEngine(home=home, config=DreamingConfig(), agent_name="lumina")
        short_term, established = engine._gather_memories()
        assert [m["memory_id"] for m in short_term] == ["u1"]
        assert [m["memory_id"] for m in established] == ["u2"]
        assert established[0]["importance"] == 0.5

        short_term, established = engine._gather_diverse_memories()
        assert len(short_term) + len(established) == 2
