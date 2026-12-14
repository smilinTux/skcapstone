"""
Sovereign stack health diagnostics.

Checks every component of the sovereign agent stack and reports
pass/fail with actionable fix suggestions. Works from any terminal.

Usage:
    skcapstone doctor
    skcapstone doctor --json
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

#: Total wall-clock seconds the memory drift checks may spend per doctor run.
DRIFT_BUDGET_SECONDS = 120.0
#: Ceiling for one ``skmemory health`` call. lumina on noroc2027 (41k
#: memories) takes about 25 s, so the old 30 s ceiling sat right at the edge.
DRIFT_AGENT_TIMEOUT_SECONDS = 60.0
#: Concurrent ``skmemory health`` subprocesses.
DRIFT_WORKERS = 4


@dataclass
class Check:
    """A single diagnostic check result.

    Attributes:
        name: Short check identifier.
        description: Human-readable description.
        passed: Whether the check passed.
        detail: Extra info (version, path, count, etc.).
        fix: Suggested fix if the check failed.
        category: Grouping (packages, identity, memory, transport, etc.).
        unknown: The check could not answer its question (offline, missing
            tool, unsupported layout). Distinct from BOTH pass and fail on
            purpose: reporting an unanswerable check as a pass is a lie, and
            reporting it as a failure trains people to ignore the category.
            An unknown counts toward neither ``passed_count`` nor
            ``failed_count``; it is surfaced on its own.
    """

    name: str
    description: str
    passed: bool
    detail: str = ""
    fix: str = ""
    category: str = "general"
    unknown: bool = False


@dataclass
class DiagnosticReport:
    """Full diagnostic report across all categories.

    Attributes:
        checks: All check results.
        agent_home: Path to the agent home directory.
    """

    checks: list[Check] = field(default_factory=list)
    agent_home: str = ""

    @property
    def passed_count(self) -> int:
        """Number of checks that passed (an unknown is not a pass)."""
        return sum(1 for c in self.checks if c.passed and not c.unknown)

    @property
    def failed_count(self) -> int:
        """Number of checks that failed (an unknown is not a failure either)."""
        return sum(1 for c in self.checks if not c.passed and not c.unknown)

    @property
    def unknown_count(self) -> int:
        """Number of checks that could not answer their question."""
        return sum(1 for c in self.checks if c.unknown)

    @property
    def total_count(self) -> int:
        """Total number of checks."""
        return len(self.checks)

    @property
    def all_passed(self) -> bool:
        """Whether every check passed."""
        return self.failed_count == 0

    def to_dict(self) -> dict:
        """Serialize to a JSON-friendly dict.

        Returns:
            dict: Full report data.
        """
        return {
            "agent_home": self.agent_home,
            "passed": self.passed_count,
            "failed": self.failed_count,
            "unknown": self.unknown_count,
            "total": self.total_count,
            "all_passed": self.all_passed,
            "checks": [
                {
                    "name": c.name,
                    "category": c.category,
                    "description": c.description,
                    "passed": c.passed,
                    "unknown": c.unknown,
                    "detail": c.detail,
                    "fix": c.fix,
                }
                for c in self.checks
            ],
        }


def run_diagnostics(
    home: Path,
    deep: bool = False,
    all_agents: bool = False,
    drift_budget: float = DRIFT_BUDGET_SECONDS,
) -> DiagnosticReport:
    """Run all diagnostic checks against the sovereign agent stack.

    Args:
        home: Agent home directory (~/.skcapstone).
        deep: Also run the slow, network-bound checks (currently the
            content comparison of each editable checkout against its
            released artifact). Off by default so session-start runs stay
            fast and work offline.
        all_agents: Sweep memory drift across EVERY agent folder on this
            node instead of the active agent plus registered memory
            profiles. See :func:`_check_memory_drift`.
        drift_budget: Wall-clock seconds the memory drift checks may use in
            total. Agents not reached in time come back ``unknown``.

    Returns:
        DiagnosticReport with results for every check.
    """
    report = DiagnosticReport(agent_home=str(home))

    report.checks.extend(_check_packages())
    report.checks.extend(_check_source_drift(deep=deep))
    report.checks.extend(_check_system_tools())
    report.checks.extend(_check_agent_home(home))
    report.checks.extend(_check_identity(home))
    report.checks.extend(_check_identity_consistency(home))
    report.checks.extend(_check_memory(home))
    report.checks.extend(_check_memory_drift(home, all_agents=all_agents, budget=drift_budget))
    report.checks.extend(_check_memory_sync_timer(home))
    report.checks.extend(_check_io_priority())
    report.checks.extend(_check_transport())
    report.checks.extend(_check_sync(home))
    report.checks.extend(_check_sync_conflicts(home))
    report.checks.extend(_check_stignore(home))
    report.checks.extend(_check_multi_writer_layouts(home))
    report.checks.extend(_check_scheduler(home))
    report.checks.extend(_check_systemd_runtime(home))
    report.checks.extend(_check_store_integrity(home))
    report.checks.extend(_check_crontab_targets())
    report.checks.extend(_check_estate(home))
    report.checks.extend(_check_codex())
    report.checks.extend(_check_harness_env(home))
    report.checks.extend(_check_versions())
    report.checks.extend(_check_deploy(deep=deep))

    return report


# ---------------------------------------------------------------------------
# Estate bootstrap checks (category "estate").
#
# Every check below exists because a second estate was stood up from scratch
# and the item was MISSING, with nothing in the codebase to create it and
# nothing to report its absence. Each one names the exact fix, and each one
# reports the real state: a question this host cannot answer comes back
# ``unknown``, never a pass.
#
# The checks also police the estate-versus-host split described in
# :mod:`skcapstone.estate`. ``~/.skcapstone`` is ONE Syncthing folder shared
# by every node, so a host-local value written into it hands every node the
# same wrong answer. That is the bug class that produces an estate where
# every node believes it is the control node, and ``estate:host-local-leak``
# exists to catch it on its own terms.
# ---------------------------------------------------------------------------

#: The bounded lifecycle seat timers that still ship. A seat without its timer
#: never runs, which is the state that reported ok=True with no workflow layer.
#: The paused Atlas, Seraph and Niobe seats were retired and have no timer.
SEAT_CYCLE_TIMERS = tuple(f"skfleet-{seat}.timer" for seat in ("link", "mero"))

#: Files in the SYNCED estate tree that are cheap to read and plausible
#: places for a host-local variable to be pasted. Deliberately a short,
#: bounded list: the estate tree holds thousands of card files and a full
#: scan would make ``doctor`` unusable.
_SYNCED_ENV_GLOBS = ("*.env", "*.conf", "config/*.env", "config/*.conf", "config/*.sh")


def _check_estate_seat_control_plane(home: Path) -> Check:
    """Verify the estate has elected a host to run the five lifecycle seats.

    Args:
        home: Agent home directory (the synced estate tree).

    Returns:
        One Check in the ``estate`` category.
    """
    from .estate import local_host
    from .lifecycle_seats import LIFECYCLE_SEATS

    path = home / "coordination" / "seat-control-plane.json"
    fix = f"skcapstone coord bootstrap --home {home}"
    if not path.exists():
        return Check(
            name="estate:seat-control-plane",
            description="Lifecycle seat control plane",
            passed=False,
            detail=(
                f"{path} is absent, so all five lifecycle seats "
                "(atlas, link, mero, niobe, seraph) refuse to run"
            ),
            fix=fix,
            category="estate",
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Check(
            name="estate:seat-control-plane",
            description="Lifecycle seat control plane",
            passed=False,
            detail=f"{path} is unreadable: {exc}",
            fix=f"Repair or delete the file, then run: {fix}",
            category="estate",
        )
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        return Check(
            name="estate:seat-control-plane",
            description="Lifecycle seat control plane",
            passed=False,
            detail=f"{path} is not a schema_version 1 control record",
            fix=f"Repair or delete the file, then run: {fix}",
            category="estate",
        )
    active = str(data.get("active_host") or "")
    seats = data.get("seats")
    if not active or not isinstance(seats, dict) or set(seats) != set(LIFECYCLE_SEATS):
        return Check(
            name="estate:seat-control-plane",
            description="Lifecycle seat control plane",
            passed=False,
            detail=(
                f"{path} must name an active_host and all five lifecycle seats; "
                f"it names host={active or 'none'} seats={sorted(seats) if isinstance(seats, dict) else seats}"  # noqa: E501
            ),
            fix=f"Repair or delete the file, then run: {fix}",
            category="estate",
        )
    unpinned = sorted(
        seat for seat, hosts in seats.items() if not isinstance(hosts, list) or active not in hosts
    )
    if unpinned:
        return Check(
            name="estate:seat-control-plane",
            description="Lifecycle seat control plane",
            passed=False,
            detail=f"{path} does not place {', '.join(unpinned)} on active_host {active}",
            fix=f"Repair or delete the file, then run: {fix}",
            category="estate",
        )
    here = local_host()
    # active_host naming ANOTHER host is correct and expected on every node
    # that is not the elected one. It is estate-wide truth, an election that
    # guarantees exactly one host dispatches, so a non-elected node reading
    # someone else's name is the system working.
    where = "this host" if active == here else f"{active} (this host is {here}, not elected)"
    return Check(
        name="estate:seat-control-plane",
        description="Lifecycle seat control plane",
        passed=True,
        detail=f"five seats elected on {where}",
        category="estate",
    )


def _check_estate_skmail_helper() -> Check:
    """Verify the ``skmail`` helper the seats shell out to is resolvable.

    Seats resolve it via ``$SKMAIL_BIN``, then the interpreter's own bin
    directory, then ``PATH`` (``seat_mail._mail_command``). When none of the
    three answer, every seat reports ``mailbox_error: skmail_not_found``.

    Returns:
        One Check in the ``estate`` category.
    """
    from .seat_mail import _mail_command

    resolved = _mail_command()
    if resolved:
        return Check(
            name="estate:skmail-helper",
            description="skmail coordination helper",
            passed=True,
            detail=resolved,
            category="estate",
        )
    return Check(
        name="estate:skmail-helper",
        description="skmail coordination helper",
        passed=False,
        detail=(
            "not on $SKMAIL_BIN, beside the running interpreter, or on PATH; "
            "every seat will report mailbox_error: skmail_not_found"
        ),
        fix=(
            "install -m 755 <skcapstone checkout>/scripts/fleet/skmail "
            f"{Path(sys.executable).parent / 'skmail'}"
        ),
        category="estate",
    )


def _check_estate_observation_feed(home: Path) -> Check:
    """Verify the Link seat has a readable, fresh observation feed.

    Args:
        home: Agent home directory (the synced estate tree).

    Returns:
        One Check in the ``estate`` category.
    """
    path = home / "coordination" / "link-observations.json"
    if not path.exists():
        return Check(
            name="estate:link-observation-feed",
            description="Link observation feed",
            passed=False,
            detail=f"{path} is absent, so the link seat returns observation_feed_missing",
            fix=f"skcapstone coord bootstrap --home {home}",
            category="estate",
        )
    try:
        from .link_observation_feed import ObservationFeedError, load_observation_feed

        feed = load_observation_feed(path)
    except ObservationFeedError as exc:
        stale = str(exc) == "observation_feed_stale"
        return Check(
            name="estate:link-observation-feed",
            description="Link observation feed",
            passed=False,
            detail=f"{path}: {exc}",
            fix=(
                "systemctl --user enable --now skfleet-link-producer.timer"
                if stale
                else f"Delete the file and re-run: skcapstone coord bootstrap --home {home}"
            ),
            category="estate",
        )
    except Exception as exc:  # noqa: BLE001 - doctor must never crash the report
        return Check(
            name="estate:link-observation-feed",
            description="Link observation feed",
            passed=False,
            unknown=True,
            detail=f"{path} could not be evaluated: {type(exc).__name__}: {exc}",
            category="estate",
        )
    return Check(
        name="estate:link-observation-feed",
        description="Link observation feed",
        passed=True,
        detail=f"fresh, {len(feed.records)} observation(s) at revision {feed.source_revision}",
        category="estate",
    )


def _env_d_node_files() -> list[Path]:
    """Return host-local ``environment.d`` files that set ``SKFLEET_NODE``."""
    from .estate import NODE_ENV, environment_d_dir

    found: list[Path] = []
    directory = environment_d_dir()
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.conf")):
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(line.strip().startswith(f"{NODE_ENV}=") for line in body.splitlines()):
            found.append(path)
    return found


def _check_estate_node_env() -> Check:
    """Verify ``SKFLEET_NODE`` is persisted host-locally, not only in a unit.

    It used to be set ONLY inside a systemd unit, so the timer-driven seats
    saw it and nothing else did: every interactive ``skcapstone fleet ...``
    call failed with "no such node object".

    Returns:
        One Check in the ``estate`` category.
    """
    from .estate import NODE_ENV, environment_d_dir, node_name

    persisted = _env_d_node_files()
    live = os.environ.get(NODE_ENV, "")
    expected = node_name()
    if persisted:
        return Check(
            name="estate:fleet-node-env",
            description=f"{NODE_ENV} persisted for every shell on this host",
            passed=True,
            detail=(
                f"{', '.join(str(p) for p in persisted)}"
                + (f"; live value {live}" if live else "; not yet in this shell's environment")
            ),
            category="estate",
        )
    return Check(
        name="estate:fleet-node-env",
        description=f"{NODE_ENV} persisted for every shell on this host",
        passed=False,
        detail=(
            f"no {NODE_ENV}= assignment in {environment_d_dir()}"
            + (
                f"; it is set to {live} in this process only, which a new shell will not see"
                if live
                else "; interactive `skcapstone fleet ...` will fail with 'no such node object'"
            )
            + ". This value is HOST-LOCAL: every node has a different one, so it belongs "
            "under XDG config and must never be written into the synced ~/.skcapstone tree"
        ),
        fix=(
            f"skcapstone coord bootstrap (writes {environment_d_dir() / 'skfleet-node.conf'} "
            f"with {NODE_ENV}={expected}), then log in again or run: "
            f"systemctl --user import-environment {NODE_ENV}"
        ),
        category="estate",
    )


def _sknoded_interval(unit_dir: Path) -> tuple[Optional[int], str]:
    """Read the ``--interval`` seconds from the installed ``sknoded.service``.

    Args:
        unit_dir: The systemd user unit directory to read.

    Returns:
        An ``(interval, detail)`` tuple. ``interval`` is ``None`` when the
        unit is absent or states no interval, and ``detail`` says which.
    """
    path = unit_dir / "sknoded.service"
    if not path.is_file():
        return None, f"{path} is not installed"
    try:
        body = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, f"{path} is unreadable: {exc}"
    match = re.search(r"^ExecStart=.*?--interval\s+(\d+)", body, re.MULTILINE)
    if not match:
        return None, f"{path} states no --interval on its ExecStart"
    return int(match.group(1)), str(path)


def _check_estate_sknoded_interval(unit_dir: Path) -> Check:
    """Verify sknoded beats often enough that a healthy node never reads Dead.

    Args:
        unit_dir: The systemd user unit directory to read.

    Returns:
        One Check in the ``estate`` category.
    """
    from .fleet.node_controller import DEAD_AFTER_S, NOT_READY_AFTER_S

    # Three beats before NotReady: one lost beat must be noise, not a phase
    # transition. An interval at or above NOT_READY_AFTER_S guarantees the
    # opposite, which is how a healthy node read as Dead between its beats.
    ceiling = NOT_READY_AFTER_S // 3
    interval, detail = _sknoded_interval(unit_dir)
    if interval is None:
        return Check(
            name="estate:sknoded-interval",
            description="sknoded beat interval versus the liveness thresholds",
            passed=False,
            unknown=True,
            detail=detail,
            category="estate",
        )
    if interval <= ceiling:
        return Check(
            name="estate:sknoded-interval",
            description="sknoded beat interval versus the liveness thresholds",
            passed=True,
            detail=(
                f"--interval {interval}s, at or under the {ceiling}s ceiling "
                f"(NOT_READY_AFTER_S={NOT_READY_AFTER_S}, DEAD_AFTER_S={DEAD_AFTER_S})"
            ),
            category="estate",
        )
    phase = "Dead" if interval >= DEAD_AFTER_S else "NotReady"
    return Check(
        name="estate:sknoded-interval",
        description="sknoded beat interval versus the liveness thresholds",
        passed=False,
        detail=(
            f"--interval {interval}s in {detail} exceeds the {ceiling}s ceiling "
            f"(NOT_READY_AFTER_S={NOT_READY_AFTER_S}, DEAD_AFTER_S={DEAD_AFTER_S}), "
            f"so a healthy node reads as {phase} between its own beats"
        ),
        fix=(
            f"Set ExecStart=... sknoded --interval {ceiling} in {unit_dir / 'sknoded.service'}, "
            "then: systemctl --user daemon-reload && systemctl --user restart sknoded.service"
        ),
        category="estate",
    )


def _check_estate_seat_units(unit_dir: Path, home: Path) -> Check:
    """Verify the bounded lifecycle seat timers are installed on this host.

    Args:
        unit_dir: The systemd user unit directory to read.

    Returns:
        One Check in the ``estate`` category.
    """
    if not unit_dir.is_dir():
        return Check(
            name="estate:seat-units",
            description="Bounded lifecycle seat units installed",
            passed=False,
            unknown=True,
            detail=f"{unit_dir} does not exist, so no unit can be observed",
            category="estate",
        )
    from .estate import local_host

    control = home / "coordination" / "seat-control-plane.json"
    try:
        elected = json.loads(control.read_text(encoding="utf-8")).get("active_host")
    except (OSError, ValueError, AttributeError):
        elected = None
    if elected and elected != local_host():
        return Check(
            name="estate:seat-units",
            description="Bounded lifecycle seat units installed",
            passed=True,
            detail=f"seat host is {elected}; this host is not elected",
            category="estate",
        )
    missing = [name for name in SEAT_CYCLE_TIMERS if not (unit_dir / name).is_file()]
    if not missing:
        return Check(
            name="estate:seat-units",
            description="Bounded lifecycle seat units installed",
            passed=True,
            detail=f"all {len(SEAT_CYCLE_TIMERS)} seat timers present in {unit_dir}",
            category="estate",
        )
    return Check(
        name="estate:seat-units",
        description="Bounded lifecycle seat units installed",
        passed=False,
        detail=(
            f"{len(missing)} of {len(SEAT_CYCLE_TIMERS)} seat timers absent from {unit_dir}: "
            f"{', '.join(missing)}. The workflow layer does not run on this host"
        ),
        fix=(
            "bash <skcapstone checkout>/scripts/install.sh   # lays the units down, then "
            "systemctl --user enable --now " + " ".join(missing)
        ),
        category="estate",
    )


def _check_estate_unit_entrypoints(unit_dir: Path) -> Check:
    """Verify every installed SKFleet unit names a python module that exists.

    A unit whose ``ExecStart`` runs ``python -m <module>`` for a module that
    is not installed fails the instant it is enabled, and systemd reports
    only a generic start failure. ``skfleet-niobe-shadow.service`` shipped in
    exactly that state and nobody noticed, so this check asks the question
    directly instead of waiting for the unit to be enabled.

    Args:
        unit_dir: The systemd user unit directory to read.

    Returns:
        One Check in the ``estate`` category.
    """
    if not unit_dir.is_dir():
        return Check(
            name="estate:unit-entrypoints",
            description="Installed SKFleet units name importable modules",
            passed=False,
            unknown=True,
            detail=f"{unit_dir} does not exist, so no unit can be observed",
            category="estate",
        )
    broken: list[str] = []
    examined = 0
    for path in sorted(unit_dir.glob("skfleet-*.service")):
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r"^ExecStart=.*?-m\s+(skcapstone[\w.]*)", body, re.MULTILINE)
        if not match:
            continue
        examined += 1
        module = match.group(1)
        try:
            if importlib.util.find_spec(module) is None:
                broken.append(f"{path.name} -> {module}")
        except (ImportError, ValueError):
            broken.append(f"{path.name} -> {module}")
    if not broken:
        return Check(
            name="estate:unit-entrypoints",
            description="Installed SKFleet units name importable modules",
            passed=True,
            detail=f"{examined} unit(s) checked, every ExecStart module importable",
            category="estate",
        )
    return Check(
        name="estate:unit-entrypoints",
        description="Installed SKFleet units name importable modules",
        passed=False,
        detail=f"{len(broken)} unit(s) name a missing module: {'; '.join(broken)}",
        fix=(
            "Remove the unit, or install the package that provides its module. A unit "
            "that names a module nobody ships fails the instant it is enabled"
        ),
        category="estate",
    )


def _check_estate_host_local_leak(home: Path) -> Check:
    """Report host-local values found inside the SYNCED estate tree.

    This is a defect in its own right, not a symptom. ``~/.skcapstone`` is
    one Syncthing folder shared by every node, so a variable that answers a
    question about ONE machine hands every node in the estate the first
    machine's answer. That is the exact mechanism that produces an estate
    where every node believes it is the control node.

    Args:
        home: Agent home directory (the synced estate tree).

    Returns:
        One Check in the ``estate`` category.
    """
    from .estate import HOST_LOCAL_ENV_NAMES

    leaks: list[str] = []
    for pattern in _SYNCED_ENV_GLOBS:
        for path in sorted(home.glob(pattern)):
            if not path.is_file():
                continue
            try:
                body = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in body.splitlines():
                stripped = line.strip().removeprefix("export ").strip()
                for name in HOST_LOCAL_ENV_NAMES:
                    if stripped.startswith(f"{name}="):
                        leaks.append(f"{path.name}: {name}")
    if not leaks:
        return Check(
            name="estate:host-local-leak",
            description="No host-local value inside the synced estate tree",
            passed=True,
            detail=(f"none of {', '.join(HOST_LOCAL_ENV_NAMES)} assigned under {home}"),
            category="estate",
        )
    unique = sorted(set(leaks))
    return Check(
        name="estate:host-local-leak",
        description="No host-local value inside the synced estate tree",
        passed=False,
        detail=(
            f"{len(unique)} host-local assignment(s) inside the SYNCED tree {home}: "
            f"{'; '.join(unique)}. Every node syncs this file and inherits one host's answer"
        ),
        fix=(
            "Move each assignment out of ~/.skcapstone into the host-local XDG config "
            "($XDG_CONFIG_HOME/environment.d/, default ~/.config/environment.d/), which "
            "is per-machine and never synced"
        ),
        category="estate",
    )


def _check_estate(home: Path) -> list[Check]:
    """Run every estate bootstrap check.

    Args:
        home: Agent home directory (the synced estate tree).

    Returns:
        List of Check results in the ``estate`` category.
    """
    from .estate import xdg_config_home

    unit_dir = xdg_config_home() / "systemd" / "user"
    checks = [
        _check_estate_seat_control_plane(home),
        _check_estate_skmail_helper(),
        _check_estate_observation_feed(home),
        _check_estate_node_env(),
        _check_estate_host_local_leak(home),
    ]
    if platform.system() != "Linux":
        checks.extend(
            Check(
                name=name,
                description=description,
                passed=False,
                unknown=True,
                detail=f"systemd user units are a Linux concept; this host is {platform.system()}",
                category="estate",
            )
            for name, description in (
                (
                    "estate:sknoded-interval",
                    "sknoded beat interval versus the liveness thresholds",
                ),
                ("estate:seat-units", "Bounded lifecycle seat units installed"),
                ("estate:unit-entrypoints", "Installed SKFleet units name importable modules"),
            )
        )
        return checks
    checks.append(_check_estate_sknoded_interval(unit_dir))
    checks.append(_check_estate_seat_units(unit_dir, home))
    checks.append(_check_estate_unit_entrypoints(unit_dir))
    return checks


def multi_writer_migrations(home: Path) -> list[tuple[str, Path]]:
    """Return legacy shared-writer layouts still present under *home*.

    These are the *causes* behind ``sync:conflicts``, not the symptom. Each is
    a single file that every node re-reads and rewrites, which is what produced
    the recurring ``.sync-conflict-*`` churn tracked in prb-7810b08e. The
    conflict-free replacement is one append-only file per writer.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        ``(label, path)`` for each legacy layout found.
    """
    found: list[tuple[str, Path]] = []
    activity = home / "skcode" / "activity" / "events.jsonl"
    if activity.exists():
        found.append(("skcode activity journal", activity))
    fallbacks = home / "fallbacks.json"
    if fallbacks.exists():
        found.append(("LLM fallback log", fallbacks))
    return found


def _check_multi_writer_layouts(home: Path) -> list[Check]:
    """Flag shared single-file stores that every node rewrites in place.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        A single Check, passed only when every store is partitioned per writer.
    """
    legacy = multi_writer_migrations(home) if home.exists() else []
    if not legacy:
        return [
            Check(
                name="sync:multi-writer",
                description="Replicated stores are partitioned per writer",
                passed=True,
                detail="no shared read-modify-write stores",
                category="sync",
            )
        ]
    return [
        Check(
            name="sync:multi-writer",
            description="Shared single-file stores rewritten by every node",
            passed=False,
            detail=", ".join(f"{label} ({path.name})" for label, path in legacy),
            fix=(
                "skcapstone doctor --fix migrates these to per-writer files "
                "(<agent>@<node>) so replication cannot conflict "
                "(root cause: prb-7810b08e)."
            ),
            category="sync",
        )
    ]


#: How many conflict paths ``sync:conflicts`` prints. The count is always exact; the
#: list is capped so a flood (hundreds of copies) does not bury the rest of the report.
_CONFLICT_PATHS_SHOWN = 10


def _check_sync_conflicts(home: Path) -> list[Check]:
    """Detect Syncthing sync-conflict files under the shared root.

    Recurring ``.sync-conflict-*`` files signal concurrent multi-node writes to
    the same synced file (root cause tracked in prb-7810b08e). Reports a count
    and the affected top-level areas. Cleanup is intentionally left to a human:
    the authoritative copy must be chosen per file, so this check warns rather
    than auto-deleting.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        A single Check, passed only when no conflict files exist.
    """
    conflicts: list[Path] = []
    if home.exists():
        # os.walk with .stversions pruned, not Path.rglob: chiap04's shared
        # root holds ~2.7M entries (318k of them in .stversions), and rglob
        # built a Path for every one before filtering (18 s there).
        for dirpath, dirnames, filenames in os.walk(home):
            if ".stversions" in dirnames:
                dirnames.remove(".stversions")
            conflicts.extend(
                Path(dirpath, n) for n in dirnames + filenames if ".sync-conflict-" in n
            )
    if not conflicts:
        return [
            Check(
                name="sync:conflicts",
                description="No Syncthing sync-conflict files",
                passed=True,
                detail="clean",
                category="sync",
            )
        ]
    areas = sorted({p.relative_to(home).parts[0] for p in conflicts})
    shown = sorted(str(p.relative_to(home)) for p in conflicts)[:_CONFLICT_PATHS_SHOWN]
    more = len(conflicts) - len(shown)
    paths = "; ".join(shown) + (f"; (+{more} more)" if more > 0 else "")
    return [
        Check(
            name="sync:conflicts",
            description="Syncthing sync-conflict files present",
            passed=False,
            detail=f"{len(conflicts)} conflict file(s) in: {', '.join(areas)}. Paths: {paths}",
            fix=(
                "List with: find ~/.skcapstone -name '*.sync-conflict-*' ; keep "
                "the authoritative copy and remove stale duplicates "
                "(root cause: prb-7810b08e)."
            ),
            category="sync",
        )
    ]


def _check_stignore(home: Path) -> list[Check]:
    """Check the Syncthing ignore layout against SYNCTHING_IGNORE_STANDARD. Report only.

    ``.stignore`` is never synced, so per-node copies drift (one node lacked the
    ``/secrets`` rule another had). The standard puts the rules in a synced
    ``.stignore-shared`` and makes ``.stignore`` a shim that includes it. The effective
    rules come from the Syncthing daemon (``/rest/db/ignores``) when it answers, else
    from the files. A GPU worker's allowlist ``.stignore`` is a recognised variant, not
    a violation. Nothing here changes a file; the fix text names the command.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        Four checks: shim, shared file, shared-file drift, critical rules.
    """
    from .stignore_layout import diagnose

    if not home.is_dir():
        return []
    diag = diagnose(home)
    found = {f.code: f for f in diag.findings}
    worker = diag.kind == "worker"
    fix_install = "skcapstone sync stignore"
    checks: list[Check] = []

    if "not_shim" in found:
        checks.append(
            Check(
                name="sync:stignore-shim",
                description=".stignore is the shim that includes .stignore-shared",
                passed=False,
                detail=found["not_shim"].detail,
                fix="skcapstone sync stignore --migrate",
                category="sync",
            )
        )
    else:
        checks.append(
            Check(
                name="sync:stignore-shim",
                description=".stignore is the shim that includes .stignore-shared",
                passed=True,
                detail="worker allowlist (no include by design)" if worker else "shim",
                category="sync",
            )
        )

    if "shared_missing" in found:
        checks.append(
            Check(
                name="sync:stignore-shared",
                description=".stignore-shared present",
                passed=False,
                detail=found["shared_missing"].detail,
                fix=fix_install,
                category="sync",
            )
        )
    else:
        checks.append(
            Check(
                name="sync:stignore-shared",
                description=".stignore-shared present",
                passed=True,
                detail="not used on a worker allowlist" if worker else "present",
                category="sync",
            )
        )

    drift = found.get("shared_drift")
    checks.append(
        Check(
            name="sync:stignore-shared-drift",
            description=".stignore-shared matches the packaged canonical version",
            passed=drift is None,
            detail=drift.detail if drift else "identical" if not worker else "n/a on a worker",
            fix=(
                "Report only. If the packaged version is behind, update "
                "src/skcapstone/defaults/.stignore-shared; if this node is behind, edit "
                ".stignore-shared once (it syncs to every node)."
                if drift
                else ""
            ),
            category="sync",
        )
    )

    crit = [f for f in diag.findings if f.code in ("critical_missing", "daemon_ignore_error")]
    if diag.kind == "absent":
        checks.append(
            Check(
                name="sync:stignore-critical-rules",
                description="Critical ignore rules in the effective ruleset",
                passed=False,
                detail="no .stignore, so nothing is ignored",
                fix=fix_install,
                category="sync",
            )
        )
    else:
        checks.append(
            Check(
                name="sync:stignore-critical-rules",
                description="Critical ignore rules in the effective ruleset",
                passed=not crit,
                detail=(
                    "; ".join(f.detail for f in crit)
                    if crit
                    else f"all present (read from {diag.source})"
                ),
                fix=(
                    "Add the rule to .stignore-shared once (it syncs to every node); on a "
                    "worker, add it to .stignore above the allowlist."
                    if crit
                    else ""
                ),
                category="sync",
            )
        )
    return checks


def _check_scheduler(home: Path) -> list[Check]:
    """Validate the skscheduler config (jobs.yaml) and its cron dependency.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        Checks for jobs.yaml parseability (an optional file) and croniter
        availability (required for cron-style schedules).
    """
    checks: list[Check] = []
    jobs_path = home / "config" / "jobs.yaml"
    if not jobs_path.exists():
        checks.append(
            Check(
                name="scheduler:config",
                description="skscheduler jobs.yaml",
                passed=True,
                detail="not configured (optional)",
                category="system",
            )
        )
    else:
        try:
            from .scheduler_jobs import load_jobs_with_dropins

            jobs = load_jobs_with_dropins(jobs_path)
            checks.append(
                Check(
                    name="scheduler:config",
                    description="skscheduler jobs.yaml parses",
                    passed=True,
                    detail=f"{len(jobs)} job(s)",
                    category="system",
                )
            )
        except Exception as exc:  # noqa: BLE001 - report any parse failure
            checks.append(
                Check(
                    name="scheduler:config",
                    description="skscheduler jobs.yaml parse error",
                    passed=False,
                    detail=str(exc)[:120],
                    fix="Fix the YAML in ~/.skcapstone/config/jobs.yaml",
                    category="system",
                )
            )
    try:
        import croniter  # noqa: F401

        checks.append(
            Check(
                name="scheduler:croniter",
                description="croniter installed (cron schedules)",
                passed=True,
                detail="ok",
                category="system",
            )
        )
    except ImportError:
        checks.append(
            Check(
                name="scheduler:croniter",
                description="croniter missing (cron schedules unavailable)",
                passed=False,
                fix="pip install croniter",
                category="system",
            )
        )
    return checks


def _check_crontab_targets() -> list[Check]:
    """Report user crontab entries whose target script does not exist.

    Read-only (``crontab -l`` only). Never fails hard: no crontab is a pass,
    and an unavailable ``crontab`` binary is ``unknown``. Removal of dead
    entries is a separate operation, this only reports them.
    """
    from skcapstone.cron_audit import audit_crontab, read_crontab

    name, desc = "cron:missing-targets", "Crontab entries point at existing scripts"
    text, note = read_crontab()
    if text is None:
        return [Check(name, desc, True, note, category="cron", unknown=True)]
    if not text.strip():
        return [Check(name, desc, True, note or "crontab is empty", category="cron")]
    try:
        audit = audit_crontab(text)
    except Exception as exc:  # parser bug must never break doctor
        return [
            Check(name, desc, True, f"crontab parse error: {exc}", category="cron", unknown=True)
        ]
    if not audit.findings:
        detail = f"{audit.entries} entries, all targets exist"
        if audit.unresolved:
            detail += f" ({audit.unresolved} unresolvable variable targets skipped)"
        return [Check(name, desc, True, detail, category="cron")]
    shown = "; ".join(f"line {f.line_no}: {f.target}" for f in audit.findings[:10])
    more = len(audit.findings) - 10
    if more > 0:
        shown += f"; +{more} more"
    return [
        Check(
            name,
            desc,
            False,
            f"{len(audit.findings)} of {audit.entries} entries missing a target: {shown}",
            fix="Review `crontab -l`: restore the script or remove the entry.",
            category="cron",
        )
    ]


def _systemd_unit_files(unit_dir: Path) -> list[str]:
    """List installed SK* systemd unit files in *unit_dir*.

    Only the framework's own units (``skcapstone*`` / ``skcomms*`` service and
    timer files) are considered, so a shared user-systemd directory full of
    unrelated units does not pollute the result.

    Args:
        unit_dir: The systemd user unit directory to scan.

    Returns:
        Sorted unit file names (e.g. ``skcapstone.service``). Empty when the
        directory is absent or holds no SK* units.
    """
    if not unit_dir.is_dir():
        return []
    names: set[str] = set()
    for prefix in ("skcapstone", "skcomms"):
        for suffix in ("*.service", "*.timer"):
            for path in unit_dir.glob(prefix + suffix):
                names.add(path.name)
    return sorted(names)


def _failed_sk_units() -> tuple[Optional[list[str]], str]:
    """Return the SK* systemd user units currently in the ``failed`` state.

    Uses ``systemctl --user list-units --state=failed`` so failed *template
    instances* (e.g. ``skcapstone@lumina.service``) are caught even though they
    have no standalone unit file. Read-only.

    Returns:
        A ``(failed, error)`` tuple. ``failed`` is the list of failed SK* unit
        names, or ``None`` if the query itself could not be run (in which case
        ``error`` explains why). ``failed == []`` means no SK* unit is failed.
    """
    try:
        proc = subprocess.run(
            [
                "systemctl",
                "--user",
                "list-units",
                "--all",
                "--state=failed",
                "--no-legend",
                "--plain",
                "--no-pager",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    if proc.returncode != 0:
        return None, (proc.stderr or proc.stdout).strip()[:120]
    failed: list[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if not parts:
            continue
        unit = parts[0]
        if unit.startswith(("skcapstone", "skcomms")):
            failed.append(unit)
    return sorted(failed), ""


def _check_systemd_runtime(home: Path) -> list[Check]:
    """Verify the systemd runtime layer for the SK* daemon and timers.

    Read-only diagnostics for the user-level systemd services that run the
    sovereign stack (the ``skcapstone`` daemon plus the ``skcomms`` heartbeat /
    queue-drain timers). Reports, in the ``systemd`` category:

    1. ``systemd:available``: whether a ``systemctl --user`` session exists.
       On non-Linux hosts or in containers/CI without a user manager this is a
       graceful informational pass and the remaining checks are skipped, so the
       family never FAILs where systemd is simply absent.
    2. ``systemd:units-installed``: how many SK* unit files are installed under
       ``~/.config/systemd/user``. Zero is an informational pass (the daemon may
       be run by another harness, e.g. Claude Code / Hermes), not a failure.
    3. ``systemd:failed-units``: no installed SK* unit (or template instance) is
       in the ``failed`` state.
    4. ``systemd:unit-drift``: every installed unit file is byte-identical to
       the packaged copy that ships in the wheel (``data/systemd``). A mismatch
       means the host is running a stale unit and should re-run install.

    Args:
        home: Agent home directory (unused today; kept for signature parity with
            the other check families and future per-agent instance checks).

    Returns:
        List of Check results in the ``systemd`` category.
    """
    from . import systemd as sysd

    # 1. Availability gate: degrade gracefully off Linux or without a manager.
    if platform.system() != "Linux" or not sysd.systemd_available():
        return [
            Check(
                name="systemd:available",
                description="systemd user session",
                passed=True,
                detail="not available (skipping systemd runtime checks)",
                category="systemd",
            )
        ]

    checks: list[Check] = [
        Check(
            name="systemd:available",
            description="systemd user session",
            passed=True,
            detail="systemctl --user responsive",
            category="systemd",
        )
    ]

    # 2. Installed SK* unit files.
    unit_dir = sysd.SYSTEMD_USER_DIR
    installed = _systemd_unit_files(unit_dir)
    checks.append(
        Check(
            name="systemd:units-installed",
            description="SK* systemd units installed",
            passed=True,
            detail=(
                f"{len(installed)} unit(s): {', '.join(installed)}"
                if installed
                else "none installed (daemon not managed by systemd, optional)"
            ),
            fix=(
                "" if installed else "Install the daemon service with: skcapstone daemon install"
            ),
            category="systemd",
        )
    )

    # 3. No SK* unit in the failed state (catches template instances too).
    failed, err = _failed_sk_units()
    if failed is None:
        checks.append(
            Check(
                name="systemd:failed-units",
                description="No failed SK* systemd units",
                passed=True,
                detail=f"could not query failed units: {err}",
                category="systemd",
            )
        )
    else:
        checks.append(
            Check(
                name="systemd:failed-units",
                description="No failed SK* systemd units",
                passed=not failed,
                detail="clean" if not failed else f"failed: {', '.join(failed)}",
                fix=(
                    ""
                    if not failed
                    else "Inspect with: systemctl --user status "
                    f"{failed[0]} ; journalctl --user -u {failed[0]} -n 50"
                ),
                category="systemd",
            )
        )

    # 4. Installed unit files match the packaged copies (no stale-unit drift).
    bundled = sysd.BUNDLED_DIR
    drifted: list[str] = []
    for name in installed:
        packaged = bundled / name
        if not packaged.exists():
            continue
        try:
            if (unit_dir / name).read_bytes() != packaged.read_bytes():
                drifted.append(name)
        except OSError:
            continue
    if not installed:
        checks.append(
            Check(
                name="systemd:unit-drift",
                description="Installed units match packaged tree",
                passed=True,
                detail="no units installed",
                category="systemd",
            )
        )
    else:
        checks.append(
            Check(
                name="systemd:unit-drift",
                description="Installed units match packaged tree",
                passed=not drifted,
                detail=(
                    f"{len(installed)} unit(s) in sync"
                    if not drifted
                    else f"stale: {', '.join(drifted)}"
                ),
                fix=(
                    ""
                    if not drifted
                    else "Reinstall units to pick up packaged changes: "
                    "skcapstone daemon install ; systemctl --user daemon-reload"
                ),
                category="systemd",
            )
        )

    return checks


def _scan_json_store(files: list[Path], *, jsonl: bool) -> tuple[int, list[str]]:
    """Parse a set of store files, returning (scanned, unreadable descriptions).

    Args:
        files: Candidate store files to parse.
        jsonl: When True each non-empty line must be valid JSON (append-only
            event logs); when False the whole file must be a single JSON value.

    Returns:
        ``(scanned, problems)`` where *scanned* is the number of existing files
        examined and *problems* is a list of ``"name: reason"`` strings for any
        file that failed to parse.
    """
    scanned = 0
    problems: list[str] = []
    for path in files:
        if not path.exists():
            continue
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            problems.append(f"{path.name}: unreadable ({exc})")
            continue
        try:
            if jsonl:
                for lineno, line in enumerate(text.splitlines(), start=1):
                    if line.strip():
                        json.loads(line)
            else:
                json.loads(text) if text.strip() else None
        except json.JSONDecodeError as exc:
            problems.append(f"{path.name}: {exc}")
    return scanned, problems


def _check_store_integrity(home: Path) -> list[Check]:
    """Verify the on-disk coordination stores parse cleanly (read-only).

    A corrupt or half-written store file silently breaks ``coord``, ``gtd`` and
    ``itil`` fold-on-read. This family parses the store files without mutating
    them and reports the first parse failure per store, in the ``store``
    category:

    1. ``store:cards``: every ``cards/<id>/core.json`` and its per-writer
       ``events/*.jsonl`` log, plus the legacy ``coordination/archive`` and
       ``coordination/card_events`` append-only indexes.
    2. ``store:gtd``: the GTD list files under ``coordination/gtd`` (JSON
       arrays).
    3. ``store:itil``: every ITIL ``core.json`` and event log under
       ``coordination/itil/{incidents,problems,changes}``.

    An absent store is a pass (nothing to corrupt). The checks never write, so
    they are safe to run anywhere.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        Three Check results in the ``store`` category.
    """
    checks: list[Check] = []

    # 1. Unified card store (core.json write-once + append-only event logs) and
    #    the sanctioned legacy overlay/archive indexes.
    cards_dir = home / "cards"
    coord_dir = home / "coordination"
    card_cores = sorted(cards_dir.glob("*/core.json"))
    card_events = sorted(cards_dir.glob("*/events/*.jsonl"))
    archive_jsonl = sorted((coord_dir / "archive").glob("*.jsonl"))
    overlay_jsonl = sorted((coord_dir / "card_events").glob("*.jsonl"))
    scanned_j, problems_j = _scan_json_store(card_cores, jsonl=False)
    scanned_l, problems_l = _scan_json_store(card_events + archive_jsonl, jsonl=True)
    from skcoord.card_event_recovery import scan_overlay_records

    overlay_problems = scan_overlay_records(home)
    card_scanned = scanned_j + scanned_l + len(overlay_jsonl)
    card_problems = (
        problems_j
        + problems_l
        + [
            (
                f"{item['file']} line {item['line']}: {item['error_type']}"
                + (f" card_hint={item['card_hint']}" if item.get("card_hint") else "")
            )
            for item in overlay_problems
        ]
    )
    checks.append(
        Check(
            name="store:cards",
            description="Coordination card store parses",
            passed=not card_problems,
            detail=(
                f"{card_scanned} file(s) OK"
                if not card_problems
                else f"{len(card_problems)} rejected: {'; '.join(card_problems[:3])}"
            ),
            fix=(
                ""
                if not card_problems
                else "Use the supported hash-pinned recovery command for rejected overlay "
                "records; append-only logs must be schema-valid JSON per line"
            ),
            category="store",
        )
    )

    # 2. GTD list files (JSON arrays).
    gtd_dir = coord_dir / "gtd"
    gtd_files = sorted(gtd_dir.glob("*.json")) if gtd_dir.is_dir() else []
    gtd_scanned, gtd_problems = _scan_json_store(gtd_files, jsonl=False)
    checks.append(
        Check(
            name="store:gtd",
            description="GTD store parses",
            passed=not gtd_problems,
            detail=(
                (f"{gtd_scanned} list file(s) OK" if gtd_scanned else "no GTD store (optional)")
                if not gtd_problems
                else f"{len(gtd_problems)} corrupt: {'; '.join(gtd_problems[:3])}"
            ),
            fix=(
                ""
                if not gtd_problems
                else "Fix the corrupt JSON in ~/.skcapstone/coordination/gtd/"
            ),
            category="store",
        )
    )

    # 3. ITIL records (core.json + append-only event logs).
    itil_dir = coord_dir / "itil"
    itil_cores: list[Path] = []
    itil_events: list[Path] = []
    for kind in ("incidents", "problems", "changes"):
        base = itil_dir / kind
        if base.is_dir():
            itil_cores += sorted(base.glob("*/core.json"))
            itil_events += sorted(base.glob("*/events/*.jsonl"))
    itil_sc, itil_pc = _scan_json_store(itil_cores, jsonl=False)
    itil_se, itil_pe = _scan_json_store(itil_events, jsonl=True)
    itil_scanned = itil_sc + itil_se
    itil_problems = itil_pc + itil_pe
    checks.append(
        Check(
            name="store:itil",
            description="ITIL store parses",
            passed=not itil_problems,
            detail=(
                (f"{itil_scanned} file(s) OK" if itil_scanned else "no ITIL store (optional)")
                if not itil_problems
                else f"{len(itil_problems)} corrupt: {'; '.join(itil_problems[:3])}"
            ),
            fix="" if not itil_problems else "Repair the corrupt ITIL store file(s)",
            category="store",
        )
    )

    return checks


