"""GTD (Getting Things Done) inbox capture CLI commands."""

from __future__ import annotations

import asyncio
import json

import click
from rich.panel import Panel
from rich.table import Table

from ._common import console


def _print_queued(data: dict, title: str) -> bool:
    """Show a mutation spooled for the GTD owner host. True when it was one."""
    if not data.get("queued"):
        return False
    console.print()
    console.print(
        Panel(
            f"[bold yellow]Queued for owner {data.get('owner')}[/] ID: [cyan]{data.get('id')}[/]\n"
            f"[dim]{data.get('text', '')}[/]\n"
            "This host is not the GTD owner, so the lists change when the owner "
            "drains its spool (about every 10 minutes).",
            title=title,
            border_style="yellow",
        )
    )
    console.print()
    return True


def _print_overdue_intentions() -> None:
    """List overdue skmemory intentions first; silently nothing when unavailable."""
    from ..gtd_intentions import overdue_intentions

    rows = overdue_intentions()
    if not rows:
        return
    console.print()
    console.print(f"  [bold red]Overdue intentions ({len(rows)})[/]")
    for r in rows:
        console.print(
            f"  [red]![/] [cyan]{r['id']}[/] {r['title']} "
            f"[dim](due {r['due_at'].date()}, {r['overdue_days']}d overdue)[/]"
        )


