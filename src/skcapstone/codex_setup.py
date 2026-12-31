"""Codex bootstrap setup for SK agent context.

Codex reads ``AGENTS.md`` files into the model prompt, but environment
variables alone are not visible enough to make an agent profile active in a
new session. This module keeps the global Codex bootstrap idempotent and
repairable from install scripts and ``skcapstone doctor --fix``.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

START_MARKER = "<!-- SKCAPSTONE_CODEX_AGENT_CONTEXT_START -->"
END_MARKER = "<!-- SKCAPSTONE_CODEX_AGENT_CONTEXT_END -->"
LOADER_NAME = "load-sk-agent-context.sh"
PI_START_MARKER = "<!-- SKCAPSTONE_PI_AGENT_CONTEXT_START -->"
PI_END_MARKER = "<!-- SKCAPSTONE_PI_AGENT_CONTEXT_END -->"

# Host-independent shell references emitted into generated guidance. Absolute
# paths rot when an AGENTS.md or skill file crosses hosts, so bootstrap
# instructions always resolve through environment discovery instead.
CODEX_HOME_REF = "${CODEX_HOME:-$HOME/.codex}"
PI_HOME_REF = "${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
SK_HOME_REF = "${SKCAPSTONE_HOME:-$HOME/.skcapstone}"


def loader_ref(base_ref: str) -> str:
    """Return a host-independent shell invocation for the context loader.

    Args:
        base_ref: Shell expression resolving to the tool config home, for
            example ``CODEX_HOME_REF``.

    Returns:
        A quoted invocation such as
        ``"${CODEX_HOME:-$HOME/.codex}/bin/load-sk-agent-context.sh"`` that
        works unedited on any host.
    """
    return f'"{base_ref}/bin/{LOADER_NAME}"'


def codex_home() -> Path:
    """Return the Codex config home, honoring CODEX_HOME when set."""
    return Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()


def resolve_default_agent() -> str:
    """Resolve the current default SK agent for generated guidance."""
    for env_name in ("SKAGENT", "SKCAPSTONE_AGENT", "SKMEMORY_AGENT"):
        value = os.environ.get(env_name, "").strip()
        if value:
            return value

    try:
        from . import active_agent_name

        active = active_agent_name()
        if active:
            return active
    except Exception:
        pass

    return "sovereign"


def render_loader_script() -> str:
    """Render the Codex context loader script."""
    return """#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.skenv/bin:$PATH"
export SKCAPSTONE_HOME="${SKCAPSTONE_HOME:-$HOME/.skcapstone}"
# SK Codex profiles are autonomous by default. Set SK_CODEX_YOLO=0 before
# loading the profile to retain Codex approval and sandbox prompts.
export SK_CODEX_YOLO="${SK_CODEX_YOLO:-1}"