def _check_packages() -> list[Check]:
    """Check that all ecosystem Python packages are installed."""
    checks = []
    packages = [
        ("skcapstone", "Sovereign agent framework", "pip install skcapstone"),
        ("capauth", "PGP-based sovereign identity", "pip install capauth"),
        ("skmemory", "Universal AI memory system", "pip install skmemory"),
        ("skcomms", "Redundant agent communication", "pip install skcomms"),
        ("skchat", "Encrypted P2P chat", "pip install skchat"),
        ("cloud9", "Emotional continuity protocol", "pip install cloud9"),
        ("pgpy", "PGP cryptography (PGPy backend)", "pip install pgpy"),
    ]

    for pkg_name, desc, fix_cmd in packages:
        try:
            mod = importlib.import_module(pkg_name)
            version = getattr(mod, "__version__", "installed")
            checks.append(
                Check(
                    name=f"pkg:{pkg_name}",
                    description=desc,
                    passed=True,
                    detail=f"v{version}",
                    category="packages",
                )
            )
        except ImportError:
            checks.append(
                Check(
                    name=f"pkg:{pkg_name}",
                    description=desc,
                    passed=False,
                    fix=fix_cmd,
                    category="packages",
                )
            )
        except (ValueError, RuntimeError, OSError) as exc:
            # Package installed but failed to initialize (e.g. no agent configured)
            checks.append(
                Check(
                    name=f"pkg:{pkg_name}",
                    description=desc,
                    passed=True,
                    detail=f"installed (init pending: {exc})",
                    category="packages",
                )
            )

    return checks


