"""Tests for skcapstone.pubsub_retention (bounded, mtime-first pub/sub purge)."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from click.testing import CliRunner

from skcapstone.pubsub import PubSub
from skcapstone.pubsub_retention import purge_pubsub

DAY = 86400


def _write_msg(
    topic_dir: Path,
    name: str,
    *,
    age: float,
    ttl: int = DAY,
    published_age: float | None = None,
    body: str | None = None,
) -> Path:
    """Write a message file whose mtime (and published_at) is ``age`` seconds old."""
    topic_dir.mkdir(parents=True, exist_ok=True)
    path = topic_dir / name
    published = datetime.now(timezone.utc) - timedelta(
        seconds=age if published_age is None else published_age
    )
    if body is None:
        body = json.dumps(
            {
                "message_id": name,
                "topic": topic_dir.name,
                "sender": "skgateway",
                "payload": {"event": "prompt.classified"},
                "published_at": published.isoformat().replace("+00:00", "Z"),
                "ttl_seconds": ttl,
                "tags": ["warn"],
            }
        )
    path.write_text(body, encoding="utf-8")
    ts = time.time() - age
    os.utime(path, (ts, ts))
    return path


@pytest.fixture
def pubsub_dir(tmp_path: Path) -> Path:
    return tmp_path / "pubsub"


@pytest.fixture
def warn_dir(pubsub_dir: Path) -> Path:
    return pubsub_dir / "topics" / "skgateway.warn"


class TestPurgeRules:
    def test_missing_dir_is_noop(self, tmp_path: Path) -> None:
        report = purge_pubsub(tmp_path / "nope")
        assert report.removed == 0 and report.scanned == 0 and report.complete

    def test_fresh_message_kept(self, pubsub_dir: Path, warn_dir: Path) -> None:
        p = _write_msg(warn_dir, "msg-fresh.json", age=60)
        report = purge_pubsub(pubsub_dir)
        assert p.exists()
        assert report.kept == 1 and report.removed == 0

    def test_expired_by_ttl_removed(self, pubsub_dir: Path, warn_dir: Path) -> None:
        p = _write_msg(warn_dir, "msg-old.json", age=2 * DAY)
        report = purge_pubsub(pubsub_dir)
        assert not p.exists()
        assert report.removed_expired == 1 and report.parsed == 1

    def test_short_ttl_honoured(self, pubsub_dir: Path, warn_dir: Path) -> None:
        p = _write_msg(warn_dir, "msg-short.json", age=600, ttl=60)
        purge_pubsub(pubsub_dir)
        assert not p.exists()

    def test_published_at_is_authoritative_inside_cap(
        self, pubsub_dir: Path, warn_dir: Path
    ) -> None:
        """A rewritten (fresh mtime) message whose own TTL elapsed is removed."""
        p = _write_msg(warn_dir, "msg-rewritten.json", age=5, ttl=1, published_age=3600)
        purge_pubsub(pubsub_dir)
        assert not p.exists()

    def test_hard_cap_removes_without_parsing(self, pubsub_dir: Path, warn_dir: Path) -> None:
        # Long TTL, but older than the cap; body is not even JSON.
        p = _write_msg(warn_dir, "msg-ancient.json", age=8 * DAY, body="not json")
        report = purge_pubsub(pubsub_dir)
        assert not p.exists()
        assert report.removed_by_age == 1 and report.parsed == 0

    def test_long_ttl_inside_cap_kept(self, pubsub_dir: Path, warn_dir: Path) -> None:
        p = _write_msg(warn_dir, "msg-long.json", age=3 * DAY, ttl=5 * DAY)
        purge_pubsub(pubsub_dir)
        assert p.exists()

    def test_unreadable_uses_default_ttl_from_mtime(
        self, pubsub_dir: Path, warn_dir: Path
    ) -> None:
        young = _write_msg(warn_dir, "msg-bad-young.json", age=60, body="{")
        old = _write_msg(warn_dir, "msg-bad-old.json", age=2 * DAY, body="{")
        report = purge_pubsub(pubsub_dir)
        assert young.exists() and not old.exists()
        assert report.removed_unreadable == 1

    def test_other_files_untouched(self, pubsub_dir: Path, warn_dir: Path) -> None:
        other = _write_msg(warn_dir, "README.txt", age=30 * DAY, body="x")
        subs = pubsub_dir / "subscriptions.json"
        subs.write_text("{}", encoding="utf-8")
        os.utime(subs, (0, 0))
        purge_pubsub(pubsub_dir)
        assert other.exists() and subs.exists()

    def test_stale_tmp_removed_fresh_tmp_kept(self, pubsub_dir: Path, warn_dir: Path) -> None:
        old_py = _write_msg(warn_dir, ".msg-a.json.tmp", age=2 * 3600, body="x")
        old_node = _write_msg(warn_dir, ".msg-b.json.1a2b3c4d.tmp", age=2 * 3600, body="x")
        fresh = _write_msg(warn_dir, ".msg-c.json.tmp", age=10, body="x")
        report = purge_pubsub(pubsub_dir)
        assert not old_py.exists() and not old_node.exists() and fresh.exists()
        assert report.removed_tmp == 2

    def test_dead_letter_by_mtime(self, pubsub_dir: Path) -> None:
        dl = pubsub_dir / "dead-letter"
        old = _write_msg(dl, "x.json", age=8 * DAY, body="{}")
        nested = _write_msg(dl / "agent", "y.json", age=8 * DAY, body="{}")
        young = _write_msg(dl, "z.json", age=2 * DAY, body="{}")
        report = purge_pubsub(pubsub_dir)
        assert not old.exists() and not nested.exists() and young.exists()
        assert report.removed_dead_letter == 2

    def test_dry_run_removes_nothing(self, pubsub_dir: Path, warn_dir: Path) -> None:
        a = _write_msg(warn_dir, "msg-a.json", age=8 * DAY)
        b = _write_msg(warn_dir, "msg-b.json", age=2 * DAY)
        report = purge_pubsub(pubsub_dir, dry_run=True)
        assert a.exists() and b.exists()
        assert report.removed == 2 and report.dry_run


class TestBudgets:
    def test_max_parse_bounds_reads(self, pubsub_dir: Path, warn_dir: Path) -> None:
        for i in range(10):
            _write_msg(warn_dir, f"msg-{i}.json", age=2 * DAY)
        report = purge_pubsub(pubsub_dir, max_parse=3)
        assert report.parsed == 3 and report.removed_expired == 3
        assert not report.complete and report.stopped_by == "max_parse"
        # The next run carries on.
        report2 = purge_pubsub(pubsub_dir, max_parse=100)
        assert report2.removed_expired == 7 and report2.complete

    def test_max_parse_does_not_block_age_cap(self, pubsub_dir: Path, warn_dir: Path) -> None:
        for i in range(5):
            _write_msg(warn_dir, f"msg-ancient-{i}.json", age=10 * DAY)
        report = purge_pubsub(pubsub_dir, max_parse=0)
        assert report.removed_by_age == 5 and report.parsed == 0

    def test_time_budget_stops_run(self, pubsub_dir: Path, warn_dir: Path) -> None:
        for i in range(20):
            _write_msg(warn_dir, f"msg-{i}.json", age=10 * DAY)
        ticks = iter(range(10_000))
        report = purge_pubsub(pubsub_dir, time_budget_seconds=5, clock=lambda: next(ticks))
        assert not report.complete and report.stopped_by == "time_budget"
        assert 0 < report.removed_by_age < 20

    def test_large_backlog_within_time_budget(self, pubsub_dir: Path, warn_dir: Path) -> None:
        """A gateway-style backlog: old files go by mtime, no JSON parsing."""
        n_old, n_young = 30_000, 500
        warn_dir.mkdir(parents=True)
        body = json.dumps({"published_at": "2026-10-01T00:00:00Z", "ttl_seconds": DAY})
        old_ts = time.time() - 30 * DAY
        for i in range(n_old):
            p = warn_dir / f"msg-{i:06d}.json"
            p.write_text(body, encoding="utf-8")
            os.utime(p, (old_ts, old_ts))
        for i in range(n_young):
            _write_msg(warn_dir, f"msg-young-{i}.json", age=60)

        started = time.monotonic()
        report = purge_pubsub(pubsub_dir, time_budget_seconds=30)
        elapsed = time.monotonic() - started

        assert report.complete, report
        assert report.removed_by_age == n_old
        assert report.parsed == n_young  # only the young were opened
        assert report.kept == n_young
        assert elapsed < 15, f"purge of {n_old} files took {elapsed:.1f}s"
        assert len(os.listdir(warn_dir)) == n_young


class TestPubSubIntegration:
    def test_purge_expired_delegates(self, tmp_path: Path) -> None:
        bus = PubSub(tmp_path, agent_name="t")
        bus.publish("keep", {"a": 1}, ttl_seconds=DAY)
        old = _write_msg(tmp_path / "pubsub" / "topics" / "drop", "msg-x.json", age=2 * DAY)
        assert bus.purge_expired() == 1
        assert not old.exists()
        assert len(bus.poll("keep")) == 1


class TestCli:
    def test_purge_command_json(self, tmp_path: Path) -> None:
        from skcapstone.cli import main

        warn = tmp_path / "pubsub" / "topics" / "skgateway.warn"
        old = _write_msg(warn, "msg-old.json", age=8 * DAY)
        fresh = _write_msg(warn, "msg-fresh.json", age=60)
        result = CliRunner().invoke(main, ["pubsub", "purge", "--home", str(tmp_path), "--json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output.strip().splitlines()[-1])
        assert data["removed"] == 1 and data["removed_by_age"] == 1 and data["complete"]
        assert not old.exists() and fresh.exists()

    def test_purge_command_dry_run_text(self, tmp_path: Path) -> None:
        from skcapstone.cli import main

        warn = tmp_path / "pubsub" / "topics" / "skgateway.warn"
        old = _write_msg(warn, "msg-old.json", age=8 * DAY)
        result = CliRunner().invoke(
            main, ["pubsub", "purge", "--home", str(tmp_path), "--dry-run"]
        )
        assert result.exit_code == 0, result.output
        assert "would remove 1" in result.output
        assert old.exists()

    def test_purge_command_without_pubsub_dir(self, tmp_path: Path) -> None:
        from skcapstone.cli import main

        result = CliRunner().invoke(main, ["pubsub", "purge", "--home", str(tmp_path), "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output.strip().splitlines()[-1])["removed"] == 0