def register_gtd_commands(main: click.Group) -> None:
    """Register the gtd command group."""

    @main.group()
    def gtd():
        """GTD inbox capture and management.

        Capture items to your GTD inbox, list inbox contents,
        and view status across all GTD lists. Data lives in
        ~/.skcapstone/coordination/gtd/ as JSON files.
        """

    @gtd.command("capture")
    @click.argument("text")
    @click.option(
        "--source",
        "-s",
        default="manual",
        type=click.Choice(["manual", "telegram", "email", "voice", "chi-estate", "nor-estate"]),
        help="Where this item came from.",
    )
    @click.option(
        "--privacy",
        "-p",
        default="private",
        type=click.Choice(["private", "team", "community", "public"]),
        help="Privacy level.",
    )
    @click.option(
        "--context", "-c", default=None, help="GTD context tag, e.g. @computer, @phone, @home."
    )
    @click.option(
        "--source-ref",
        default=None,
        help="Stable de-duplication key for this source, e.g. a mail thread id.",
    )
    @click.option(
        "--due",
        default=None,
        help="Create a skmemory time intention due then (ISO date/time or 'in N days').",
    )
    @click.option(
        "--remind",
        default=None,
        help="Create a skmemory reminder at this time (ISO date/time or 'in N days').",
    )
    def gtd_capture(text, source, privacy, context, source_ref, due=None, remind=None):
        """Capture an item to the GTD inbox.

        Example: skcapstone gtd capture "Buy milk" --context @errands --due "in 2 days"

        SPE P1.5 (card 4082d990): this used to inline its own
        load-append-save, taking no store lock and doing no dedupe, so two
        concurrent captures could lose one. It now goes through the same
        handler the MCP tool uses, which is the locked, atomic, deduped sink.
        """
        from .. import gtd_intentions
        from ..mcp_tools.gtd_tools import _handle_gtd_capture

        # Validate times BEFORE capturing: a typo must not half-do the command.
        when = {}
        for purpose, raw in (("due", due), ("remind", remind)):
            if raw is not None:
                try:
                    when[purpose] = gtd_intentions.parse_when(raw)
                except ValueError as exc:
                    raise click.ClickException(f"--{purpose}: {exc}") from exc

        payload = json.loads(
            asyncio.run(
                _handle_gtd_capture(
                    {
                        "text": text,
                        "source": source,
                        "privacy": privacy,
                        "context": context,
                        "source_ref": source_ref or "",
                    }
                )
            )[0].text
        )

        if payload.get("error"):
            raise click.ClickException(payload["error"])

        if payload.get("duplicate"):
            console.print()
            console.print(
                f"  [yellow]Duplicate[/] - ({payload.get('source')}, "
                f"{payload.get('source_ref')}) is already in the store. Nothing captured."
            )
            if when:
                console.print("  [yellow]--due/--remind not applied: no item id to link.[/]")
            console.print(f"  Inbox has [bold]{payload.get('inbox_count', 0)}[/] item(s).\n")
            return

        # The item is captured and durable. Intentions are best-effort on top:
        # if they are unavailable the item is kept and the command errors loudly.
        intention_error = None
        for purpose, dt in when.items():
            try:
                label = "Due" if purpose == "due" else "Reminder"
                gtd_intentions.ensure_intention(
                    payload["id"], purpose, f"{label}: {payload.get('text') or text}", dt
                )
            except gtd_intentions.IntentionsUnavailableError as exc:
                intention_error = str(exc)
                break

        def _fail_intentions() -> None:
            if intention_error:
                raise click.ClickException(
                    f"--due/--remind failed: {intention_error}. Item {payload['id']} was captured."
                )

        if _print_queued(payload, "GTD Inbox"):
            _fail_intentions()
            return

        console.print()
        console.print(
            Panel(
                f"[bold green]Captured![/] ID: [cyan]{payload['id']}[/]\n"
                f"[dim]{payload['text']}[/]\n"
                f"Source: {payload['source']}  Privacy: {payload['privacy']}"
                + (f"  Context: {payload['context']}" if payload.get("context") else ""),
                title="GTD Inbox",
                border_style="green",
            )
        )
        console.print(f"  Inbox now has [bold]{payload.get('inbox_count', 0)}[/] item(s).\n")
        for purpose in when:
            if not intention_error:
                console.print(f"  Intention set ({purpose}): {when[purpose].isoformat()}")
        _fail_intentions()

    @gtd.command("inbox")
    @click.option(
        "--limit", "-n", default=20, type=int, help="Maximum items to show (default: 20)."
    )
    def gtd_inbox(limit):
        """List current GTD inbox items (newest first)."""
        from ..mcp_tools.gtd_tools import _load_list

        inbox = _load_list("inbox")
        inbox.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        items = inbox[:limit]

        if not items:
            console.print("\n  [dim]Inbox is empty. Capture items with:[/]")
            console.print('  [cyan]skcapstone gtd capture "Your item text"[/]\n')
            return

        console.print()
        table = Table(
            show_header=True,
            header_style="bold",
            box=None,
            padding=(0, 2),
        )
        table.add_column("ID", style="cyan", max_width=14)
        table.add_column("Text", style="bold")
        table.add_column("Source", style="dim")
        table.add_column("Context", style="dim")
        table.add_column("Created", style="dim")

        for it in items:
            created = it.get("created_at", "")[:19].replace("T", " ")
            table.add_row(
                it.get("id", ""),
                it.get("text", "")[:60],
                it.get("source", ""),
                it.get("context", "") or "",
                created,
            )

        console.print(
            Panel(
                f"[bold]Inbox:[/] {len(inbox)} total, showing {len(items)}",
                title="GTD Inbox",
                border_style="bright_blue",
            )
        )
        console.print(table)
        console.print()

    @gtd.command("drain-spool")
    def gtd_drain_spool():
        """Fold the other hosts' GTD spools into the lists (owner host only).

        Non-owner hosts append their GTD writes to
        coordination/gtd/spool/<host>.jsonl; the host named in
        coordination/gtd/OWNER applies them. Run by
        skcapstone-gtd-drain.timer every 10 minutes on the owner. Elsewhere,
        or with no OWNER file, it reports and does nothing.
        """
        try:  # skos, when installed, owns the drain (same records, lock and offsets)
            from skos.gtd_ingest import drain_spool, is_owner, owner_host
        except Exception:
            from ..gtd_spool import drain_spool, is_owner, owner_host

        owner = owner_host()
        if owner is None:
            click.echo("no GTD OWNER configured; every host writes directly, nothing to drain")
            return
        if not is_owner():
            click.echo(f"not the GTD owner (owner is {owner}); nothing drained here")
            return
        click.echo(f"applied {drain_spool()} spooled op(s)")

    @gtd.command("verify")
    @click.option("--json", "as_json", is_flag=True, help="Machine-readable output.")
    def gtd_verify(as_json: bool):
        """Report provenance coverage over the GTD journal.

        Counts what actually landed, per state, so a degradation is visible
        instead of silent: verified, unsigned, invalid, unverifiable (no local
        trust roster, which is NOT the same as a bad signature), and pre-spe
        (events written before attribution existed).
        """
        from ..gtd_journal import verify

        report = verify()
        if as_json:
            click.echo(json.dumps(report, indent=2))
            return

        counts = report["counts"]
        console.print()
        console.print(f"  [bold]GTD journal provenance[/] · {report['total']} event(s)")
        styles = {
            "verified": "green",
            "unsigned": "yellow",
            "invalid": "bold red",
            "unverifiable": "cyan",
            "pre-spe": "dim",
        }
        for state, n in counts.items():
            console.print(f"    [{styles.get(state, 'white')}]{state:<13}[/] {n}")
        if not report["verifier_available"]:
            console.print(
                "\n  [dim]No local trust roster, so signatures could not be judged."
                " Nothing here is a failure.[/]"
            )
        for u in report.get("unknown_signers", []):
            console.print(
                f"  [cyan]unknown signer[/] {u['fingerprint'][:16]} "
                f"({', '.join(u['writers'])}): {u['events']} event(s), key not in"
                " this node's trust roster"
            )
        for p in report["problems"][:10]:
            console.print(
                f"  [red]invalid[/] {p['event_id'][:8]} {p['action']} {p['item_id']} "
                f"by {p['writer']} at {p['ts']}"
            )
        console.print()

    @gtd.command("status")
    @click.option("--brief", is_flag=True, help="One-line summary (for hooks / session start).")
    def gtd_status(brief: bool):
        """Summary of all GTD lists."""
        from ..mcp_tools.gtd_tools import _GTD_LISTS, _load_list

        if brief:
            from datetime import datetime, timezone

            counts = {name: len(_load_list(name)) for name in _GTD_LISTS}
            now = datetime.now(timezone.utc)
            stale = 0
            for p in _load_list("projects"):
                ts = p.get("moved_at") or p.get("created_at")
                try:
                    if ts and (now - datetime.fromisoformat(ts)).days >= 7:
                        stale += 1
                except (ValueError, TypeError):
                    pass
            stale_str = f" ({stale} stale)" if stale else ""
            click.echo(
                f"GTD: {counts.get('inbox', 0)} inbox · "
                f"{counts.get('next-actions', 0)} next · "
                f"{counts.get('projects', 0)} projects{stale_str} · "
                f"{counts.get('waiting-for', 0)} waiting · "
                f"{counts.get('someday-maybe', 0)} someday"
            )
            return

        console.print()
        total = 0
        rows = []
        for list_name in _GTD_LISTS:
            items = _load_list(list_name)
            count = len(items)
            total += count
            rows.append((list_name, count))

        table = Table(
            show_header=True,
            header_style="bold",
            box=None,
            padding=(0, 2),
        )
        table.add_column("List", style="bold")
        table.add_column("Count", style="cyan", justify="right")

        for name, count in rows:
            style = "bold yellow" if count > 0 else "dim"
            table.add_row(name, f"[{style}]{count}[/]")

        console.print(
            Panel(
                f"[bold]GTD Lists:[/] {total} total items across {len(rows)} lists",
                title="GTD Status",
                border_style="bright_blue",
            )
        )
        console.print(table)
        console.print()

    @gtd.command("clarify")
    @click.argument("item_id")
    @click.option("--actionable/--not-actionable", default=True, help="Is this item actionable?")
    @click.option(
        "--steps",
        "-s",
        default="single",
        type=click.Choice(["single", "multi"]),
        help="Single action or multi-step project.",
    )
    @click.option(
        "--priority",
        "-p",
        default="medium",
        type=click.Choice(["critical", "high", "medium", "low"]),
        help="Priority level.",
    )
    @click.option(
        "--energy",
        "-e",
        default="medium",
        type=click.Choice(["high", "medium", "low"]),
        help="Energy level required.",
    )
    @click.option(
        "--context", "-c", default=None, help="GTD context tag, e.g. @computer, @phone, @home."
    )
    @click.option(
        "--delegate-to",
        "-d",
        default=None,
        help="Person or agent to delegate to (routes to waiting-for).",
    )
    def gtd_clarify(item_id, actionable, steps, priority, energy, context, delegate_to):
        """Clarify an inbox item and route it to the appropriate list.

        Example: skcapstone gtd clarify abc123 --actionable --steps single
            --priority high --context @computer
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_clarify

        result = asyncio.get_event_loop().run_until_complete(
            _handle_gtd_clarify(
                {
                    "item_id": item_id,
                    "actionable": actionable,
                    "steps": steps,
                    "priority": priority,
                    "energy": energy,
                    "context": context,
                    "delegate_to": delegate_to,
                }
            )
        )
        data = json.loads(result[0].text)

        if "error" in data:
            console.print(f"\n  [bold red]Error:[/] {data['error']}\n")
            return

        if _print_queued(data, "GTD Clarify"):
            return

        console.print()
        console.print(
            Panel(
                f"[bold green]Clarified![/] ID: [cyan]{data['id']}[/]\n"
                f"[dim]{data['text']}[/]\n"
                f"Destination: [bold]{data['destination']}[/]  "
                f"Status: {data['status']}  Priority: {data.get('priority', '-')}  "
                f"Energy: {data.get('energy', '-')}"
                + (f"\nContext: {data['context']}" if data.get("context") else "")
                + (f"\nDelegated to: {data['delegate_to']}" if data.get("delegate_to") else ""),
                title="GTD Clarify",
                border_style="green",
            )
        )
        console.print()

    @gtd.command("move")
    @click.argument("item_id")
    @click.option(
        "--to",
        "destination",
        required=True,
        type=click.Choice(["next", "project", "waiting", "someday", "reference", "done"]),
        help="Destination list.",
    )
    def gtd_move(item_id, destination):
        """Move a GTD item to a different list.

        Example: skcapstone gtd move abc123 --to next
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_move

        result = asyncio.get_event_loop().run_until_complete(
            _handle_gtd_move(
                {
                    "item_id": item_id,
                    "destination": destination,
                }
            )
        )
        data = json.loads(result[0].text)

        if "error" in data:
            console.print(f"\n  [bold red]Error:[/] {data['error']}\n")
            return

        if _print_queued(data, "GTD Move"):
            return

        console.print()
        console.print(
            Panel(
                f"[bold green]Moved![/] ID: [cyan]{data['id']}[/]\n"
                f"[dim]{data['text']}[/]\n"
                f"From: [bold]{data['from']}[/] -> To: [bold]{data['to']}[/]",
                title="GTD Move",
                border_style="green",
            )
        )
        console.print()

    @gtd.command("reopen")
    @click.argument("item_id")
    @click.option(
        "--to",
        "destination",
        default=None,
        type=click.Choice(["next", "project", "waiting", "someday", "reference"]),
        help="Where to restore it. Defaults to the list it was archived from.",
    )
    def gtd_reopen(item_id, destination):
        """Reopen an archived item under its ORIGINAL id.

        The undo for `gtd done`. Restores the item to the list it came from
        (per the journal) and records the reversal as one more event, so the
        item's history stays intact instead of being recaptured under a new id.

        Example: skcapstone gtd reopen abc123
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_reopen

        data = json.loads(
            asyncio.run(
                _handle_gtd_reopen({"item_id": item_id, "destination": destination or ""})
            )[0].text
        )

        if "error" in data:
            raise click.ClickException(data["error"])

        if _print_queued(data, "GTD Reopen"):
            return

        console.print()
        console.print(
            Panel(
                f"[bold green]Reopened![/] ID: [cyan]{data['id']}[/]\n"
                f"[dim]{data['text']}[/]\n"
                f"Restored to: {data['to']}  Status: {data['status']}",
                title="GTD Reopen",
                border_style="green",
            )
        )
        console.print()

    @gtd.command("done")
    @click.argument("item_id")
    def gtd_done(item_id):
        """Mark a GTD item as done and archive it.

        Example: skcapstone gtd done abc123
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_done

        result = asyncio.get_event_loop().run_until_complete(
            _handle_gtd_done(
                {
                    "item_id": item_id,
                }
            )
        )
        data = json.loads(result[0].text)

        if "error" in data:
            console.print(f"\n  [bold red]Error:[/] {data['error']}\n")
            return

        if _print_queued(data, "GTD Done"):
            return

        console.print()
        console.print(
            Panel(
                f"[bold green]Done![/] ID: [cyan]{data['id']}[/]\n"
                f"[dim]{data['text']}[/]\n"
                f"Completed: {data['completed_at'][:19].replace('T', ' ')}\n"
                f"Archive now has [bold]{data['archive_count']}[/] item(s).",
                title="GTD Done",
                border_style="green",
            )
        )
        console.print()

    @gtd.command("next")
    @click.option(
        "--context",
        "-c",
        default=None,
        help="Filter by GTD context tag, e.g. @computer, @phone, @home.",
    )
    @click.option(
        "--energy",
        "-e",
        default=None,
        type=click.Choice(["high", "medium", "low"]),
        help="Filter by energy level required.",
    )
    @click.option(
        "--priority",
        "-p",
        default=None,
        type=click.Choice(["critical", "high", "medium", "low"]),
        help="Filter by priority level.",
    )
    @click.option(
        "--limit", "-n", default=10, type=int, help="Maximum items to show (default: 10)."
    )
    def gtd_next(context, energy, priority, limit):
        """View next actions filtered by context, energy, and/or priority.

        Example: skcapstone gtd next --context @computer --energy high --limit 5
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_next

        result = asyncio.run(
            _handle_gtd_next(
                {
                    "context": context,
                    "energy": energy,
                    "priority": priority,
                    "limit": limit,
                }
            )
        )
        data = json.loads(result[0].text)

        if "error" in data:
            console.print(f"\n  [bold red]Error:[/] {data['error']}\n")
            return

        _print_overdue_intentions()

        items = data.get("items", [])
        if not items:
            console.print("\n  [dim]No next actions found matching filters.[/]")
            filters = data.get("filters", {})
            active = {k: v for k, v in filters.items() if v}
            if active:
                console.print(f"  Filters: {active}\n")
            else:
                console.print("  [dim]Clarify inbox items to populate next actions.[/]\n")
            return

        console.print()
        table = Table(
            show_header=True,
            header_style="bold",
            box=None,
            padding=(0, 2),
        )
        table.add_column("ID", style="cyan", max_width=14)
        table.add_column("Text", style="bold")
        table.add_column("Priority", style="dim")
        table.add_column("Energy", style="dim")
        table.add_column("Context", style="dim")
        table.add_column("Created", style="dim")

        for it in items:
            created = it.get("created_at", "")[:19].replace("T", " ")
            pri = it.get("priority", "-") or "-"
            pri_style = {
                "critical": "bold red",
                "high": "bold yellow",
                "medium": "",
                "low": "dim",
            }.get(pri, "")
            table.add_row(
                it.get("id", ""),
                it.get("text", "")[:60],
                f"[{pri_style}]{pri}[/]" if pri_style else pri,
                it.get("energy", "-") or "-",
                it.get("context", "") or "",
                created,
            )

        console.print(
            Panel(
                f"[bold]Next Actions:[/] {data['total']} total, showing {data['showing']}",
                title="GTD Next Actions",
                border_style="bright_blue",
            )
        )
        console.print(table)
        console.print()

    @gtd.command("projects")
    @click.option(
        "--status",
        "-s",
        default="all",
        type=click.Choice(["active", "stale", "all"]),
        help="Filter by project status (default: all).",
    )
    @click.option(
        "--limit", "-n", default=10, type=int, help="Maximum items to show (default: 10)."
    )
    def gtd_projects(status, limit):
        """View GTD projects with status and activity info.

        Example: skcapstone gtd projects --status active
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_projects

        result = asyncio.get_event_loop().run_until_complete(
            _handle_gtd_projects(
                {
                    "status": status,
                    "limit": limit,
                }
            )
        )
        data = json.loads(result[0].text)

        if "error" in data:
            console.print(f"\n  [bold red]Error:[/] {data['error']}\n")
            return

        projects = data.get("projects", [])
        if not projects:
            console.print(
                f"\n  [dim]No projects found (filter: {data.get('filter', 'all')}).[/]\n"
            )
            return

        console.print()
        table = Table(
            show_header=True,
            header_style="bold",
            box=None,
            padding=(0, 2),
        )
        table.add_column("ID", style="cyan", max_width=14)
        table.add_column("Text", style="bold")
        table.add_column("Status", style="dim")
        table.add_column("Priority", style="dim")
        table.add_column("Days Since", style="dim", justify="right")
        table.add_column("Context", style="dim")

        for proj in projects:
            status_str = proj.get("status", "")
            status_style = "bold red" if status_str == "stale" else "green"
            days = proj.get("days_since_activity")
            days_str = str(days) if days is not None else "?"
            table.add_row(
                proj.get("id", ""),
                proj.get("text", "")[:60],
                f"[{status_style}]{status_str}[/]",
                proj.get("priority", "-") or "-",
                days_str,
                proj.get("context", "") or "",
            )

        console.print(
            Panel(
                f"[bold]Projects:[/] {data['total']} total, showing {data['showing']} (filter: {data.get('filter', 'all')})",  # noqa: E501
                title="GTD Projects",
                border_style="bright_blue",
            )
        )
        console.print(table)
        console.print()

    @gtd.command("waiting")
    @click.option(
        "--limit", "-n", default=10, type=int, help="Maximum items to show (default: 10)."
    )
    def gtd_waiting(limit):
        """View waiting-for items sorted by longest waiting.

        Example: skcapstone gtd waiting --limit 5
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_waiting

        result = asyncio.run(
            _handle_gtd_waiting(
                {
                    "limit": limit,
                }
            )
        )
        data = json.loads(result[0].text)

        if "error" in data:
            console.print(f"\n  [bold red]Error:[/] {data['error']}\n")
            return

        _print_overdue_intentions()

        items = data.get("items", [])
        if not items:
            console.print("\n  [dim]No waiting-for items found.[/]\n")
            return

        console.print()
        table = Table(
            show_header=True,
            header_style="bold",
            box=None,
            padding=(0, 2),
        )
        table.add_column("ID", style="cyan", max_width=14)
        table.add_column("Text", style="bold")
        table.add_column("Waiting On", style="dim")
        table.add_column("Waiting Since", style="dim")
        table.add_column("Days", style="dim", justify="right")

        for it in items:
            created = it.get("created_at", "")[:10]
            days = it.get("waiting_days")
            days_str = str(days) if days is not None else "?"
            days_style = (
                "bold red"
                if days is not None and days >= 14
                else ("bold yellow" if days is not None and days >= 7 else "")
            )
            table.add_row(
                it.get("id", ""),
                it.get("text", "")[:60],
                it.get("delegate_to", "") or "?",
                created,
                f"[{days_style}]{days_str}[/]" if days_style else days_str,
            )

        console.print(
            Panel(
                f"[bold]Waiting For:[/] {data['total']} total, showing {data['showing']}",
                title="GTD Waiting For",
                border_style="bright_blue",
            )
        )
        console.print(table)
        console.print()

    @gtd.command("sweep-waiting")
    def gtd_sweep_waiting():
        """Create one time intention per ownerless waiting-for item older than 14 days.

        Idempotent: keyed on the item id, so rerunning never duplicates.
        """
        from .. import gtd_intentions
        from ..mcp_tools.gtd_tools import _load_list

        try:
            made = gtd_intentions.sweep_waiting(_load_list("waiting-for"))
        except gtd_intentions.IntentionsUnavailableError as exc:
            raise click.ClickException(str(exc)) from exc
        console.print(f"\n  Waiting-for sweep: {len(made)} new intention(s).\n")

    @gtd.command("close-reminders")
    def gtd_close_reminders():
        """Close reminders whose GTD item is already archived.

        Run before ``skmemory intentions tick`` so finished work never alerts.
        """
        from .. import gtd_intentions
        from ..mcp_tools.gtd_tools import _GTD_LISTS, _load_archive, _load_list

        live = {str(i.get("id")) for name in _GTD_LISTS for i in _load_list(name)}
        archived = {str(i.get("id")) for i in _load_archive()}
        try:
            closed = gtd_intentions.close_archived(live, archived)
        except gtd_intentions.IntentionsUnavailableError as exc:
            raise click.ClickException(str(exc)) from exc
        console.print(f"\n  Closed {len(closed)} reminder(s) of archived items.\n")

    @gtd.command("review")
    def gtd_review():
        """Generate a GTD weekly review summary.

        Shows counts per list, oldest items, longest-waiting items,
        and stale projects.
        """
        from ..mcp_tools.gtd_tools import _handle_gtd_review

        result = asyncio.get_event_loop().run_until_complete(_handle_gtd_review({}))
        data = json.loads(result[0].text)

        console.print()

        # Counts table
        counts_table = Table(
            show_header=True,
            header_style="bold",
            box=None,
            padding=(0, 2),
        )
        counts_table.add_column("List", style="bold")
        counts_table.add_column("Count", style="cyan", justify="right")

        for name, count in data.get("counts", {}).items():
            style = "bold yellow" if count > 0 else "dim"
            counts_table.add_row(name, f"[{style}]{count}[/]")

        console.print(
            Panel(
                f"[bold]Weekly Review[/] - {data['total']} active items  |  "
                f"{data.get('inbox_needs_clarify', 0)} inbox items need clarifying",
                title="GTD Review",
                border_style="bright_blue",
            )
        )
        console.print(counts_table)

        # Oldest items
        oldest = data.get("oldest_items", [])
        if oldest:
            console.print("\n  [bold]Oldest Items:[/]")
            for it in oldest:
                created = it.get("created_at", "")[:10]
                console.print(
                    f"    [cyan]{it['id']}[/]  [{it['list']}]  {it['text']}  [dim]({created})[/]"
                )

        # Longest waiting
        waiting = data.get("longest_waiting", [])
        if waiting:
            console.print("\n  [bold]Longest Waiting:[/]")
            for it in waiting:
                created = it.get("created_at", "")[:10]
                delegate = it.get("delegate_to", "?")
                console.print(
                    f"    [cyan]{it['id']}[/]  -> {delegate}  {it['text']}  [dim]({created})[/]"
                )

        # Stale projects
        stale = data.get("stale_projects", [])
        if stale:
            console.print("\n  [bold]Stale Projects (7+ days):[/]")
            for it in stale:
                console.print(
                    f"    [cyan]{it['id']}[/]  {it['text']}  "
                    f"[bold red]({it['days_stale']} days)[/]"
                )

        console.print()

    @gtd.command("suggest")
    @click.argument("item_id")
    @click.option("--no-llm", is_flag=True, help="Heuristics only (skip the model).")
    def gtd_suggest(item_id, no_llm):
        """Show AI next-step options for a GTD item.

        Materializes a shadow card (gtd-<id>) and asks the suggestion engine,
        the same one behind the kanban 'Suggest next steps' button.

        Example: skcapstone gtd suggest 8f2c1a
        """
        from ..agent_run import suggest_next_steps
        from ..mcp_tools._helpers import _shared_root

        home = _shared_root()
        card_id = item_id if item_id.startswith("gtd-") else f"gtd-{item_id}"
        out = suggest_next_steps(home, card_id, use_llm=not no_llm)
        if out.get("error"):
            console.print(f"  [red]{out['error']}[/]  (unknown GTD item id?)")
            return
        console.print(
            f"\n  [bold]Next steps for[/] [cyan]{card_id}[/] "
            f"[dim](source: {out.get('source')})[/]\n"
        )
        colors = {"propose": "green", "dry-run": "yellow", "execute": "red"}
        for i, s in enumerate(out.get("suggestions", []), 1):
            mode = s.get("mode", "propose")
            c = colors.get(mode, "white")
            console.print(f"  [bold]{i}.[/] {s['text']}  [{c}]\\[{mode}][/]")
        console.print(
            f"\n  [dim]Queue one:[/] skcapstone gtd queue {item_id} "
            f'--instruction "..." --mode <mode>\n'
        )

    @gtd.command("queue")
    @click.argument("item_id")
    @click.option("--instruction", "-i", required=True, help="What the agent should do.")
    @click.option(
        "--mode",
        "-m",
        default="propose",
        type=click.Choice(["propose", "dry-run", "execute"]),
        help="propose (analyse) / dry-run (draft) / execute (draft PR).",
    )
    @click.option("--agent", "-a", default="lumina", help="Agent to dispatch.")
    def gtd_queue(item_id, instruction, mode, agent):
        """Queue an AI agent to work a GTD item (the terminal push-button).

        The runner is plan-only unless SKAI_RUNNER_LIVE=1, so this records the
        request and moves the shadow card to review. For GTD items, execute is
        clamped to draft-only: the agent prepares a draft, a human sends it.

        Example: skcapstone gtd queue 8f2c1a -i "Draft the reply" -m dry-run
        """
        from ..agent_run import request_run
        from ..mcp_tools._helpers import _shared_root

        home = _shared_root()
        card_id = item_id if item_id.startswith("gtd-") else f"gtd-{item_id}"
        r = request_run(home, card_id, instruction, agent=agent, mode=mode, requester="operator")
        if r.get("error"):
            console.print(f"  [red]{r['error']}[/]")
            return
        console.print(
            f"  [green]Queued[/] run [cyan]{r['run_id']}[/] on [cyan]{card_id}[/]  "
            f"[dim](mode: {mode}, agent: {agent}, state: {r['state']})[/]"
        )