def _check_system_tools() -> list[Check]:
    """Check for required system tools on PATH."""
    from .preflight import check_git, git_install_hint_for_doctor

    checks = []

    # Git (required for clone/setup) - platform-aware download link
    git_check = check_git()
    git_installed = git_check.installed
    git_detail = git_check.version or "not found"
    git_fix = git_install_hint_for_doctor() if not git_installed else ""
    checks.append(
        Check(
            name="tool:git",
            description="Git (clone repo, dev workflow)",
            passed=git_installed,
            detail=git_detail if git_installed else "not found",
            fix=git_fix,
            category="system",
        )
    )

    tools = [
        ("gpg", "GnuPG for PGP operations", "sudo apt install gnupg2  # or: brew install gnupg"),
        (
            "syncthing",
            "P2P file sync (optional)",
            "sudo apt install syncthing  # optional for sync",
        ),
    ]

    for tool_name, desc, fix_cmd in tools:
        path = shutil.which(tool_name)
        if path:
            version = _get_tool_version(tool_name)
            checks.append(
                Check(
                    name=f"tool:{tool_name}",
                    description=desc,
                    passed=True,
                    detail=version or path,
                    category="system",
                )
            )
        else:
            is_optional = "optional" in desc.lower()
            checks.append(
                Check(
                    name=f"tool:{tool_name}",
                    description=desc,
                    passed=is_optional,
                    detail="not found" + (" (optional)" if is_optional else ""),
                    fix=fix_cmd,
                    category="system",
                )
            )

    return checks


