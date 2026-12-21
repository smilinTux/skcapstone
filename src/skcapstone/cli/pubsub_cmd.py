"""``skcapstone pubsub``: maintenance for the file-based pub/sub tree."""

from __future__ import annotations

import json
from pathlib import Path

import click

from ._common import AGENT_HOME, console


def register_pubsub_commands(main: click.Group) -> None:
    """Register the ``pubsub`` command group."""

    @main.group("pubsub")
    def pubsub() -> None:
        """Pub/sub maintenance (retention of ~/.skcapstone/pubsub)."""

    @pubsub.command("purge")
    @click.option(
        "--home",
        default=AGENT_HOME,
        type=click.Path(),
        show_default=True,
        help="Shared skcapstone root that holds pubsub/ (honors SKCAPSTONE_HOME).",
    )
    @click.option(
        "--max-age",
        "max_age_hours",
        default=168.0,
        show_default=True,
        type=click.FloatRange(min=1.0),
        help="Hard cap in hours: older files (by mtime) are removed unread.",
    )
    @click.option(
        "--time-budget",
        default=120.0,
        show_default=True,
        type=click.FloatRange(min=1.0),
        help="Stop after this many seconds; the next run carries on.",
    )
    @click.option(
        "--max-parse",
        default=20_000,
        show_default=True,
        type=click.IntRange(min=0),
        help="Open and parse at most this many younger files per run.",
    )
    @click.option("--dry-run", is_flag=True, help="Count what would be removed, remove nothing.")
    @click.option("--json", "as_json", is_flag=True, help="Print the report as JSON.")
    def purge(
        home: str,
        max_age_hours: float,
        time_budget: float,
        max_parse: int,
        dry_run: bool,
        as_json: bool,
    ) -> None:
        """Remove expired pub/sub messages, cheaply and within a budget.

        Files older than --max-age are removed from their mtime alone;
        younger ones are read to honour their own TTL. Covers
        pubsub/topics/*/msg-*.json, stale temp files and pubsub/dead-letter/.
        A missing pubsub directory is a no-op. Run hourly by
        skcapstone-pubsub-purge.timer.

        Examples:

            skcapstone pubsub purge --dry-run

            skcapstone pubsub purge --json
        """
        from ..pubsub_retention import purge_pubsub

        report = purge_pubsub(
            Path(home).expanduser() / "pubsub",
            max_age_seconds=max_age_hours * 3600,
            time_budget_seconds=time_budget,
            max_parse=max_parse,
            dry_run=dry_run,
        )
        if as_json:
            click.echo(json.dumps({**report.model_dump(), "removed": report.removed}))
            return
        verb = "would remove" if dry_run else "removed"
        console.print(
            f"pubsub purge: {verb} {report.removed} file(s) "
            f"(by age {report.removed_by_age}, expired {report.removed_expired}, "
            f"unreadable {report.removed_unreadable}, temp {report.removed_tmp}, "
            f"dead-letter {report.removed_dead_letter}); scanned {report.scanned}, "
            f"parsed {report.parsed}, kept {report.kept}, errors {report.errors}, "
            f"{report.elapsed_seconds}s"
        )
        if not report.complete:
            console.print(
                f"[yellow]incomplete: stopped by {report.stopped_by}; the next run continues[/]"
            )