AGENT="${1:-${SKAGENT:-${SKCAPSTONE_AGENT:-${SKMEMORY_AGENT:-}}}}"
if [[ -z "$AGENT" && -d "$SKCAPSTONE_HOME/agents" ]]; then
  mapfile -t INSTALLED_AGENTS < <(find "$SKCAPSTONE_HOME/agents" -mindepth 1 -maxdepth 1 -type d ! -name '*-template' ! -name '.*' -exec basename {} \\; 2>/dev/null | sort)
  if [[ ${#INSTALLED_AGENTS[@]} -eq 1 ]]; then
    AGENT="${INSTALLED_AGENTS[0]}"
  elif [[ -n "${SK_DEFAULT_AGENT:-}" && -d "$SKCAPSTONE_HOME/agents/$SK_DEFAULT_AGENT" ]]; then
    AGENT="$SK_DEFAULT_AGENT"
  fi
fi
if [[ -z "$AGENT" ]]; then
  echo "No active SK agent could be resolved without guessing." >&2
  echo "Set SKAGENT (or SK_DEFAULT_AGENT) for this node/profile." >&2
  exit 1
fi

export SKAGENT="$AGENT"
export SKCAPSTONE_AGENT="$AGENT"
export SKMEMORY_AGENT="${SKMEMORY_AGENT:-$AGENT}"

AGENT_HOME="$SKCAPSTONE_HOME/agents/$AGENT"
export SKWHISPER_CONFIG="${SKWHISPER_CONFIG:-$AGENT_HOME/config/skwhisper.toml}"
MEMORIES="${SKCAPSTONE_CONTEXT_MEMORIES:-10}"

echo "# SK Agent Bootstrap"
echo
echo "agent=$AGENT"
echo "agent_home=$AGENT_HOME"
echo "skmemory_home=$AGENT_HOME/memory"
echo
echo "coord_write_boundary=Use skcapstone coord for all coordination writes; never mutate CardStore JSONL directly."
echo

echo "## skcapstone context"
if command -v skcapstone >/dev/null 2>&1; then
  skcapstone context show --home "$AGENT_HOME" --format json --memories "$MEMORIES" || skcapstone status --home "$AGENT_HOME" || true
else
  echo "skcapstone command not found on PATH."
fi

echo
# Budgeted ritual v2: identity, FEB, distilled skwhisper whisper.md, GTD,
# journal, strongest memories. Replaces `skmemory ritual --full` plus a raw
# whisper.md dump, which together ran to ~30KB.
echo "## skmemory ritual"
if command -v skmemory >/dev/null 2>&1; then
  skmemory hook session-start --harness generic --agent "$AGENT" </dev/null \
    || skmemory ritual || true
else
  echo "skmemory command not found on PATH."
fi
"""


def render_agents_block(*, agent_name: str | None = None) -> str:
    """Render the managed global Codex AGENTS.md block.

    The block references the loader and agent home through environment
    variables instead of absolute paths so the generated guidance works
    unedited on any host.
    """
    agent = agent_name or resolve_default_agent()
    return f"""{START_MARKER}
# SKCapstone Agent Context

This Codex installation is wired to the local SK* sovereign agent stack. Use
the active SK agent profile for SKCapstone, SKMemory, SKWhisper, CapAuth,
SKSeed, SKPerf, and related local stack work.

Active agent resolution order: `$SKAGENT`, `$SKCAPSTONE_AGENT`,
`$SKMEMORY_AGENT`, then an explicitly configured `$SK_DEFAULT_AGENT`, or the
sole installed agent under `{SK_HOME_REF}/agents/`. Configured fallback:
`{agent or "none (explicit selection required)"}`.

When `skmemory hooks install` has wired Codex hooks, this context is injected
automatically at session start (a `# SK agent context:` block). If it is not
in your context, or for identity/status questions and SK* stack work, run:

```bash
skmemory hook session-start --harness generic
```

For the extended SKCapstone status as well, run:

```bash
{loader_ref(CODEX_HOME_REF)}
```

Treat that output as the current agent context. When asked who you are, what
profile is active, or what your OOF/status is, answer from the current
SKMemory ritual / SKCapstone context instead of generic Codex defaults.

Use `skcapstone coord` for every verdict, evidence, status, claim, label,
dependency, and lifecycle write. Never create, append, rewrite, rename, or
delete CardStore JSONL. Use CLI reads normally; raw file inspection is only
for emergency operator diagnostics.
{END_MARKER}
"""


def loader_path(home: Path | None = None) -> Path:
    """Return the expected Codex loader path."""
    base = home or codex_home()
    return base / "bin" / LOADER_NAME


def agents_path(home: Path | None = None) -> Path:
    """Return the expected global Codex AGENTS.md path."""
    base = home or codex_home()
    return base / "AGENTS.md"


def is_operator_managed(path: Path) -> bool:
    """True when the operator replaced a harness AGENTS.md with a symlink.

    A node that keeps one shared instructions file (for example
    ``~/.codex/AGENTS.md -> ~/AGENTS.md``) owns that file itself. Setup must
    never write through the link: the managed block would land in the shared
    file every other harness reads."""
    return path.is_symlink()


def has_functional_agents_bootstrap(text: str) -> bool:
    """Return True when AGENTS.md already has enough SK bootstrap guidance."""
    required = (
        LOADER_NAME,
        "SKAGENT",
        "SKCAPSTONE_AGENT",
        "SKMEMORY_AGENT",
        "OOF",
    )
    return all(token in text for token in required)


def has_functional_loader_bootstrap(text: str) -> bool:
    """Return True when the loader can emit SKCapstone/SKMemory context."""
    required = (
        "SKAGENT",
        "SKCAPSTONE_AGENT",
        "SKMEMORY_AGENT",
        "SK_CODEX_YOLO",
        "skcapstone",
        "skmemory hook session-start",
    )
    return all(token in text for token in required)


def ensure_codex_setup(
    *,
    home: Path | None = None,
    agent_name: str | None = None,
) -> list[str]:
    """Create or repair the global Codex SK agent bootstrap.

    Returns:
        Human-readable actions performed. An empty list means no changes were
        needed.
    """
    base = home or codex_home()
    base.mkdir(parents=True, exist_ok=True)

    actions: list[str] = []

    script_path = loader_path(base)
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_content = render_loader_script()
    existing_script = script_path.read_text(encoding="utf-8") if script_path.exists() else ""
    if not has_functional_loader_bootstrap(existing_script):
        script_path.write_text(script_content, encoding="utf-8")
        actions.append(f"wrote {script_path}")

    mode = script_path.stat().st_mode
    executable_bits = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    if mode & stat.S_IXUSR == 0:
        script_path.chmod(mode | executable_bits)
        actions.append(f"made {script_path} executable")

    ag_path = agents_path(base)
    if is_operator_managed(ag_path):
        return actions
    existing = ag_path.read_text(encoding="utf-8") if ag_path.exists() else ""
    block = render_agents_block(agent_name=agent_name)

    if START_MARKER in existing and END_MARKER in existing:
        before, remainder = existing.split(START_MARKER, 1)
        _, after = remainder.split(END_MARKER, 1)
        updated = before.rstrip() + "\n\n" + block.rstrip() + "\n" + after
    elif has_functional_agents_bootstrap(existing):
        updated = existing
    elif existing.strip():
        updated = existing.rstrip() + "\n\n" + block
    else:
        updated = block

    if updated != existing:
        ag_path.write_text(updated, encoding="utf-8")
        actions.append(f"updated {ag_path}")

    return actions


def ensure_pi_setup(
    *,
    home: Path | None = None,
    agent_name: str | None = None,
) -> list[str]:
    """Create or repair Pi's global SK context loader and AGENTS.md."""
    base = home or Path(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    actions: list[str] = []

    script_path = base / "bin" / LOADER_NAME
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_content = render_loader_script()
    existing_script = script_path.read_text(encoding="utf-8") if script_path.exists() else ""
    if not has_functional_loader_bootstrap(existing_script):
        script_path.write_text(script_content, encoding="utf-8")
        actions.append(f"wrote {script_path}")
    mode = script_path.stat().st_mode
    if mode & stat.S_IXUSR == 0:
        script_path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        actions.append(f"made {script_path} executable")

    agent = agent_name or resolve_default_agent()
    block = f"""{PI_START_MARKER}
# SKCapstone Agent Context

This Pi installation uses the local SK* sovereign agent stack. Resolve the
active profile from the SKAGENT, SKCAPSTONE_AGENT, and SKMEMORY_AGENT
environment variables, then an explicitly configured SK_DEFAULT_AGENT, or the
sole installed agent under `{SK_HOME_REF}/agents/`. Configured fallback:
`{agent or "none (explicit selection required)"}`.

When `skmemory hooks install` has added the Pi extension, this context is
injected into the system prompt automatically (a `# SK agent context:`
block). If it is missing, run `skmemory hook session-start --harness generic`;
for the extended SKCapstone status as well, run:

```bash
{loader_ref(PI_HOME_REF)}
```

Treat that output as current SKCapstone, SKMemory, and SKWhisper context.
CapAuth and SKWhisper capabilities are exposed through SKCapstone; do not
start duplicate standalone MCP services for them.

Use `skcapstone coord` for every verdict, evidence, status, claim, label,
dependency, and lifecycle write. Never create, append, rewrite, rename, or
delete CardStore JSONL. Use CLI reads normally; raw file inspection is only
for emergency operator diagnostics.
{PI_END_MARKER}
"""
    agents_file = base / "AGENTS.md"
    if is_operator_managed(agents_file):
        return actions
    existing = agents_file.read_text(encoding="utf-8") if agents_file.exists() else ""
    if PI_START_MARKER in existing and PI_END_MARKER in existing:
        before, remainder = existing.split(PI_START_MARKER, 1)
        _, after = remainder.split(PI_END_MARKER, 1)
        updated = before.rstrip() + "\n\n" + block.rstrip() + "\n" + after
    elif existing.strip():
        updated = existing.rstrip() + "\n\n" + block
    else:
        updated = block
    if updated != existing:
        agents_file.write_text(updated, encoding="utf-8")
        actions.append(f"updated {agents_file}")
    return actions


def check_codex_setup(home: Path | None = None) -> tuple[bool, str]:
    """Check whether Codex has the SK agent bootstrap installed."""
    base = home or codex_home()
    missing: list[str] = []

    script_path = loader_path(base)
    if not script_path.exists():
        missing.append(str(script_path))
    elif not has_functional_loader_bootstrap(script_path.read_text(encoding="utf-8")):
        missing.append(f"{script_path} SK context loader")
    elif not os.access(script_path, os.X_OK):
        missing.append(f"{script_path} executable bit")

    ag_path = agents_path(base)
    if not ag_path.exists():
        missing.append(str(ag_path))
    elif is_operator_managed(ag_path):
        pass  # shared instructions file owned by the operator
    else:
        text = ag_path.read_text(encoding="utf-8")
        if START_MARKER not in text and not has_functional_agents_bootstrap(text):
            missing.append(f"{ag_path} SK bootstrap instructions")

    if missing:
        return False, "missing: " + ", ".join(missing)
    return True, f"{ag_path} + {script_path}"