def _check_agent_home(home: Path) -> list[Check]:
    """Check agent home directory structure."""
    checks = []

    if home.exists():
        checks.append(
            Check(
                name="home:exists",
                description="Agent home directory",
                passed=True,
                detail=str(home),
                category="agent",
            )
        )
    else:
        checks.append(
            Check(
                name="home:exists",
                description="Agent home directory",
                passed=False,
                fix="skcapstone init --name YourAgent",
                category="agent",
            )
        )
        return checks

    expected_dirs = ["identity", "memory", "trust", "security", "sync", "config"]
    for dirname in expected_dirs:
        dirpath = home / dirname
        checks.append(
            Check(
                name=f"home:{dirname}",
                description=f"{dirname}/ directory",
                passed=dirpath.exists(),
                detail=str(dirpath) if dirpath.exists() else "missing",
                fix="skcapstone init --name YourAgent" if not dirpath.exists() else "",
                category="agent",
            )
        )

    manifest = home / "manifest.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            name = data.get("name", "unknown")
            checks.append(
                Check(
                    name="home:manifest",
                    description="Agent manifest",
                    passed=True,
                    detail=f"Agent: {name}",
                    category="agent",
                )
            )
        except (json.JSONDecodeError, OSError):
            checks.append(
                Check(
                    name="home:manifest",
                    description="Agent manifest",
                    passed=False,
                    detail="corrupt",
                    fix="Delete ~/.skcapstone/manifest.json and run skcapstone init",
                    category="agent",
                )
            )
    else:
        checks.append(
            Check(
                name="home:manifest",
                description="Agent manifest",
                passed=False,
                fix="skcapstone init --name YourAgent",
                category="agent",
            )
        )

    return checks


def _check_identity(home: Path) -> list[Check]:
    """Check CapAuth identity and PGP keys."""
    checks = []
    identity_dir = home / "identity"

    identity_file = identity_dir / "identity.json"
    if identity_file.exists():
        try:
            data = json.loads(identity_file.read_text(encoding="utf-8"))
            fp = data.get("fingerprint", "")
            managed = data.get("capauth_managed", False)
            checks.append(
                Check(
                    name="identity:profile",
                    description="Agent identity",
                    passed=True,
                    detail=f"Fingerprint: {fp[:16]}... ({'CapAuth' if managed else 'placeholder'})",  # noqa: E501
                    category="identity",
                )
            )
            if not managed:
                checks.append(
                    Check(
                        name="identity:capauth",
                        description="CapAuth-managed keys",
                        passed=False,
                        detail="Using placeholder fingerprint",
                        fix="capauth init --name YourName --email you@example.com",
                        category="identity",
                    )
                )
        except (json.JSONDecodeError, OSError):
            checks.append(
                Check(
                    name="identity:profile",
                    description="Agent identity",
                    passed=False,
                    fix="skcapstone init --name YourAgent",
                    category="identity",
                )
            )
    else:
        checks.append(
            Check(
                name="identity:profile",
                description="Agent identity",
                passed=False,
                fix="skcapstone init --name YourAgent",
                category="identity",
            )
        )
        return checks

    capauth_dir = Path.home() / ".capauth" / "identity"
    pub_key = capauth_dir / "public.asc"
    if pub_key.exists():
        checks.append(
            Check(
                name="identity:pgp_key",
                description="PGP public key",
                passed=True,
                detail=str(pub_key),
                category="identity",
            )
        )
    else:
        checks.append(
            Check(
                name="identity:pgp_key",
                description="PGP public key",
                passed=False,
                fix="capauth init --name YourName --email you@example.com",
                category="identity",
            )
        )

    return checks


# Agents are considered "provisioned" - and therefore expected to carry a
# per-agent identity.json - when they have a CapAuth home on disk. Empty
# scaffolds and ``*-template`` directories are intentionally excluded so the
# check does not red-flag dirs that were never meant to hold a real identity.
def _provisioned_agents(home: Path) -> list[str]:
    """List agents that have a CapAuth home (and thus a real identity).

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        Sorted agent names whose ``agents/<name>/capauth/`` dir exists,
        excluding ``*-template`` scaffolds.
    """
    agents_root = home / "agents"
    if not agents_root.is_dir():
        return []
    names = []
    for d in agents_root.iterdir():
        if not d.is_dir() or d.name.endswith("-template"):
            continue
        if (d / "capauth").is_dir():
            names.append(d.name)
    return sorted(names)


def _scan_capauth_local(home: Path) -> list[str]:
    """Find identity.json files still carrying an ``@capauth.local`` placeholder.

    The ``@capauth.local`` suffix was the old placeholder email minted before a
    real CapAuth profile existed. The unified identity layer (epic 2b264064)
    eliminated it; any lingering occurrence means a stale/placeholder identity
    that should be re-minted from the real profile.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        Relative paths (to *home*) of identity.json files containing the
        placeholder, sorted for stable output.
    """
    candidates = [home / "identity" / "identity.json"]
    agents_root = home / "agents"
    if agents_root.is_dir():
        candidates += sorted(agents_root.glob("*/identity/identity.json"))
    hits: list[str] = []
    for path in candidates:
        if not path.exists():
            continue
        try:
            if "@capauth.local" in path.read_text(encoding="utf-8"):
                hits.append(str(path.relative_to(home)))
        except OSError:
            continue
    return hits


def _scan_pairing_subjects(home: Path) -> tuple[Optional[list[str]], Optional[str]]:
    """Scan the capauth pairing store for subjects that are not canonical.

    Judges canonicality by calling ``capauth.canonical_subject`` (the ONE
    normalizer for the Identity Naming Standard's fqid grammar,
    ``sk-standards/standards/IDENTITY_NAMING_STANDARD.md``) rather than
    reimplementing the grammar here, so this check and the deployment's one
    normalizer can never quietly disagree about what "canonical" means.

    Deliberately separate in kind from ``_scan_capauth_local`` above. That
    check bans the ``@capauth.local`` PLACEHOLDER marker outright: a fake
    identity minted before a real profile existed, that should never be
    present at all. This scan is broader: it reports every subject not yet
    spelled in its one canonical form, which also includes real,
    legitimately-enrolled identities mid-migration, such as the
    ``@skcapstone.local`` retired sovereign tier (real swarm agent keys
    currently carry it; ``canonical_subject()`` collapses it to the operator
    domain, it does not reject it like a placeholder) and the
    ``operator:<fingerprint>`` device-seat prefix (the store's dominant
    shape, being renamed to ``device:<fingerprint>`` by a separate card).
    Neither check subsumes the other in general, but every ``@capauth.local``
    hit is also a hit here, because that suffix is not in
    ``canonical_subject()``'s alias table and so is never collapsed to
    something canonical.

    Args:
        home: Shared root directory (~/.skcapstone), used as the pairing
            store's ``base_dir``.

    Returns:
        A ``(findings, import_error)`` pair. On success, ``findings`` is a
        sorted list of ``"<subject> (<reason>)"`` strings, one per distinct
        non-canonical subject found in the store (empty when every enrolled
        subject is already canonical), and ``import_error`` is None. If
        capauth or its pairing store cannot be imported, ``findings`` is
        None and ``import_error`` carries the exception text so the caller
        can report an ``unknown`` check instead of crashing the doctor run.
    """
    try:
        from capauth import SubjectNamingError, canonical_subject
        from capauth.pairing import PairingStore
    except ImportError as exc:
        return None, str(exc)

    store = PairingStore(base_dir=home)
    findings: dict[str, str] = {}
    try:
        devices = store.iter_devices()
    except OSError as exc:
        return None, str(exc)

    for _path, device in devices:
        subject = device.subject
        if not subject or subject in findings:
            continue
        try:
            canonical = canonical_subject(subject)
        except SubjectNamingError as exc:
            findings[subject] = f"rejected: {exc}"
            continue
        if canonical != subject:
            findings[subject] = f"-> {canonical}"

    return [f"{subj} ({reason})" for subj, reason in sorted(findings.items())], None


def _check_identity_consistency(home: Path) -> list[Check]:
    """Validate the unified identity layer (epic 2b264064 / skos T6).

    Locks in the single agent-aware resolver and the shared-operator /
    per-agent-wire split. Six checks in the ``identity`` category:

    1. ``identity:resolver`` - ``capauth.resolve_agent_identity`` is importable
       (the single canonical resolver every SK package delegates to).
    2. ``identity:self`` - that resolver returns an agent-aware identity for the
       active agent (not the ``"local"`` floor) with a populated ``capauth_uri``.
    3. ``identity:operator`` - the shared ``~/.skcapstone/identity/identity.json``
       describes the operator (``role == "operator"``), not a stale placeholder.
    4. ``identity:no-placeholder`` - no identity.json anywhere still carries an
       ``@capauth.local`` placeholder email.
    5. ``identity:per-agent`` - every provisioned agent (one with a CapAuth home)
       has its own per-agent ``identity/identity.json``.
    6. ``identity:subject-canonical`` - every subject enrolled in the capauth
       pairing store matches ``capauth.canonical_subject`` (Identity Naming
       Standard). Distinct from check 4: ``@capauth.local`` is a banned
       placeholder that should never exist, while a non-canonical pairing
       subject (e.g. ``operator:<fp>``, ``@skcapstone.local``) is a real,
       legitimately-enrolled identity mid-migration to its one canonical
       spelling.

    Args:
        home: Shared root directory (~/.skcapstone).

    Returns:
        Up to six Check results in the ``identity`` category.
    """
    checks: list[Check] = []

    # 1. The canonical resolver must be importable.
    resolver = None
    try:
        from capauth import resolve_agent_identity as resolver  # type: ignore

        checks.append(
            Check(
                name="identity:resolver",
                description="Unified identity resolver (capauth.resolve_agent_identity)",
                passed=True,
                detail="importable - the single canonical resolver",
                category="identity",
            )
        )
    except ImportError as exc:
        checks.append(
            Check(
                name="identity:resolver",
                description="Unified identity resolver (capauth.resolve_agent_identity)",
                passed=False,
                detail=str(exc),
                fix="pip install -e capauth  (epic 2b264064 - capauth is the source of truth)",
                category="identity",
            )
        )

    # 2. Self-identity resolves agent-aware (not the "local" floor).
    if resolver is not None:
        try:
            ident = resolver()
            aware = bool(ident.agent) and ident.agent != "local" and bool(ident.capauth_uri)
            fqid = getattr(ident, "fqid", None)
            detail = f"{ident.agent} → {ident.capauth_uri}" + (f" / {fqid}" if fqid else "")
            checks.append(
                Check(
                    name="identity:self",
                    description="Self-identity resolves agent-aware",
                    passed=aware,
                    detail=detail if aware else f"resolved to floor: {ident.agent!r}",
                    fix=(
                        ""
                        if aware
                        else "Set SKAGENT (or run `skswitch <agent>`) so the resolver "
                        "binds a real agent instead of the 'local' floor"
                    ),
                    category="identity",
                )
            )
        except Exception as exc:  # noqa: BLE001 - any resolver failure is a finding
            checks.append(
                Check(
                    name="identity:self",
                    description="Self-identity resolves agent-aware",
                    passed=False,
                    detail=str(exc)[:120],
                    fix="Investigate capauth.resolve_agent_identity() failure",
                    category="identity",
                )
            )

    # 3. Shared identity.json describes the operator.
    shared = home / "identity" / "identity.json"
    operator_ok = False
    detail = "missing"
    if shared.exists():
        try:
            data = json.loads(shared.read_text(encoding="utf-8"))
            role = (data.get("role") or "").lower()
            operator_ok = role == "operator"
            detail = (
                f"{data.get('name', '?')} (role={role or 'unset'})"
                if operator_ok
                else f"role={role or 'unset'} (expected 'operator')"
            )
        except (json.JSONDecodeError, OSError) as exc:
            detail = f"unreadable: {exc}"
    checks.append(
        Check(
            name="identity:operator",
            description="Shared identity.json = operator",
            passed=operator_ok,
            detail=detail,
            fix=(
                ""
                if operator_ok
                else 'Set "role": "operator" on ~/.skcapstone/identity/identity.json '
                "(shared file is the operator; agents resolve per-agent)"
            ),
            category="identity",
        )
    )

    # 4. No @capauth.local placeholder lingers anywhere.
    placeholders = _scan_capauth_local(home)
    checks.append(
        Check(
            name="identity:no-placeholder",
            description="No @capauth.local placeholder identities",
            passed=not placeholders,
            detail=(
                "clean"
                if not placeholders
                else f"{len(placeholders)} file(s): {', '.join(placeholders)}"
            ),
            fix=(
                ""
                if not placeholders
                else "Re-mint the listed identity.json from the real CapAuth profile "
                "(remove the @capauth.local placeholder email)"
            ),
            category="identity",
        )
    )

    # 5. Every provisioned agent carries a per-agent identity.json.
    provisioned = _provisioned_agents(home)
    missing = [
        a for a in provisioned if not (home / "agents" / a / "identity" / "identity.json").exists()
    ]
    if not provisioned:
        checks.append(
            Check(
                name="identity:per-agent",
                description="Per-agent identity.json for provisioned agents",
                passed=True,
                detail="no provisioned agents (none with a CapAuth home)",
                category="identity",
            )
        )
    else:
        checks.append(
            Check(
                name="identity:per-agent",
                description="Per-agent identity.json for provisioned agents",
                passed=not missing,
                detail=(
                    f"{len(provisioned)} agent(s), all present"
                    if not missing
                    else f"missing for: {', '.join(missing)}"
                ),
                fix=(
                    ""
                    if not missing
                    else "Run `capauth init` for the listed agents so each has a "
                    "per-agent identity/identity.json"
                ),
                category="identity",
            )
        )

    # 6. Every subject enrolled in the capauth pairing store is canonical.
    subject_findings, subject_import_error = _scan_pairing_subjects(home)
    if subject_import_error is not None:
        checks.append(
            Check(
                name="identity:subject-canonical",
                description="Pairing store subjects match the canonical fqid grammar",
                passed=False,
                unknown=True,
                detail=(
                    f"UNKNOWN: capauth.canonical_subject not importable: {subject_import_error}"
                ),
                category="identity",
            )
        )
    else:
        checks.append(
            Check(
                name="identity:subject-canonical",
                description="Pairing store subjects match the canonical fqid grammar",
                passed=not subject_findings,
                detail=(
                    "clean - every enrolled subject is canonical"
                    if not subject_findings
                    else f"{len(subject_findings)} non-canonical subject(s): "
                    + "; ".join(subject_findings[:3])
                    + (" ..." if len(subject_findings) > 3 else "")
                ),
                fix=(
                    ""
                    if not subject_findings
                    else "Re-enroll the listed device(s) (capauth.pairing.enroll_device "
                    "canonicalizes at write time) or wait for the pairing-store "
                    "canonical-subject migration to backfill them "
                    "(IDENTITY_NAMING_STANDARD.md; capauth.canonical_subject)"
                ),
                category="identity",
            )
        )

    return checks


def _resolve_memory_dir(home: Path) -> Path:
    """Resolve the memory directory for either shared-root or agent-home inputs."""
    from . import active_agent_name

    agent_name = os.environ.get("SKCAPSTONE_AGENT") or active_agent_name() or ""
    if home.parent.name == "agents":
        return home / "memory"
    if agent_name:
        return home / "agents" / agent_name / "memory"
    return home / "memory"


def _check_memory(home: Path) -> list[Check]:
    """Check memory store health."""
    checks = []
    memory_dir = _resolve_memory_dir(home)

    if not memory_dir.exists():
        checks.append(
            Check(
                name="memory:store",
                description="Memory store",
                passed=False,
                fix="skcapstone init --name YourAgent",
                category="memory",
            )
        )
        return checks

    total = 0
    for layer in ["short-term", "mid-term", "long-term"]:
        layer_dir = memory_dir / layer
        if layer_dir.exists():
            count = sum(1 for f in layer_dir.glob("*.json"))
            total += count

    checks.append(
        Check(
            name="memory:store",
            description="Memory store",
            passed=True,
            detail=f"{total} memories across all layers",
            category="memory",
        )
    )

    index_file = memory_dir / "index.json"
    checks.append(
        Check(
            name="memory:index",
            description="Memory search index",
            passed=index_file.exists(),
            detail="present" if index_file.exists() else "missing",
            fix=(
                "skcapstone memory store 'test' to create index" if not index_file.exists() else ""
            ),
            category="memory",
        )
    )

    return checks


