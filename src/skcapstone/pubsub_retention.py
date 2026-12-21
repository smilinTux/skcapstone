"""Bounded, cheap retention for the file-based pub/sub tree.

Every host with a ``~/.skcapstone/pubsub/`` directory needs expired messages
removed, whether or not the skcapstone daemon runs there. The publisher may not
be Python at all: skgateway (Node) writes ``msg-*.json`` files straight into
``pubsub/topics/<topic>/``, so neither ``PubSub.publish``'s own pruning nor
any daemon loop ever sees them. One gateway host collected 4.3 million files
that way, and a sweep that JSON-parsed each one was itself an IO storm.

So retention runs as its own small job (``skcapstone pubsub purge``, scheduled
by ``skcapstone-pubsub-purge.timer``) and keeps its cost bounded:

* **mtime first.** A message file's mtime is its publish time (both writers
  write a temp file and rename it, and Syncthing preserves mtimes). A file
  older than ``max_age_seconds`` (default 7 days, far above any TTL in the
  tree) is removed from ``stat`` alone, without being opened. That is what
  clears a large backlog.
* **Parse only the young.** A file inside the hard cap is read to honour its
  own ``ttl_seconds``, at most ``max_parse`` files per run.
* **Time budget.** The run stops after ``time_budget_seconds`` and reports
  that it was incomplete; the next run carries on. Files are streamed with
  ``os.scandir``, never listed, sorted or globbed into memory.
* **Dead letters** (``pubsub/dead-letter/``) are kept for inspection up to the
  same hard cap, by mtime only, then removed.
* **Temp leftovers** (``.msg-*.tmp`` from an interrupted atomic write) are
  removed once older than an hour.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from pydantic import BaseModel

#: Hard cap: any message or dead letter older than this (by mtime) is removed
#: without being read, whatever TTL it claims. The longest TTL any publisher in
#: the tree uses is 24 hours.
DEFAULT_MAX_AGE_SECONDS = 7 * 86400
#: Wall-clock budget for one run.
DEFAULT_TIME_BUDGET_SECONDS = 120.0
#: At most this many message files are opened and parsed in one run.
DEFAULT_MAX_PARSE = 20_000
#: Fallback TTL for a file inside the hard cap whose JSON cannot be read
#: (matches ``TopicMessage.ttl_seconds``' default).
DEFAULT_TTL_SECONDS = 86400
#: Temp files from an interrupted write are removed after this long.
STALE_TMP_SECONDS = 3600


class PurgeReport(BaseModel):
    """What one retention run did."""

    pubsub_dir: str
    dry_run: bool = False
    scanned: int = 0
    removed_by_age: int = 0
    removed_expired: int = 0
    removed_unreadable: int = 0
    removed_tmp: int = 0
    removed_dead_letter: int = 0
    parsed: int = 0
    kept: int = 0
    errors: int = 0
    complete: bool = True
    stopped_by: Optional[str] = None
    elapsed_seconds: float = 0.0

    @property
    def removed(self) -> int:
        """Total files removed (or, in a dry run, that would be)."""
        return (
            self.removed_by_age
            + self.removed_expired
            + self.removed_unreadable
            + self.removed_tmp
            + self.removed_dead_letter
        )


class _BudgetExhaustedError(Exception):
    """Internal: the time budget ran out."""


def _is_tmp(name: str) -> bool:
    return name.startswith(".msg-") and name.endswith(".tmp")


def _expired_by_content(path: str, now: float) -> Optional[bool]:
    """Return whether the message's own TTL has elapsed, or None if unreadable."""
    try:
        with open(path, "rb") as fh:
            data = json.loads(fh.read())
        published = data["published_at"]
        if isinstance(published, str):
            published_ts = datetime.fromisoformat(published.replace("Z", "+00:00"))
            if published_ts.tzinfo is None:
                published_ts = published_ts.replace(tzinfo=timezone.utc)
            published_at = published_ts.timestamp()
        else:
            published_at = float(published)
        ttl = float(data.get("ttl_seconds", DEFAULT_TTL_SECONDS))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return now > published_at + ttl


