"""Tests for the Phase 4 AI next-steps runner (agent_run)."""

from __future__ import annotations

import pytest

from skcapstone import agent_run as ar
from skcapstone.card_store import CardStore, import_from_legacy
from skcapstone.coordination import Board, Task


@pytest.fixture
def home(tmp_path):
    board = Board(tmp_path)
    board.ensure_dirs()
    board.create_task(Task(id="t1", title="Wire 2FA verify", created_by="opus"))
    board.create_task(Task(id="c1", title="Cutover change", created_by="opus", tags=["change"]))
    import_from_legacy(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _reset_execute_dispatcher():
    """run_ai_runner_job now wires the execute mux (P4/c6a87139) every tick,
    which binds a home directory (tmp_path) into a module global. Without
    this reset, test_run_ai_runner_job_smoke would leak a mux bound to its
    own (torn-down) tmp_path into whatever test runs next."""
    ar.set_execute_dispatcher(None)
    yield
    ar.set_execute_dispatcher(None)


def test_request_run_attaches_queued(home):
    r = ar.request_run(home, "t1", "add tests and open a PR", agent="opus", mode="propose")
    assert r["ok"] and r["state"] == "queued"
    run = ar.current_run(home, "t1")
    assert run["state"] == "queued" and run["mode"] == "propose"
    assert run["instruction"].startswith("add tests")


def test_request_run_validation(home):
    assert "error" in ar.request_run(home, "t1", "x", mode="bogus")
    assert "error" in ar.request_run(home, "t1", "   ")
    assert "error" in ar.request_run(home, "nope", "do it")


def test_list_queued(home):
    ar.request_run(home, "t1", "do it")
    q = ar.list_queued(home)
    assert any(i["card_id"] == "t1" for i in q)


def test_gate_propose_and_execute():
    assert ar.gate("task", "propose")["allow_execute"] is True
    assert ar.gate("task", "dry-run")["allow_execute"] is True
    assert ar.gate("task", "execute")["allow_execute"] is True
    # change tickets cannot self-execute
    assert ar.gate("change", "execute")["allow_execute"] is False


def test_process_one_no_live_records_plan(home):
    ar.request_run(home, "t1", "do the thing", mode="propose")
    item = ar.list_queued(home)[0]
    out = ar.process_one(home, item)
    assert out["state"] == "needs-review" and out.get("planned")
    run = ar.current_run(home, "t1")
    assert run["state"] == "needs-review"
    assert any(a["atype"] == "response" for a in run["activity"])
    # card moved to review
    assert CardStore(home).fold("t1").status.value == "review"


def test_process_one_change_execute_is_gated(home):
    # a change-kind ticket in execute mode must be gated (needs-review, not executed).
    # (kind=change comes from ITIL change cards; simulate that kind on the item.)
    ar.request_run(home, "c1", "deploy it", mode="execute")
    run = ar.current_run(home, "c1")
    item = {"card_id": "c1", "kind": "change", "run": run}
    out = ar.process_one(home, item)
    assert out["state"] == "needs-review" and out.get("gated") is True
    run = ar.current_run(home, "c1")
    assert any(a["atype"] == "elicitation" for a in run["activity"])


def test_process_one_live_dispatch(home, monkeypatch):
    monkeypatch.setenv("SKAI_RUNNER_LIVE", "1")
    ar.request_run(home, "t1", "run it", mode="dry-run")
    item = ar.list_queued(home)[0]
    calls = {}

    def dispatcher(ctx):
        calls["ctx"] = ctx
        return {
            "summary": "did the thing",
            "activity": [{"atype": "action", "text": "ran tests"}],
            "links": {"pr": "#42"},
        }

    out = ar.process_one(home, item, dispatcher=dispatcher)
    assert out["state"] == "needs-review"
    assert calls["ctx"]["instruction"] == "run it"
    run = ar.current_run(home, "t1")
    assert run["links"].get("pr") == "#42"
    assert any(a["text"] == "ran tests" for a in run["activity"])


def test_run_ai_runner_job_smoke(home, monkeypatch):
    # zero-arg job entrypoint should process queued runs against SHARED_ROOT
    import skcapstone

    monkeypatch.setattr(skcapstone, "SHARED_ROOT", str(home), raising=False)
    ar.request_run(home, "t1", "do it", mode="propose")
    ar.run_ai_runner_job()  # no exception; records a plan
    assert ar.current_run(home, "t1")["state"] == "needs-review"


def test_queue_ai_endpoint_and_capability(home, monkeypatch):
    from starlette.testclient import TestClient

    from skcapstone.dashboard import create_app

    client = TestClient(create_app(home))

    # open (no token configured) -> queues
    r = client.post(
        "/api/card/t1/queue-ai",
        json={"instruction": "add tests", "agent": "opus", "mode": "propose"},
        headers={"X-SK-Actor": "chef"},
    )
    assert r.status_code == 200 and r.json()["ok"]
    run = client.get("/api/card/t1").json()["card"]["meta"]["agent_run"]
    assert run["state"] == "queued" and run["agent"] == "opus"
    assert run["requester"] == "chef"

    # with a token configured -> must present it
    monkeypatch.setenv("SKAI_QUEUE_TOKEN", "s3cret")
    bad = client.post("/api/card/t1/queue-ai", json={"instruction": "x"})
    assert bad.status_code == 403
    good = client.post(
        "/api/card/t1/queue-ai", json={"instruction": "x"}, headers={"X-SK-Capability": "s3cret"}
    )
    assert good.status_code == 200 and good.json()["ok"]


def test_suggest_heuristic(home):
    d = ar.suggest_next_steps(home, "t1", use_llm=False)
    assert d["source"] == "heuristic"
    assert len(d["suggestions"]) >= 3
    assert all(
        "text" in s and s["mode"] in ("propose", "dry-run", "execute") for s in d["suggestions"]
    )


def test_ensure_card_and_suggest_for_itil(tmp_path):
    from skcapstone.itil import ITILManager

    mgr = ITILManager(tmp_path)
    inc = mgr.create_incident(title="skmem-pg down", severity="sev2", created_by="lumina")
    # incident is not yet a CardStore card; suggest should materialize it
    d = ar.suggest_next_steps(tmp_path, inc.id, use_llm=False)
    assert d["suggestions"] and d["source"] == "heuristic"
    # incident heuristics mention investigation
    assert any(
        "investigate" in s["text"].lower() or "root cause" in s["text"].lower()
        for s in d["suggestions"]
    )
    # and we can queue an AI run on the ITIL ticket
    r = ar.request_run(tmp_path, inc.id, "investigate root cause", mode="propose")
    assert r["ok"]
    assert ar.current_run(tmp_path, inc.id)["state"] == "queued"


def test_change_suggestions_execute_is_prepare_worded(tmp_path):
    # CM P2.1: change-kind execute is no longer suppressed in the heuristic
    # suggestions; it is worded as a prepare (draft-PR) action, matching the
    # gate() carve-out for proposed/reviewing changes.
    from skcapstone.itil import ITILManager

    mgr = ITILManager(tmp_path)
    ch = mgr.propose_change(title="Gateway cutover", created_by="lumina")
    d = ar.suggest_next_steps(tmp_path, ch.id, use_llm=False)
    execute_suggestions = [s for s in d["suggestions"] if s["mode"] == "execute"]
    assert execute_suggestions
    assert "prepare" in execute_suggestions[0]["text"].lower()


def test_suggestions_route(home):
    from starlette.testclient import TestClient

    from skcapstone.dashboard import create_app

    client = TestClient(create_app(home))
    d = client.get("/api/card/t1/ai-suggestions?llm=0").json()
    assert d["suggestions"] and d["source"] == "heuristic"


def test_clip_summary_keeps_the_beginning():
    from skcapstone.agent_run import _clip_summary

    assert _clip_summary("short") == "short"
    text = "First line of the report.\n" + "x" * 200
    out = _clip_summary(text, limit=100)
    assert out.startswith("First line of the report.")
    assert "trimmed" in out


# ---------------------------------------------------------------------------
# list_queued cache (skcapstone #1400): refold only cards whose files changed
# ---------------------------------------------------------------------------


def _count_folds(monkeypatch):
    calls = {"n": 0}
    real = CardStore.fold

    def counting(self, card_id):
        calls["n"] += 1
        return real(self, card_id)

    monkeypatch.setattr(CardStore, "fold", counting)
    return calls


def test_list_queued_reuses_unchanged_cards(home, monkeypatch):
    ar._QUEUED_CACHE.clear()
    calls = _count_folds(monkeypatch)
    assert ar.list_queued(home) == []
    first = calls["n"]
    assert first == len(CardStore(home).list_card_ids())
    assert ar.list_queued(home) == []
    assert calls["n"] == first  # nothing changed, nothing refolded


def test_list_queued_sees_a_new_run_and_its_completion(home, monkeypatch):
    ar._QUEUED_CACHE.clear()
    assert ar.list_queued(home) == []
    calls = _count_folds(monkeypatch)
    ar.request_run(home, "t1", "do it")
    calls["n"] = 0  # request_run folds the card itself
    q = ar.list_queued(home)
    assert [i["card_id"] for i in q] == ["t1"]
    assert calls["n"] == 1  # only the card that changed
    # the result matches a full uncached fold
    ar._QUEUED_CACHE.clear()
    assert ar.list_queued(home) == q


def test_list_queued_returns_copies(home):
    ar._QUEUED_CACHE.clear()
    ar.request_run(home, "t1", "do it")
    ar.list_queued(home)[0]["run"]["state"] = "mutated"
    assert ar.list_queued(home)[0]["run"]["state"] == "queued"


def test_list_queued_legacy_change_drops_the_cache(home, monkeypatch):
    ar._QUEUED_CACHE.clear()
    ar.list_queued(home)
    calls = _count_folds(monkeypatch)
    monkeypatch.setattr(ar, "_legacy_signature", lambda h: ("changed",))
    ar.list_queued(home)
    assert calls["n"] == len(CardStore(home).list_card_ids())


def test_list_queued_without_legacy_signature_never_caches(home, monkeypatch):
    ar._QUEUED_CACHE.clear()
    monkeypatch.setattr(ar, "_legacy_signature", lambda h: None)
    ar.list_queued(home)
    calls = _count_folds(monkeypatch)
    ar.list_queued(home)
    assert calls["n"] == len(CardStore(home).list_card_ids())