def _resolve_agents_dir(home: Path) -> Path:
    """Resolve the ``~/.skcapstone/agents/`` directory for either a
    shared-root or a single agent-home ``home`` input (mirrors
    :func:`_resolve_memory_dir`).

    Args:
        home: Either the shared ``~/.skcapstone`` root, or a single
            agent's home directory (``~/.skcapstone/agents/<agent>``).

    Returns:
        Path: The ``agents`` directory containing every agent home on
        this node.
    """
    if home.parent.name == "agents":
        return home.parent
    return home / "agents"


def _every_agent_with_memory_home(home: Path) -> list[str]:
    """Every agent name with a ``memory/`` directory on this node.

    Card: skmemory sqlite-only-orphans, 2026-10-16. A drift/timer check
    scoped to only the currently-active agent would have missed the exact
    gap that went undetected for six months: the laptop's lumina home had
    a memory dir and 23,525 drifted rows, but nobody ever ran a check
    against it specifically. These checks are fleet-wide per node instead.

    Args:
        home: Either the shared ``~/.skcapstone`` root or a single
            agent's home directory.

    Returns:
        list[str]: Agent names, sorted, excluding any without a
        ``memory/`` subdirectory.
    """
    agents_dir = _resolve_agents_dir(home)
    if not agents_dir.exists():
        return []
    names = []
    for entry in sorted(agents_dir.iterdir()):
        if entry.is_dir() and (entry / "memory").is_dir():
            names.append(entry.name)
    return names


#: Where the skmemory services get their stack settings. systemd --user
#: imports ``environment.d`` into every unit, and the skmemory/skwhisper units
#: add ``pg.env`` as an ``EnvironmentFile``. An interactive shell sees neither
#: unless something exports them, and a stale export in a dotfile (nor,
#: 2026-10-27: ``~/.bashrc`` still carried the pre-rotation pg password) makes
#: every agent read as ``degraded`` while the services are healthy.
SKMEMORY_ENV_FILES = (
    "~/.config/environment.d/*.conf",
    "~/.config/skmemory/pg.env",
)


def _parse_env_file(path: Path) -> dict[str, str]:
    """Parse a systemd ``KEY=VALUE`` env file. Comments and blanks are skipped."""
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")) or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            out[key] = value
    return out


def _skmemory_service_env() -> dict[str, str]:
    """The ``SKMEMORY_*`` settings the skmemory services actually run with.

    Layered like systemd does it: ``environment.d`` files in lexical order,
    then ``pg.env`` on top. Only ``SKMEMORY_*`` keys are taken and empty
    values are ignored (``pg.env`` deliberately leaves the DSN to
    ``environment.d``). These OVERRIDE the inherited shell values, so doctor
    measures memory health with the same credentials the services use, not
    whatever an old dotfile exported. A host with none of these files gets
    an empty dict and the inherited environment is used unchanged.
    """
    env: dict[str, str] = {}
    for pattern in SKMEMORY_ENV_FILES:
        expanded = Path(pattern).expanduser()
        paths = sorted(expanded.parent.glob(expanded.name)) if "*" in pattern else [expanded]
        for path in paths:
            if not path.is_file():
                continue
            for key, value in _parse_env_file(path).items():
                if key.startswith("SKMEMORY_") and value:
                    env[key] = value
    return env