def purge_pubsub(
    pubsub_dir: Path,
    *,
    max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS,
    time_budget_seconds: Optional[float] = DEFAULT_TIME_BUDGET_SECONDS,
    max_parse: Optional[int] = DEFAULT_MAX_PARSE,
    dry_run: bool = False,
    now: Optional[float] = None,
    clock: Callable[[], float] = time.monotonic,
) -> PurgeReport:
    """Remove expired pub/sub messages under ``pubsub_dir``, within a budget.

    Args:
        pubsub_dir: The ``pubsub`` directory (``~/.skcapstone/pubsub``). A
            missing directory is a no-op.
        max_age_seconds: Hard cap by mtime; older files are removed unread.
        time_budget_seconds: Stop after this long (None: no limit).
        max_parse: Open and parse at most this many files (None: no limit).
            Once spent, younger files are kept for the next run.
        dry_run: Count what would be removed, remove nothing.
        now: Wall-clock "now" as a Unix timestamp (tests).
        clock: Monotonic clock for the time budget (tests).

    Returns:
        A :class:`PurgeReport`. ``complete`` is False when a budget stopped
        the run early.
    """
    pubsub_dir = Path(pubsub_dir)
    report = PurgeReport(pubsub_dir=str(pubsub_dir), dry_run=dry_run)
    wall_now = time.time() if now is None else now
    started = clock()
    deadline = None if time_budget_seconds is None else started + time_budget_seconds
    hard_cutoff = wall_now - max_age_seconds
    tmp_cutoff = wall_now - STALE_TMP_SECONDS

    def check_time() -> None:
        if deadline is not None and clock() > deadline:
            raise _BudgetExhaustedError

    def remove(path: str) -> bool:
        if dry_run:
            return True
        try:
            os.unlink(path)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            report.errors += 1
            return False

    def sweep_topic(topic_dir: str) -> None:
        try:
            it = os.scandir(topic_dir)
        except OSError:
            report.errors += 1
            return
        with it:
            for entry in it:
                check_time()
                name = entry.name
                is_msg = name.startswith("msg-") and name.endswith(".json")
                if not is_msg and not _is_tmp(name):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
                report.scanned += 1
                if not is_msg:
                    if mtime < tmp_cutoff and remove(entry.path):
                        report.removed_tmp += 1
                    continue
                if mtime < hard_cutoff:
                    if remove(entry.path):
                        report.removed_by_age += 1
                    continue
                if max_parse is not None and report.parsed >= max_parse:
                    if report.complete:
                        report.complete = False
                        report.stopped_by = "max_parse"
                    report.kept += 1
                    continue
                report.parsed += 1
                expired = _expired_by_content(entry.path, wall_now)
                if expired is None:
                    # Unreadable: no TTL to honour, fall back to the default
                    # TTL measured from the file's mtime.
                    if wall_now > mtime + DEFAULT_TTL_SECONDS and remove(entry.path):
                        report.removed_unreadable += 1
                    else:
                        report.kept += 1
                elif expired:
                    if remove(entry.path):
                        report.removed_expired += 1
                else:
                    report.kept += 1

    def sweep_dead_letter(path: str, depth: int = 0) -> None:
        try:
            it = os.scandir(path)
        except OSError:
            return
        with it:
            for entry in it:
                check_time()
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if depth < 2:
                            sweep_dead_letter(entry.path, depth + 1)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
                report.scanned += 1
                if mtime < hard_cutoff and remove(entry.path):
                    report.removed_dead_letter += 1

    try:
        topics_dir = pubsub_dir / "topics"
        if topics_dir.is_dir():
            with os.scandir(topics_dir) as it:
                topic_dirs = [e.path for e in it if e.is_dir(follow_symlinks=False)]
            for topic_dir in topic_dirs:
                sweep_topic(topic_dir)
        dead_letter = pubsub_dir / "dead-letter"
        if dead_letter.is_dir():
            sweep_dead_letter(str(dead_letter))
    except _BudgetExhaustedError:
        report.complete = False
        report.stopped_by = "time_budget"

    report.elapsed_seconds = round(clock() - started, 3)
    return report