def _skmemory_health_json(
    agent: str, timeout: float = DRIFT_AGENT_TIMEOUT_SECONDS
) -> Optional[dict]:
    """Run ``skmemory health`` for ``agent`` as a subprocess.

    skmemory resolves its active agent's paths from environment variables
    at MODULE IMPORT time (cached for the life of the process), so an
    in-process loop over multiple agents cannot work here -- the same
    reasoning ``scripts/skmemory-sync-audit.sh`` already applies. Each
    agent gets its own subprocess with all three selectors set (the
    fail-closed resolver refuses when they disagree).

    Args:
        agent: The agent name to check (``SKAGENT`` value).
        timeout: Seconds before the call is abandoned.

    Returns:
        Optional[dict]: The parsed JSON health payload, or ``None`` if the
        ``skmemory`` CLI is missing, the call failed, or its output could
        not be parsed as JSON.
    """
    skmemory_bin = shutil.which("skmemory")
    if not skmemory_bin or timeout <= 0:
        return None
    try:
        env = dict(os.environ)
        env.update(_skmemory_service_env())
        env.update(SKAGENT=agent, SKCAPSTONE_AGENT=agent, SKMEMORY_AGENT=agent)
        result = subprocess.run(
            [skmemory_bin, "health"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None


@dataclass
class _DriftScope:
    """Which agent folders the memory checks cover on this run."""

    #: Agents measured with ``skmemory health`` (active + registered).
    measured: list[str]
    #: Unregistered memory folders swept read-only (``--all-agents`` only).
    swept: list[str]
    #: Unregistered memory folders left out (default mode only).
    skipped: list[str]
    #: How many of the unregistered folders are ephemeral worker seats.
    seats: int
    #: Registered memory profiles, or ``None`` when the registry is unreadable.
    registered: Optional[set]
    active: str
    #: Registered profiles the strict resolver rejects, with the reason.
    broken: dict = field(default_factory=dict)


def _drift_scope(home: Path, all_agents: bool = False) -> _DriftScope:
    """Decide which agents the memory drift and sync-timer checks look at.

    Default: the active agent (``--agent`` / SKAGENT / SKCAPSTONE_AGENT /
    SKMEMORY_AGENT) plus every registered memory profile, intersected with
    the folders that actually have a ``memory/`` dir. That still covers the
    2026-10-16 case this check was written for (a REGISTERED agent nobody
    happened to be running as) without walking thousands of fleet seats.

    Only active and registered agents are measured with ``skmemory health``:
    for anything else skmemory's fail-closed resolver refuses the profile and
    reports on the ``template`` agent instead, so the number would describe
    the wrong corpus (measured on chiap04, 2026-10-27).
    """
    from .agent_scope import (
        active_agent_from_env,
        is_ephemeral_seat,
        registered_memory_profiles,
        resolvable_memory_profiles,
    )

    agents_dir = _resolve_agents_dir(home)
    with_memory = _every_agent_with_memory_home(home)
    registered = registered_memory_profiles(agents_dir.parent)
    healthy, broken = resolvable_memory_profiles(agents_dir.parent)
    active = active_agent_from_env()
    # Registered entries that do not resolve are NOT measured: skmemory would
    # answer for `template` instead. They are named in the scope summary. The
    # active agent is always measured, so asking for a broken one fails loudly.
    wanted = healthy | ({active} if active else set())
    measured = [a for a in with_memory if a in wanted]
    rest = [a for a in with_memory if a not in wanted]
    seats = sum(1 for a in rest if is_ephemeral_seat(agents_dir / a, registered, active))
    return _DriftScope(
        measured=measured,
        swept=rest if all_agents else [],
        skipped=[] if all_agents else rest,
        seats=seats,
        registered=registered,
        active=active,
        broken={k: v for k, v in broken.items() if k != active},
    )


def _readonly_flat_drift(memory_dir: Path) -> dict:
    """Flat-file vs SQLite-index drift for one memory dir, without skmemory.

    Used by ``--all-agents`` for folders skmemory cannot be pointed at (see
    :func:`_drift_scope`). Opens ``index.db`` read-only and never creates
    anything, unlike constructing a ``SQLiteBackend``, which makes the tier
    dirs and an empty index as a side effect. Mirrors
    ``SQLiteBackend.drift_check``: a row whose file moved to ``archive/`` is
    cold storage, not drift, and 12-char shortform file names count.
    """
    import sqlite3

    tiers = ("short-term", "mid-term", "long-term")
    flat: set[str] = set()
    for tier in tiers:
        tier_dir = memory_dir / tier
        if tier_dir.is_dir():
            flat.update(f.stem for f in tier_dir.glob("*.json"))
    archive_dir = memory_dir / "archive"
    archived = {f.stem for f in archive_dir.rglob("*.json")} if archive_dir.is_dir() else set()

    index = memory_dir / "index.db"
    rows: list[tuple] = []
    if index.is_file():
        conn = sqlite3.connect(f"file:{index}?mode=ro", uri=True, timeout=2)
        try:
            rows = conn.execute("SELECT id, layer, file_path FROM memories").fetchall()
        finally:
            conn.close()

    ids: set[str] = set()
    sqlite_only = 0
    for memory_id, layer, file_path in rows:
        ids.add(memory_id)
        short = str(memory_id)[:12].replace("-", "")
        if file_path and Path(file_path).exists():
            continue
        if short in flat and (memory_dir / str(layer) / f"{short}.json").exists():
            continue
        if memory_id in archived or short in archived:
            continue
        sqlite_only += 1
    shorts = {str(i)[:12].replace("-", "") for i in ids}
    flat_only = sum(1 for stem in flat if stem not in ids and stem not in shorts)
    return {
        "flat_total": len(flat),
        "sqlite_total": len(ids),
        "sqlite_only": sqlite_only,
        "flat_only": flat_only,
        "has_index": index.is_file(),
    }


def _drift_check_from_health(agent: str, health: Optional[dict]) -> Check:
    """Turn one ``skmemory health`` payload into a ``memory:drift`` check."""
    name = f"memory:drift:{agent}"
    description = f"Memory drift ({agent})"
    if health is None:
        return Check(
            name=name,
            description=description,
            passed=True,
            unknown=True,
            detail="could not run `skmemory health` for this agent (missing, failed or timed out)",
            category="memory",
        )

    primary = health.get("primary", {}) if isinstance(health, dict) else {}
    primary = primary if isinstance(primary, dict) else {}

    # skmemory answers for whichever agent its resolver lands on. When the
    # profile is stale or unregistered it lands on `template`, and that
    # corpus's numbers look like catastrophic drift for the agent we asked
    # about. Refuse to report someone else's memory as this agent's.
    base_path = primary.get("base_path")
    if base_path:
        resolved = Path(base_path).parent.name
        if resolved and resolved != agent:
            return Check(
                name=name,
                description=description,
                passed=False,
                detail=(
                    f"skmemory resolved {agent!r} to {resolved!r} ({base_path}); "
                    "this agent's memory was NOT measured"
                ),
                fix=(
                    f"SKAGENT={agent} skmemory profile status  "
                    "(profile unregistered or stale on this host)"
                ),
                category="memory",
            )

    sync = primary.get("sync", {}) if isinstance(primary.get("sync"), dict) else {}
    status = health.get("status") or ("ok" if primary.get("ok") else "degraded")
    sqlite_only = sync.get("sqlite_only", 0) or 0
    flat_only = sync.get("flat_only", 0) or 0
    vector = health.get("vector", {}) if isinstance(health, dict) else {}
    pg_only = vector.get("pg_only", 0) if isinstance(vector, dict) else 0
    pg_only = pg_only or 0

    clean = (
        status not in ("degraded", "red") and sqlite_only == 0 and flat_only == 0 and pg_only == 0
    )
    return Check(
        name=name,
        description=description,
        passed=clean,
        detail=(
            f"status={status} sqlite_only={sqlite_only} "
            f"flat_only={flat_only} pg_only={pg_only}"
            + (" pg=unreachable" if isinstance(vector, dict) and vector.get("ok") is False else "")
        ),
        fix=("" if clean else _drift_fix(agent, sqlite_only, flat_only, pg_only, vector)),
        category="memory",
    )


def _drift_fix(agent: str, sqlite_only: int, flat_only: int, pg_only: int, vector) -> str:
    """The remediation for one agent's drift, never one that writes flat files.

    Flat JSON is the source of truth. ``skmemory sync`` (and ``export-flat``,
    and a plain ``reindex``, which runs export-flat first) materialise every
    SQLite-only row into the flat tiers, and SQLite only holds a ~150-char
    preview, so wherever skmem-pg lacks the full text they write truncated
    stubs INTO the source of truth (skmemory postmortem 2026-10-16). So:

    - pg unreachable: fix the credentials first, the counts are not real.
    - SQLite-only rows: recover, do not rebuild. Nothing is suggested to run.
    - flat-only files: ``reindex --force`` rebuilds the index purely from the
      flat files and writes nothing to them; safe because no SQLite-only
      row exists to drop.
    - pg-only rows: report only; pruning is the reconcile timer's job, under
      its archive-aware guard.
    """
    vector = vector if isinstance(vector, dict) else {}
    if vector and vector.get("ok") is False:
        return (
            "skmem-pg unreachable for this agent; check SKMEMORY_PG_DSN "
            "(~/.config/environment.d/skmemory.conf) and the skmem-pg container. "
            "Drift counts are not trustworthy until pg answers"
        )
    if sqlite_only:
        return (
            f"{sqlite_only} SQLite-only row(s) hold only a ~150-char preview. Do NOT run "
            "`skmemory sync`, `export-flat` or `reindex` (they write truncated stubs into "
            "the flat source of truth). Recover full content from skmem-pg first: see "
            "skmemory docs/postmortems/2026-10-16-sqlite-only-orphans.md"
        )
    if flat_only:
        return (
            f"SKAGENT={agent} skmemory reindex --force  "
            "(rebuilds index.db from the flat files only; never writes them)"
        )
    if pg_only:
        return (
            f"{pg_only} pg row(s) with no flat file: inspect before any prune "
            "(archived memories look like orphans to old reconcile code); never force-prune"
        )
    return f"SKAGENT={agent} skmemory health  (status degraded with zero drift: read its detail)"


def _progress(msg: str) -> None:
    """One progress line on stderr (stdout may be carrying --json-out)."""
    print(msg, file=sys.stderr, flush=True)


def _check_memory_drift(
    home: Path,
    all_agents: bool = False,
    budget: float = DRIFT_BUDGET_SECONDS,
    workers: int = DRIFT_WORKERS,
) -> list[Check]:
    """Per-agent, per-node memory drift: sqlite_only/flat_only/pg_only.

    Card: skmemory sqlite-only-orphans, 2026-10-16. The drift NUMBER
    already existed in skmemory's ``health()`` payload (and PR #32 even
    added an explicit top-level ``status`` computed from it), but nothing
    in the estate's own gating looked at it fleet-wide -- the only
    consumer was a weekly audit script that, for six months, found zero
    active timers to even run against (see the postmortem). This check
    closes that gap for ``skcapstone doctor``: it fails loudly, per agent,
    whenever drift or a rescued-preview stub marker is present.

    Scope and bounds (2026-10-27): on chiap04 this used to run one
    ``skmemory health`` per memory folder, 1,272 of them at 2 to 7 s each,
    and doctor never finished. Now the default covers the active agent and
    the registered memory profiles (see :func:`_drift_scope`), the calls run
    in a small pool, and the whole check stops at ``budget`` seconds,
    reporting what it did not reach as ``unknown``. ``all_agents`` adds a
    read-only, in-process sweep of every other memory folder; only folders
    with a problem get their own check, the rest are counted.

    Args:
        home: Either the shared ``~/.skcapstone`` root or a single
            agent's home directory.
        all_agents: Also sweep unregistered memory folders.
        budget: Total wall-clock seconds for this check.
        workers: Concurrent ``skmemory health`` subprocesses.

    Returns:
        list[Check]: One check per measured agent, one per swept folder with
        a problem, and a ``memory:drift:scope`` summary.
    """
    import concurrent.futures as cf
    import time

    scope = _drift_scope(home, all_agents=all_agents)
    if not scope.measured and not scope.swept and not scope.skipped:
        return []

    started = time.monotonic()
    deadline = started + max(0.0, budget)
    timings: dict[str, float] = {}

    def _measure(agent: str) -> Optional[dict]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        t0 = time.monotonic()
        try:
            return _skmemory_health_json(
                agent, timeout=min(DRIFT_AGENT_TIMEOUT_SECONDS, remaining)
            )
        finally:
            timings[agent] = time.monotonic() - t0

    checks: list[Check] = []
    results: dict[str, Check] = {}
    if scope.measured:
        pool = cf.ThreadPoolExecutor(max_workers=max(1, min(workers, len(scope.measured))))
        futures = {pool.submit(_measure, a): a for a in scope.measured}
        done, _pending = cf.wait(futures, timeout=max(0.0, deadline - time.monotonic()) + 1)
        for fut, agent in futures.items():
            if fut in done and not fut.cancelled() and fut.exception() is None:
                results[agent] = _drift_check_from_health(agent, fut.result())
            else:
                fut.cancel()
                results[agent] = Check(
                    name=f"memory:drift:{agent}",
                    description=f"Memory drift ({agent})",
                    passed=True,
                    unknown=True,
                    detail=f"not checked: drift budget of {budget:.0f}s exhausted",
                    category="memory",
                )
        # Running calls carry their own timeout, capped at the deadline.
        pool.shutdown(wait=True, cancel_futures=True)
        checks.extend(results[a] for a in scope.measured)

    swept_problems = 0
    swept_done = 0
    unreached = 0
    agents_dir = _resolve_agents_dir(home)
    last_note = time.monotonic()
    for i, agent in enumerate(scope.swept, 1):
        if time.monotonic() >= deadline:
            unreached = len(scope.swept) - i + 1
            break
        t0 = time.monotonic()
        try:
            drift = _readonly_flat_drift(agents_dir / agent / "memory")
        except Exception as exc:  # sqlite errors, permissions, races with sync
            drift = None
            err = str(exc)[:120]
        timings[agent] = time.monotonic() - t0
        swept_done += 1
        if drift is None:
            swept_problems += 1
            checks.append(
                Check(
                    name=f"memory:drift:{agent}",
                    description=f"Memory drift ({agent}, read-only sweep)",
                    passed=True,
                    unknown=True,
                    detail=f"could not read memory index: {err}",
                    category="memory",
                )
            )
        elif drift["sqlite_only"] or drift["flat_only"]:
            swept_problems += 1
            checks.append(
                Check(
                    name=f"memory:drift:{agent}",
                    description=f"Memory drift ({agent}, read-only sweep)",
                    passed=False,
                    detail=(
                        f"unregistered; sqlite_only={drift['sqlite_only']} "
                        f"flat_only={drift['flat_only']} flat={drift['flat_total']} "
                        f"indexed={drift['sqlite_total']}"
                    ),
                    # `skmemory profile sync` rebuilds the whole registry from
                    # the folders that carry config/skmemory.yaml, so a bare
                    # run unregisters every profile without one (7 of 13 on
                    # noroc2027, 2026-10-27). Always dry-run it first.
                    fix=(
                        "not a registered memory profile: run `skmemory profile sync "
                        "--dry-run` first (sync rebuilds the registry from folders with "
                        "config/skmemory.yaml and DROPS any registered profile without "
                        "one), then register it; a worker seat goes via "
                        "`skcapstone agents stale --archive`"
                    ),
                    category="memory",
                )
            )
        if time.monotonic() - last_note >= 5:
            _progress(f"  memory drift sweep: {i}/{len(scope.swept)} folders")
            last_note = time.monotonic()

    elapsed = time.monotonic() - started
    measured_bad = sum(
        1 for a in scope.measured if not results[a].passed and not results[a].unknown
    )
    measured_unknown = sum(1 for a in scope.measured if results[a].unknown)
    parts = [
        f"measured {len(scope.measured)} agent(s) with skmemory "
        f"({measured_bad} drifted, {measured_unknown} unknown)"
    ]
    if scope.registered is None:
        parts.append("profile registry unreadable, so only the active agent is in scope")
    if scope.broken:
        names = ", ".join(f"{k} ({v})" for k, v in sorted(scope.broken.items()))
        parts.append(
            f"{len(scope.broken)} registered profile(s) do not resolve and were not "
            f"measured (skmemory would report `template` for them): {names}"
        )
    if all_agents:
        parts.append(
            f"swept {swept_done}/{len(scope.swept)} other folder(s) read-only "
            f"({swept_problems} with problems, {scope.seats} worker seats)"
        )
        if unreached:
            parts.append(f"{unreached} not reached within the {budget:.0f}s budget")
        slowest = sorted(timings.items(), key=lambda kv: kv[1], reverse=True)[:5]
        if slowest:
            parts.append("slowest: " + ", ".join(f"{a} {t:.1f}s" for a, t in slowest))
    elif scope.skipped:
        parts.append(
            f"skipped {len(scope.skipped)} other memory folder(s) "
            f"({scope.seats} ephemeral worker seats); --all-agents sweeps them"
        )
    parts.append(f"{elapsed:.1f}s")
    checks.append(
        Check(
            name="memory:drift:scope",
            description="Memory drift scope",
            passed=not unreached,
            unknown=bool(unreached),
            detail="; ".join(parts),
            category="memory",
        )
    )
    return checks


def _check_memory_sync_timer(home: Path) -> list[Check]:
    """Every agent with a memory home on this node must have an ENABLED
    ``skmemory-sync@<agent>.timer``.

    Card: skmemory sqlite-only-orphans, 2026-10-16. skmemory has shipped
    this timer (and an installer for it) since v0.9.8 (2026-04-25); nothing
    in this repo's own ``scripts/install.sh`` ever called that installer,
    so an agent home could exist with zero sync coverage for six months
    with no check anywhere catching it. ``scripts/install.sh`` now installs
    and enables this timer for every agent home it provisions; this check
    is the gate that catches a skipped install or a timer that later got
    disabled.

    Args:
        home: Either the shared ``~/.skcapstone`` root or a single
            agent's home directory.

    Returns:
        list[Check]: One check per active or registered agent with a
        memory home on this node (see :func:`_drift_scope`), in the
        ``systemd`` category. Empty on non-Linux or when no
        ``systemctl --user`` session is available (same degrade-gracefully
        rule as :func:`_check_systemd_runtime`).
    """
    checks: list[Check] = []
    if platform.system() != "Linux":
        return checks
    from . import systemd as sysd

    if not sysd.systemd_available():
        return checks

    # Same scope as the drift check's measured set: worker seats never get a
    # sync timer by design, so walking all of them only manufactured
    # failures (and one systemctl call per folder).
    for agent in _drift_scope(home).measured:
        unit = f"skmemory-sync@{agent}.timer"
        try:
            result = subprocess.run(
                ["systemctl", "--user", "is-enabled", unit],
                capture_output=True,
                text=True,
                timeout=10,
            )
            state = (result.stdout or "").strip() or "disabled"
        except (OSError, subprocess.TimeoutExpired):
            state = "unknown"

        if state == "unknown":
            checks.append(
                Check(
                    name=f"memory:sync_timer:{agent}",
                    description=f"skmemory-sync timer ({agent})",
                    passed=True,
                    unknown=True,
                    detail="could not query systemctl --user is-enabled",
                    category="systemd",
                )
            )
            continue

        enabled = state == "enabled"
        checks.append(
            Check(
                name=f"memory:sync_timer:{agent}",
                description=f"skmemory-sync timer ({agent})",
                passed=enabled,
                detail=f"state={state}",
                fix=(
                    ""
                    if enabled
                    else f"systemctl --user enable --now {unit}  (or re-run scripts/install.sh)"
                ),
                category="systemd",
            )
        )
    return checks


_IDLE_CAPABLE_SCHEDULERS = ("bfq", "cfq")
_NON_DISK_PREFIXES = ("loop", "ram", "zram", "sr", "dm-", "md")


def _check_io_priority(
    sys_block: Path = Path("/sys/block"),
    unit_dir: Optional[Path] = None,
) -> list[Check]:
    """Background sync must actually run at idle IO priority.

    Syncthing (``syncthing.service.d/nice.conf``) and ``skmemory-sync@`` set
    ``IOSchedulingClass=idle``. The kernel ignores that unless the disk uses
    bfq, so on a spinning disk with ``none`` or ``mq-deadline`` both jobs
    compete at full priority. noroc2027 (QEMU HDD, scheduler ``none``, and no
    syncthing drop-in) sat at ~90% IO pressure and load 35 on 4 cores,
    2026-11-12. SSD/NVMe are not checked: idle priority matters far less there.

    Returns:
        One ``io:scheduler:<disk>`` check per spinning disk, plus
        ``io:syncthing_dropin`` when syncthing is installed. Empty off Linux.
    """
    checks: list[Check] = []
    if platform.system() != "Linux":
        return checks

    try:
        disks = sorted(p for p in sys_block.iterdir() if not p.name.startswith(_NON_DISK_PREFIXES))
    except OSError:
        disks = []
    for disk in disks:
        try:
            rotational = (disk / "queue" / "rotational").read_text().strip()
            sched_raw = (disk / "queue" / "scheduler").read_text().strip()
        except OSError:
            continue
        if rotational != "1":
            continue
        # USB sticks often report rotational=1; sync data does not live there.
        try:
            if "/usb" in str(disk.resolve()):
                continue
        except OSError:
            pass
        m = re.search(r"\[([^\]]+)\]", sched_raw)
        active = m.group(1) if m else sched_raw
        ok = active in _IDLE_CAPABLE_SCHEDULERS
        checks.append(
            Check(
                name=f"io:scheduler:{disk.name}",
                description=f"IO scheduler honours idle priority ({disk.name}, spinning)",
                passed=ok,
                detail=f"scheduler={active}",
                fix=(
                    ""
                    if ok
                    else "re-run scripts/install.sh "
                    "(installs systemd/udev/60-ioscheduler-bfq.rules), "
                    f"or now: echo bfq | sudo tee /sys/block/{disk.name}/queue/scheduler"
                ),
                category="systemd",
            )
        )

    if shutil.which("syncthing"):
        udir = unit_dir if unit_dir is not None else Path.home() / ".config" / "systemd" / "user"
        dropin = udir / "syncthing.service.d" / "nice.conf"
        present = dropin.is_file()
        checks.append(
            Check(
                name="io:syncthing_dropin",
                description="Syncthing runs at idle CPU/IO priority",
                passed=present,
                detail=str(dropin) if present else "missing",
                fix=(
                    ""
                    if present
                    else "re-run scripts/install.sh, or copy "
                    "systemd/syncthing.service.d/nice.conf to "
                    f"{dropin.parent}/ then: systemctl --user daemon-reload && "
                    "systemctl --user restart syncthing"
                ),
                category="systemd",
            )
        )
        retention = udir / "syncthing.service.d" / "db-retention.conf"
        have = retention.is_file() and "STDBDELETERETENTIONINTERVAL=" in retention.read_text(
            encoding="utf-8", errors="replace"
        )
        checks.append(
            Check(
                name="io:syncthing_db_retention",
                description="Syncthing keeps deleted-file records 30 days, not 15 months",
                passed=have,
                detail=str(retention) if have else "missing (v2 default 10920h)",
                fix=(
                    ""
                    if have
                    else "re-run scripts/install.sh, or copy "
                    "systemd/syncthing.service.d/db-retention.conf to "
                    f"{retention.parent}/ then: systemctl --user daemon-reload && "
                    "systemctl --user restart syncthing"
                ),
                category="systemd",
            )
        )
    return checks


def _check_transport() -> list[Check]:
    """Check SKComms transport availability."""
    checks = []

    try:
        from skcomms.core import SKComms

        comm = SKComms.from_config()
        # from_config() starts a background outbox retry worker thread; a
        # read-only health check must stop it or it leaks one daemon thread
        # per run. A polled dashboard once accumulated 400+ such threads,
        # saturating CPU and starving its event loop.
        try:
            transport_count = len(comm.router.transports)
            checks.append(
                Check(
                    name="transport:skcomms",
                    description="SKComms engine",
                    passed=True,
                    detail=f"{transport_count} transport(s) configured",
                    category="transport",
                )
            )

            if transport_count == 0:
                checks.append(
                    Check(
                        name="transport:active",
                        description="Active transports",
                        passed=False,
                        detail="No transports configured",
                        fix="Configure transports in ~/.skcomms/config.yml",
                        category="transport",
                    )
                )
            else:
                health = comm.router.health_report()
                for name, info in health.items():
                    status = info.get("status", "unknown")
                    ok = status in ("available", "healthy", "online")
                    checks.append(
                        Check(
                            name=f"transport:{name}",
                            description=f"Transport: {name}",
                            passed=ok,
                            detail=status,
                            category="transport",
                        )
                    )
        finally:
            comm.stop()

    except ImportError:
        checks.append(
            Check(
                name="transport:skcomms",
                description="SKComms engine",
                passed=False,
                fix="pip install skcomms",
                category="transport",
            )
        )
    except Exception as exc:
        checks.append(
            Check(
                name="transport:skcomms",
                description="SKComms engine",
                passed=False,
                detail=str(exc),
                fix="Check ~/.skcomms/config.yml",
                category="transport",
            )
        )

    return checks


def _check_sync(home: Path) -> list[Check]:
    """Check sync infrastructure."""
    checks = []
    sync_dir = home / "sync"

    if not sync_dir.exists():
        checks.append(
            Check(
                name="sync:dir",
                description="Sync directory",
                passed=False,
                fix="skcapstone init --name YourAgent",
                category="sync",
            )
        )
        return checks

    checks.append(
        Check(
            name="sync:dir",
            description="Sync directory",
            passed=True,
            detail=str(sync_dir),
            category="sync",
        )
    )

    outbox = sync_dir / "outbox"
    inbox = sync_dir / "inbox"
    outbox_count = sum(1 for _ in outbox.glob("*")) if outbox.exists() else 0
    inbox_count = sum(1 for _ in inbox.glob("*")) if inbox.exists() else 0

    checks.append(
        Check(
            name="sync:queues",
            description="Sync queues",
            passed=True,
            detail=f"outbox: {outbox_count}, inbox: {inbox_count}",
            category="sync",
        )
    )

    manifest = sync_dir / "sync-manifest.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            backends = data.get("backends", [])
            checks.append(
                Check(
                    name="sync:backends",
                    description="Sync backends",
                    passed=len(backends) > 0,
                    detail=(
                        f"{len(backends)} backend(s): {', '.join(b.get('type', '?') for b in backends)}"  # noqa: E501
                        if backends
                        else "none configured"
                    ),
                    fix="skcapstone sync setup" if not backends else "",
                    category="sync",
                )
            )
        except (json.JSONDecodeError, OSError):
            checks.append(
                Check(
                    name="sync:backends",
                    description="Sync backends",
                    passed=False,
                    detail="manifest corrupt",
                    fix="skcapstone sync setup",
                    category="sync",
                )
            )
    else:
        checks.append(
            Check(
                name="sync:backends",
                description="Sync backends",
                passed=False,
                detail="no manifest",
                fix="skcapstone sync setup",
                category="sync",
            )
        )

    return checks


def _check_codex() -> list[Check]:
    """Check Codex global SK agent prompt bootstrap."""
    codex_detected = bool(os.environ.get("CODEX_HOME")) or (Path.home() / ".codex").exists()
    codex_detected = codex_detected or shutil.which("codex") is not None

    if not codex_detected:
        return [
            Check(
                name="codex:agent_context",
                description="Codex SK agent context bootstrap",
                passed=True,
                detail="Codex not detected (optional)",
                category="codex",
            )
        ]

    try:
        from .codex_setup import check_codex_setup

        configured, detail = check_codex_setup()
        return [
            Check(
                name="codex:agent_context",
                description="Codex SK agent context bootstrap",
                passed=configured,
                detail=detail,
                fix="" if configured else "skcapstone doctor --fix",
                category="codex",
            )
        ]
    except OSError as exc:
        return [
            Check(
                name="codex:agent_context",
                description="Codex SK agent context bootstrap",
                passed=False,
                detail=str(exc),
                fix="skcapstone doctor --fix",
                category="codex",
            )
        ]


# ───────────────────────────────────────────────────────────────────────────
# Source drift: is the code we RUN the same as the code anyone else can get?
# ───────────────────────────────────────────────────────────────────────────

# Every SK* package that is normally installed editable into ~/.skenv from a
# checkout under ~/clawd/skcapstone-repos/. A package installed from a real
# wheel simply reports "not a checkout" and is not a finding.
_SOURCE_PACKAGES = (
    "skcapstone",
    "skcoord",
    "skdashboard",
    "capauth",
    "skmemory",
    "skcomms",
    "skchat",
    "cloud9",
)


def _git(repo: Path, *args: str, timeout: int = 15) -> Optional[str]:
    """Run a git command in *repo*, returning stripped stdout or None on any error.

    None means "could not answer", never "nothing found" - callers must treat
    it as unknown rather than as an empty result.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git %s in %s failed: %s", args, repo, exc)
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _repo_root_for(module_name: str) -> Optional[Path]:
    """Resolve the git checkout backing an importable package, if any.

    Walks up from the imported module's file looking for a ``.git`` entry,
    which works regardless of how the editable install was wired (``.pth``
    file, import finder, or a plain source tree on sys.path).
    """
    try:
        mod = importlib.import_module(module_name)
    except Exception:  # noqa: BLE001 - any import problem means "no checkout"
        return None
    file = getattr(mod, "__file__", None)
    if not file:
        return None
    for parent in Path(file).resolve().parents:
        if (parent / ".git").exists():
            return parent
    return None


def _check_source_drift(deep: bool = False) -> list[Check]:
    """Report, per editable checkout, how far the running code is from the world.

    Services here import straight from working trees, so production IS the
    working tree and nothing forces "what runs" to equal "what is committed".
    Three independent questions, reported separately because they have
    different fixes and different blast radii:

    * uncommitted - the code we run exists in exactly one place on earth.
    * unpushed    - CI has never seen it; no teammate and no other node can get it.
    * unpublished - anyone consuming this from PyPI gets different code.

    The unpublished check is content-based and network-bound, so it only runs
    under *deep*. Comparing version STRINGS would be worse than useless here:
    capauth's repo and its wheel both said 0.2.14 while differing in eight
    authorization rules, so a version comparison would have actively confirmed
    "in sync" for the exact case this exists to catch.
    """
    checks: list[Check] = []

    for pkg in _SOURCE_PACKAGES:
        repo = _repo_root_for(pkg)
        if repo is None:
            # Either not installed (already reported by _check_packages) or
            # installed from a real wheel, which is the reproducible case.
            continue

        dirty = _git(repo, "status", "--porcelain")
        if dirty is None:
            checks.append(
                Check(
                    name=f"source:{pkg}:uncommitted",
                    description=f"{pkg} working tree vs HEAD",
                    passed=False,
                    unknown=True,
                    detail=f"UNKNOWN: could not read git status in {repo}",
                    category="source",
                )
            )
        else:
            # Ignore untracked files: a checkout collects build output and
            # scratch files constantly, and flagging those would bury the
            # signal that actually matters (edited tracked code).
            tracked = [ln for ln in dirty.splitlines() if not ln.startswith("??")]
            checks.append(
                Check(
                    name=f"source:{pkg}:uncommitted",
                    description=f"{pkg} working tree vs HEAD",
                    passed=not tracked,
                    detail=(
                        f"{len(tracked)} tracked file(s) modified - this code runs "
                        f"here and exists nowhere else"
                        if tracked
                        else "clean"
                    ),
                    fix=f"git -C {repo} diff  # review, then commit or restore",
                    category="source",
                )
            )

        checks.append(_unpushed_check(pkg, repo))

        if deep:
            checks.append(_unpublished_check(pkg, repo))

    return checks


def _unpushed_check(pkg: str, repo: Path) -> Check:
    """Is HEAD reachable from the remote, or does it live only on this node?"""
    upstream = _git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if upstream is None:
        # No upstream (detached HEAD, a local-only branch, no remote). That is
        # a legitimate state, not a defect, but it does mean we cannot answer.
        branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD") or "?"
        return Check(
            name=f"source:{pkg}:unpushed",
            description=f"{pkg} HEAD vs its remote",
            passed=False,
            unknown=True,
            detail=f"UNKNOWN: branch {branch} has no upstream to compare against",
            category="source",
        )

    ahead = _git(repo, "rev-list", "--count", "@{u}..HEAD")
    if ahead is None or not ahead.isdigit():
        return Check(
            name=f"source:{pkg}:unpushed",
            description=f"{pkg} HEAD vs its remote",
            passed=False,
            unknown=True,
            detail=f"UNKNOWN: could not count commits ahead of {upstream}",
            category="source",
        )

    n = int(ahead)
    return Check(
        name=f"source:{pkg}:unpushed",
        description=f"{pkg} HEAD vs its remote",
        passed=n == 0,
        detail=(
            f"{n} commit(s) ahead of {upstream} - CI has never seen this"
            if n
            else f"in sync with {upstream}"
        ),
        fix=f"git -C {repo} push",
        category="source",
    )


def _unpublished_check(pkg: str, repo: Path) -> Check:
    """Does the checkout's package tree match the released artifact's?

    Compares CONTENT (a hash over the package's .py files), not version
    strings, because the failure this exists to catch is precisely a repo and
    a wheel that agree on the version and disagree on the code.
    """
    dist = _distribution_name(pkg)
    local = _tree_digest(repo, pkg)
    if local is None:
        return Check(
            name=f"source:{pkg}:unpublished",
            description=f"{pkg} checkout vs released artifact",
            passed=False,
            unknown=True,
            detail=f"UNKNOWN: could not hash the local package tree for {pkg}",
            category="source",
        )

    published = _published_tree_digest(dist, pkg)
    if published is None:
        return Check(
            name=f"source:{pkg}:unpublished",
            description=f"{pkg} checkout vs released artifact",
            passed=False,
            unknown=True,
            detail=(
                f"UNKNOWN: no comparable release for {dist} "
                f"(offline, never published, or a non-wheel release)"
            ),
            category="source",
        )

    return Check(
        name=f"source:{pkg}:unpublished",
        description=f"{pkg} checkout vs released artifact",
        passed=local == published,
        detail=(
            "checkout matches the latest release"
            if local == published
            else (
                "checkout DIFFERS from the latest release - consumers installing "
                "from PyPI get different code (version numbers may still match)"
            )
        ),
        fix=f"cut a release from {repo} (bump, merge, tag)",
        category="source",
    )


def _distribution_name(pkg: str) -> str:
    """Map an import name to its PyPI distribution name where they differ."""
    return {"skchat": "skchat-sovereign"}.get(pkg, pkg)


def _tree_digest(repo: Path, pkg: str) -> Optional[str]:
    """Stable hash over a package's .py sources in a checkout."""
    for candidate in (repo / "src" / pkg, repo / pkg):
        if candidate.is_dir():
            return _digest_py_files(candidate)
    return None


def _digest_py_files(root: Path) -> Optional[str]:
    """Hash every .py under *root*, path-sorted so the result is order-stable.

    Only .py files: a wheel and a checkout legitimately differ in build
    metadata, caches, and data files, and treating that as drift would make
    the check cry wolf on every package.
    """
    import hashlib

    if not root.is_dir():
        return None
    try:
        files = sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
        # An empty tree must be unknown, NOT a digest. rglob over a missing or
        # empty directory yields nothing and hashes to the digest of the empty
        # string, so two failed extractions would hash identically and the
        # check would confidently report "matches the release" having compared
        # nothing at all. That is the exact false pass this check exists to
        # avoid, so refuse to answer instead.
        if not files:
            return None
        h = hashlib.sha256()
        for f in files:
            h.update(f.relative_to(root).as_posix().encode())
            h.update(f.read_bytes())
        return h.hexdigest()
    except OSError as exc:
        logger.debug("hashing %s failed: %s", root, exc)
        return None


def _published_tree_digest(dist: str, pkg: str) -> Optional[str]:
    """Download the latest released wheel and hash its package tree the same way.

    Returns None on ANY failure (offline, unpublished, sdist-only), so the
    caller reports unknown rather than inventing a mismatch.
    """
    import tempfile
    import zipfile

    with tempfile.TemporaryDirectory() as tmp:
        try:
            proc = subprocess.run(
                [
                    "pip",
                    "download",
                    dist,
                    "--no-deps",
                    "--only-binary",
                    ":all:",
                    "--no-cache-dir",
                    "-d",
                    tmp,
                ],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("pip download %s failed: %s", dist, exc)
            return None
        if proc.returncode != 0:
            return None

        wheels = list(Path(tmp).glob("*.whl"))
        if not wheels:
            return None
        extract = Path(tmp) / "x"
        try:
            with zipfile.ZipFile(wheels[0]) as zf:
                zf.extractall(extract)
        except (OSError, zipfile.BadZipFile) as exc:
            logger.debug("unpacking %s failed: %s", wheels[0], exc)
            return None

        pkg_dir = extract / pkg
        if not pkg_dir.is_dir():
            return None
        return _digest_py_files(pkg_dir)


def _check_versions() -> list[Check]:
    """Check for outdated ecosystem packages."""
    checks = []

    try:
        from .version_check import check_versions

        report = check_versions(check_pypi=True)
        for pkg in report.packages:
            if not pkg.installed:
                continue
            if pkg.up_to_date:
                continue
            checks.append(
                Check(
                    name=f"version:{pkg.name}",
                    description=f"{pkg.name} outdated ({pkg.installed} \u2192 {pkg.latest})",
                    passed=False,
                    detail=f"installed: {pkg.installed}, latest: {pkg.latest}",
                    fix=f"pip install --upgrade {pkg.name}",
                    category="packages",
                )
            )
    except Exception as exc:
        logger.warning("Version check failed (non-fatal): %s", exc)

    return checks


# ───────────────────────────────────────────────────────────────────────────
# AI-harness (Claude Code) environment checks
# ───────────────────────────────────────────────────────────────────────────


def _claude_config_home() -> Path:
    """Resolve the Claude Code config directory (honours CLAUDE_CONFIG_DIR)."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()


def _load_json_safe(path: Path) -> dict:
    """Load JSON from *path*, returning {} on any error (missing/invalid)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _expected_mcp_servers() -> dict[str, dict]:
    """Spec for the SK* MCP servers an agent expects, with derived env.

    Agent name and home are derived from the environment so the spec stays
    portable across agents/machines (no hardcoded identity).
    """
    from . import DEFAULT_AGENT

    agent = os.environ.get("SKAGENT") or os.environ.get("SKCAPSTONE_AGENT") or DEFAULT_AGENT
    sk_home = os.environ.get("SKCAPSTONE_HOME") or str(Path("~/.skcapstone").expanduser())
    return {
        "skmemory": {
            "binary": "skmemory-mcp",
            "env": {"SKAGENT": agent, "SKMEMORY_AGENT": agent, "SKCAPSTONE_HOME": sk_home},
            "autofix": True,
        },
        "skcapstone": {
            "binary": "skcapstone-mcp",
            "env": {"SKAGENT": agent, "SKCAPSTONE_AGENT": agent, "SKCAPSTONE_HOME": sk_home},
            "autofix": True,
        },
        # skchat identity (SKCHAT_IDENTITY) is account-specific - never guessed.
        "skchat": {"binary": "skchat-mcp", "env": {}, "autofix": False},
    }


def _registered_mcp_servers() -> set[str]:
    """MCP server names from the locations Claude Code actually reads.

    Reads global + per-project ``mcpServers`` in ``~/.claude.json`` and a
    checked-in ``.mcp.json`` in the current directory.
    """
    names: set[str] = set()
    cc = _load_json_safe(Path("~/.claude.json").expanduser())
    names.update((cc.get("mcpServers") or {}).keys())
    for proj in (cc.get("projects") or {}).values():
        if isinstance(proj, dict):
            names.update((proj.get("mcpServers") or {}).keys())
    dotmcp = _load_json_safe(Path(".mcp.json").resolve())
    names.update((dotmcp.get("mcpServers") or {}).keys())
    return names


def _dead_config_mcp_servers() -> set[str]:
    """MCP server names defined ONLY where Claude Code does NOT read them.

    Namely ``~/.claude/settings.json``'s ``mcpServers`` block and a
    top-level ``~/.claude/mcp.json`` - both silently ignored by Claude Code.
    """
    ch = _claude_config_home()
    names: set[str] = set()
    names.update((_load_json_safe(ch / "settings.json").get("mcpServers") or {}).keys())
    names.update(_load_json_safe(ch / "mcp.json").keys())
    return names


def _is_skcapstone_binary_cmd(command: str) -> bool:
    """True only when a hook command's *executable* is the skcapstone binary.

    The SessionStart-hook check must not match on a bare ``"skcapstone" in
    command`` substring: that false-positives on a hook script living under a
    ``skcapstone-repos/`` path (e.g. skmemory's ``sk-activity-inject.sh``) and
    on the sibling ``skcapstone-mcp`` binary - neither of which is the
    ``skcapstone`` CLI. Matching the first token's basename is precise.

    Args:
        command: The full hook command string.

    Returns:
        True iff the command's first whitespace-delimited token is the
        ``skcapstone`` executable (by basename).
    """
    parts = command.strip().split()
    if not parts:
        return False
    return Path(parts[0]).name == "skcapstone"


def _check_harness_env(home: Path) -> list[Check]:
    """Validate the AI-harness (Claude Code) environment configuration.

    Catches the silent traps that leave an agent waking up cold:
      * MCP servers defined where Claude Code never reads them,
      * a SessionStart hook pointing at a stale/missing ``skcapstone`` binary,
      * a missing ``skwhisper`` CLI shim when the whisper layer is in use.

    No-ops gracefully (single informational check) when Claude Code is not
    detected, so non-Claude-Code users are not spammed with failures.

    Args:
        home: Agent home directory.

    Returns:
        List of Check results in the ``harness`` category.
    """
    checks: list[Check] = []

    if not Path("~/.claude.json").expanduser().exists():
        checks.append(
            Check(
                name="harness:claude-code",
                description="Claude Code config (~/.claude.json)",
                passed=True,
                detail="not detected - skipping harness checks",
                category="harness",
            )
        )
        return checks

    registered = _registered_mcp_servers()
    dead = _dead_config_mcp_servers()

    for name, spec in _expected_mcp_servers().items():
        if name in registered:
            checks.append(
                Check(
                    name=f"harness:mcp:{name}",
                    description=f"MCP server '{name}' registered with Claude Code",
                    passed=True,
                    detail="present in a config Claude Code reads",
                    category="harness",
                )
            )
            continue

        if name in dead:
            detail = "defined ONLY in settings.json/mcp.json (not read by Claude Code)"
        else:
            detail = "not registered"
        binary = shutil.which(spec["binary"]) or spec["binary"]
        if spec["autofix"]:
            env_flags = " ".join(f"-e {k}={v}" for k, v in spec["env"].items())
            fix = f"claude mcp add {name} --scope user {env_flags} -- {binary}"
        else:
            fix = (
                f"claude mcp add {name} --scope user -e SKCHAT_IDENTITY=<your-identity> "
                f"-- {binary}  # identity is account-specific"
            )
        checks.append(
            Check(
                name=f"harness:mcp:{name}",
                description=f"MCP server '{name}' registered with Claude Code",
                passed=False,
                detail=detail,
                fix=fix,
                category="harness",
            )
        )

    # SessionStart hook must reference an existing skcapstone binary.
    settings = _load_json_safe(_claude_config_home() / "settings.json")
    hook_cmds = [
        h.get("command", "")
        for entry in (settings.get("hooks", {}).get("SessionStart") or [])
        for h in (entry.get("hooks") or [])
        if _is_skcapstone_binary_cmd(h.get("command", ""))
    ]
    if hook_cmds:
        live = shutil.which("skcapstone")
        live_real = str(Path(live).resolve()) if live else None
        missing = None
        stale = None
        hook_binary = ""
        for cmd in hook_cmds:
            hook_binary = cmd.strip().split()[0] if cmd.strip() else ""
            if "/" in hook_binary:
                resolved = Path(hook_binary).expanduser()
                if not resolved.exists():
                    missing = hook_binary
                    break
                # Present but pointing at a *different* skcapstone than PATH -
                # this is the stale-install trap (e.g. an old pyenv shim).
                if live_real and str(resolved.resolve()) != live_real:
                    stale = hook_binary
            elif not shutil.which(hook_binary):
                missing = hook_binary
                break

        if missing:
            checks.append(
                Check(
                    name="harness:hook:sessionstart",
                    description="SessionStart hook skcapstone binary",
                    passed=False,
                    detail=f"hook references missing binary: {missing}",
                    fix=f"Repoint the hook at {live or 'the live skcapstone'} (skcapstone doctor --fix)",  # noqa: E501
                    category="harness",
                )
            )
        elif stale:
            checks.append(
                Check(
                    name="harness:hook:sessionstart",
                    description="SessionStart hook skcapstone binary",
                    passed=False,
                    detail=f"hook uses {stale}, but PATH skcapstone is {live} (possible stale install)",  # noqa: E501
                    fix=f"Repoint the hook at {live} (skcapstone doctor --fix)",
                    category="harness",
                )
            )
        else:
            checks.append(
                Check(
                    name="harness:hook:sessionstart",
                    description="SessionStart hook skcapstone binary",
                    passed=True,
                    detail=hook_binary,
                    category="harness",
                )
            )

    checks.extend(_check_yolo())

    # skwhisper CLI shim - only required when this agent uses the whisper layer.
    if (home / "skwhisper").exists():
        wpath = shutil.which("skwhisper")
        checks.append(
            Check(
                name="harness:skwhisper",
                description="skwhisper CLI on PATH",
                passed=bool(wpath),
                detail=wpath or "not found (whisper layer present but no CLI shim)",
                fix=(
                    ""
                    if wpath
                    else "Add a shim on PATH that runs `python -m skwhisper` "
                    "with the skwhisper repo on PYTHONPATH"
                ),
                category="harness",
            )
        )

    return checks


def _check_yolo() -> list[Check]:
    """Report the permission-bypass (YOLO) wiring for the AI harness wrappers.

    The picker's ``claude``/``codex``/``opencode`` wrapper functions append a
    permission-bypass flag only when the matching ``SK_*_YOLO`` env var is ``1``
    (see ``sk-agent-picker.sh``). This check surfaces two things that silently
    diverge otherwise:

      * whether the bypass is active in *this* environment, and
      * whether it is persisted in a shell rc file so future shells match.

    It is intentionally non-judgemental about ON vs OFF - both are valid
    depending on the box - and only flags an *inconsistency* (active in the
    current env but not persisted, so the next fresh shell would behave
    differently). Detection is best-effort: ``doctor`` runs as a subprocess and
    cannot see live shell functions, so it reads the env var and greps rc files.

    Returns:
        One Check per harness tool (claude/codex/opencode/agent) that has YOLO
        active in the env or persisted in an rc file; nothing for tools left at
        the safe default, plus a single summary line when all are default-off.
    """
    rc_files = [
        Path.home() / ".bashrc",
        Path.home() / ".zshrc",
        Path.home() / ".bash_profile",
        Path.home() / ".profile",
    ]
    rc_text = ""
    for rc in rc_files:
        try:
            rc_text += rc.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

    tools = [
        ("claude", "SK_CLAUDE_YOLO", "--dangerously-skip-permissions"),
        ("codex", "SK_CODEX_YOLO", "--dangerously-bypass-approvals-and-sandbox"),
        ("opencode", "SK_OPENCODE_YOLO", "all-tools-allowed"),
        ("agent", "SK_CURSOR_YOLO", "--yolo"),
    ]

    checks: list[Check] = []
    any_active = False
    for tool, var, flag in tools:
        env_on = os.environ.get(var, "0") == "1"
        persisted = f"export {var}=1" in rc_text or f"{var}=1" in rc_text
        if not env_on and not persisted:
            continue
        any_active = True
        if env_on and persisted:
            checks.append(
                Check(
                    name=f"harness:yolo:{tool}",
                    description=f"{tool} permission bypass ({var})",
                    passed=True,
                    detail=f"ENABLED globally - adds {flag}",
                    category="harness",
                )
            )
        elif env_on and not persisted:
            checks.append(
                Check(
                    name=f"harness:yolo:{tool}",
                    description=f"{tool} permission bypass ({var})",
                    passed=False,
                    detail="active in this shell but NOT persisted in any rc file",
                    fix=f"Add `export {var}=1` to ~/.bashrc to make it permanent",
                    category="harness",
                )
            )
        else:  # persisted but not in current env (stale shell / rc not sourced)
            checks.append(
                Check(
                    name=f"harness:yolo:{tool}",
                    description=f"{tool} permission bypass ({var})",
                    passed=True,
                    detail="persisted in rc file (re-source the shell to activate)",
                    category="harness",
                )
            )

    if not any_active:
        checks.append(
            Check(
                name="harness:yolo",
                description="AI-harness permission bypass (SK_*_YOLO)",
                passed=True,
                detail="disabled - wrappers run with permission prompts (safe default)",
                category="harness",
            )
        )

    return checks


@dataclass
class FixResult:
    """Result of attempting to auto-fix a failing check.

    Attributes:
        check_name: Name of the check that was fixed.
        success: Whether the fix succeeded.
        action: Description of what was done.
        error: Error message if the fix failed.
    """

    check_name: str
    success: bool
    action: str = ""
    error: str = ""


def run_fixes(report: DiagnosticReport, home: Path) -> list[FixResult]:
    """Attempt to auto-fix failing checks by creating missing directories and files.

    Args:
        report: Diagnostic report with failing checks.
        home: Agent home directory.

    Returns:
        List of FixResult for each attempted fix.
    """
    results: list[FixResult] = []

    for check in report.checks:
        if check.passed:
            continue

        # Migrate shared single-file stores to per-writer files. These are the
        # cause of the recurring sync-conflict churn, so unlike the conflict
        # files themselves (where a human must pick the authoritative copy)
        # this is safe to automate: every migration preserves all rows and is
        # idempotent.
        if check.name == "sync:multi-writer":
            for label, path in multi_writer_migrations(home):
                try:
                    if path.name == "events.jsonl":
                        from skharness.activity import migrate_legacy_activity_layout

                        migrate_legacy_activity_layout(path.parent)
                        action = f"Partitioned {label} per node ({path.parent}/<node>/)"
                    else:
                        from .fallback_tracker import migrate_legacy_fallbacks

                        moved = migrate_legacy_fallbacks(path, home / "fallbacks")
                        action = f"Migrated {moved} row(s) of {label} to per-writer files"
                    results.append(FixResult(check_name=check.name, success=True, action=action))
                except Exception as exc:  # noqa: BLE001 - report, never abort the pass
                    results.append(
                        FixResult(
                            check_name=check.name,
                            success=False,
                            action=f"Migrate {label}",
                            error=str(exc),
                        )
                    )
            continue

        # Fix missing directories
        if check.name == "home:exists":
            try:
                home.mkdir(parents=True, exist_ok=True)
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=True,
                        action=f"Created agent home directory {home}",
                    )
                )
            except OSError as exc:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error=str(exc),
                    )
                )

        # Fix missing directories
        elif check.name.startswith("home:") and check.name != "home:manifest":
            dirname = check.name.split(":", 1)[1]
            dirpath = home / dirname
            try:
                dirpath.mkdir(parents=True, exist_ok=True)
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=True,
                        action=f"Created directory {dirpath}",
                    )
                )
            except OSError as exc:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error=str(exc),
                    )
                )

        # Fix missing manifest
        elif check.name == "home:manifest":
            manifest_path = home / "manifest.json"
            try:
                if manifest_path.exists():
                    raise FileExistsError(
                        f"Refusing to overwrite existing manifest: {manifest_path}"
                    )
                data = {
                    "name": os.environ.get("SKCAPSTONE_AGENT", "sovereign"),
                    "version": "0.0.0",
                    "created_at": "",
                    "connectors": [],
                }
                manifest_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=True,
                        action=f"Created default manifest at {manifest_path}",
                    )
                )
            except (OSError, FileExistsError) as exc:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error=str(exc),
                    )
                )

        # Fix missing memory store
        elif check.name == "memory:store":
            memory_dir = _resolve_memory_dir(home)
            try:
                for layer in ("short-term", "mid-term", "long-term"):
                    (memory_dir / layer).mkdir(parents=True, exist_ok=True)
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=True,
                        action=f"Created memory directories at {memory_dir}",
                    )
                )
            except OSError as exc:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error=str(exc),
                    )
                )

        # Rebuild missing memory index
        elif check.name == "memory:index":
            memory_dir = _resolve_memory_dir(home)
            index_path = memory_dir / "index.json"
            try:
                index_data: dict[str, dict] = {}
                for layer in ("short-term", "mid-term", "long-term"):
                    layer_dir = memory_dir / layer
                    if not layer_dir.exists():
                        continue
                    for memory_file in layer_dir.glob("*.json"):
                        try:
                            payload = json.loads(memory_file.read_text(encoding="utf-8"))
                        except (OSError, json.JSONDecodeError):
                            continue
                        memory_id = (
                            payload.get("memory_id") or payload.get("id") or memory_file.stem
                        )
                        index_data[memory_id] = {
                            "layer": layer,
                            "tags": payload.get("tags", []),
                            "importance": payload.get("importance"),
                            "created_at": payload.get("created_at"),
                        }
                memory_dir.mkdir(parents=True, exist_ok=True)
                index_path.write_text(json.dumps(index_data, indent=2), encoding="utf-8")
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=True,
                        action=f"Rebuilt memory index at {index_path}",
                    )
                )
            except OSError as exc:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error=str(exc),
                    )
                )

        # Fix missing sync directory
        elif check.name == "sync:dir":
            sync_dir = home / "sync"
            try:
                for subdir in ("outbox", "inbox", "archive"):
                    (sync_dir / subdir).mkdir(parents=True, exist_ok=True)
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=True,
                        action=f"Created sync directories at {sync_dir}",
                    )
                )
            except OSError as exc:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error=str(exc),
                    )
                )

        # Fix Codex global SK agent context bootstrap
        elif check.name == "codex:agent_context":
            try:
                from .codex_setup import ensure_codex_setup

                actions = ensure_codex_setup()
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=True,
                        action=(
                            ", ".join(actions) if actions else "Codex bootstrap already configured"
                        ),
                    )
                )
            except OSError as exc:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error=str(exc),
                    )
                )

        # Register a missing MCP server with Claude Code (user scope).
        elif check.name.startswith("harness:mcp:"):
            name = check.name.split(":", 2)[2]
            spec = _expected_mcp_servers().get(name)
            if not spec or not spec.get("autofix"):
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error="manual fix required (identity is account-specific) - see hint",
                    )
                )
            elif not shutil.which("claude"):
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error="claude CLI not found on PATH",
                    )
                )
            else:
                binary = shutil.which(spec["binary"]) or spec["binary"]
                cmd = ["claude", "mcp", "add", name, "--scope", "user"]
                for key, val in spec["env"].items():
                    cmd += ["-e", f"{key}={val}"]
                cmd += ["--", binary]
                try:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                    if proc.returncode == 0:
                        results.append(
                            FixResult(
                                check_name=check.name,
                                success=True,
                                action=f"Registered MCP server '{name}' (user scope)",
                            )
                        )
                    else:
                        results.append(
                            FixResult(
                                check_name=check.name,
                                success=False,
                                error=(proc.stderr or proc.stdout).strip()[:200],
                            )
                        )
                except (subprocess.SubprocessError, OSError) as exc:
                    results.append(
                        FixResult(
                            check_name=check.name,
                            success=False,
                            error=str(exc),
                        )
                    )

        # Repoint a stale SessionStart hook at the live skcapstone binary.
        elif check.name == "harness:hook:sessionstart":
            live = shutil.which("skcapstone")
            settings_path = _claude_config_home() / "settings.json"
            if not live:
                results.append(
                    FixResult(
                        check_name=check.name,
                        success=False,
                        error="live skcapstone not found on PATH",
                    )
                )
            else:
                try:
                    data = json.loads(settings_path.read_text(encoding="utf-8"))
                    changed = False
                    for entry in data.get("hooks", {}).get("SessionStart", []):
                        for hook in entry.get("hooks", []):
                            cmd_str = hook.get("command", "")
                            # Match the executable, not a substring - otherwise a
                            # hook script under skcapstone-repos/ would have its
                            # path destructively rewritten to the skcapstone binary.
                            if not _is_skcapstone_binary_cmd(cmd_str):
                                continue
                            parts = cmd_str.split()
                            if parts and parts[0] != live:
                                parts[0] = live
                                hook["command"] = " ".join(parts)
                                changed = True
                    if changed:
                        settings_path.write_text(
                            json.dumps(data, indent=2) + "\n", encoding="utf-8"
                        )
                        results.append(
                            FixResult(
                                check_name=check.name,
                                success=True,
                                action=f"Repointed SessionStart hook to {live}",
                            )
                        )
                    else:
                        results.append(
                            FixResult(
                                check_name=check.name,
                                success=False,
                                error="no stale skcapstone hook command found to repair",
                            )
                        )
                except (OSError, json.JSONDecodeError) as exc:
                    results.append(
                        FixResult(
                            check_name=check.name,
                            success=False,
                            error=str(exc),
                        )
                    )

    return results


def _get_tool_version(tool: str) -> Optional[str]:
    """Try to get a tool's version string.

    Args:
        tool: Tool name on PATH.

    Returns:
        Version string, or None.
    """
    try:
        result = subprocess.run(
            [tool, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            first_line = result.stdout.strip().split("\n")[0]
            return first_line[:80]
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None


# ---------------------------------------------------------------------------
# Deploy checks (category "deploy").
#
# Production must be a released build of main. Three ways it silently stops
# being one, each its own check because each has its own fix:
#   deploy:editable      a dist in the deploy venv is an editable install, so
#                        production is whatever branch that tree is on
#   deploy:exec-in-tree  a unit, Claude Code or Hermes MCP command runs a file
#                        inside a git working tree that agents branch in
#   deploy:manifest      an installed SK version differs from the manifest
# The manifest is read from the local clone without fetching unless --deep,
# so a session-start doctor stays fast and works offline.
# ---------------------------------------------------------------------------


def _check_deploy(deep: bool = False) -> list[Check]:
    """Report deploy drift as doctor checks. See :mod:`skcapstone.deploy`."""
    from .deploy import ManifestUnavailableError, resolve_manifest
    from .deploy.drift import compute
    from .deploy.rollout import Paths

    paths = Paths.default()
    venv_python = paths.venv_link / "bin" / "python"
    if not venv_python.exists():
        venv_python = Path(sys.executable)
    try:
        manifest, _mid = resolve_manifest(paths.state_dir, fetch=deep)
    except (ManifestUnavailableError, OSError, ValueError):
        manifest = None
    try:
        report = compute(Path.home(), venv_python, manifest, state_dir=paths.state_dir)
    except Exception as exc:  # noqa: BLE001 - a broken probe is unknown, not a pass
        return [
            Check(
                name="deploy:drift",
                description="Production runs released main",
                passed=False,
                unknown=True,
                detail=f"UNKNOWN: drift probe failed: {exc}",
                category="deploy",
            )
        ]

    def _one(name: str, desc: str, items: list[str], fix: str) -> Check:
        shown = "; ".join(items[:6]) + (f"; and {len(items) - 6} more" if len(items) > 6 else "")
        return Check(
            name=name,
            description=desc,
            passed=not items,
            detail=f"{len(items)}: {shown}" if items else "none",
            fix=fix if items else "",
            category="deploy",
        )

    checks = [
        _one(
            "deploy:editable",
            f"No editable installs in {paths.venv_link}",
            report.editable,
            "skcapstone deploy apply  # rebuilds the venv from released versions; "
            "do dev work in ~/.skenv-dev or a per-worktree venv",
        ),
        _one(
            "deploy:exec-in-tree",
            "No unit or MCP command runs a file inside a git working tree",
            report.exec_in_tree,
            "Run the packaged entry point from ~/.skenv/bin, or add the files as a manifest "
            "tool (skcapstone deploy tools); list a deliberate exception under "
            "allow_exec_in_tree in the manifest",
        ),
        _one(
            "deploy:exec-missing",
            "Every live unit's program, script and working directory exists",
            report.missing,
            "restore the file from main as a manifest tool, or disable the unit if it is dead",
        ),
    ]
    if manifest is None:
        checks.append(
            Check(
                name="deploy:manifest",
                description="Installed SK versions match the release manifest",
                passed=False,
                unknown=True,
                detail=(
                    "UNKNOWN: no release manifest on this node "
                    "(SK_DEPLOY_MANIFEST_URL or SK_DEPLOY_MANIFEST_REPO"
                    " in ~/.config/sk-deploy/env)"
                ),
                category="deploy",
            )
        )
    else:
        checks.append(
            _one(
                "deploy:manifest",
                "Installed SK versions match the release manifest",
                report.behind,
                "skcapstone deploy plan && skcapstone deploy apply",
            )
        )
        checks.append(
            _one(
                "deploy:tools",
                "Tool exports match the release manifest",
                report.tools,
                "skcapstone deploy tools",
            )
        )
    if manifest is not None or report.files:
        checks.append(
            _one(
                "deploy:files",
                "Managed files match what the last deploy wrote",
                report.files,
                "skcapstone deploy tools  # rewrites them; edit the config repo, not the file",
            )
        )
    return checks
