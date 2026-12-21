#!/bin/bash
# install.sh — Sovereign Agent Suite Installer
#
# Installs all SK* packages into a dedicated virtualenv at ~/.skenv.
# This keeps the system Python clean and avoids --break-system-packages.
#
# Usage:
#   bash scripts/install.sh                  # Standard install
#   bash scripts/install.sh --dev             # Include dev/test tools
#   bash scripts/install.sh --force           # Recreate venv from scratch
#   bash scripts/install.sh --non-interactive # venv + pip install only; never
#                                              # prompt, never touch systemd
#
# After install, add to your shell profile:
#   export PATH="$HOME/.skenv/bin:$PATH"

set -euo pipefail

SKENV="${SKENV:-$HOME/.skenv}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
DEV_MODE=false
FORCE=false
NON_INTERACTIVE=false

for arg in "$@"; do
    case "$arg" in
        --dev)  DEV_MODE=true ;;
        --force) FORCE=true ;;
        --non-interactive) NON_INTERACTIVE=true ;;
    esac
done

# Editable installs are DEV ONLY and never go into the deploy venv. ~/.skenv is
# what every unit, timer and MCP server runs, so an editable install there makes
# production whatever branch a shared checkout is on. --dev targets ~/.skenv-dev;
# production nodes are rolled out with `skcapstone deploy apply` (released main).
if [[ "$DEV_MODE" == "true" ]] && [[ "$SKENV" == "$HOME/.skenv" ]]; then
    SKENV="$HOME/.skenv-dev"
fi

echo "=== Sovereign Agent Suite Installer ==="
echo ""

# ---------------------------------------------------------------------------
# Step 1: Check prerequisites
# ---------------------------------------------------------------------------
PYTHON=""
for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" &>/dev/null; then
        ver=$("$candidate" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
        major="${ver%%.*}"
        minor="${ver##*.}"
        if [[ "$major" -ge 3 ]] && [[ "$minor" -ge 10 ]]; then
            PYTHON="$candidate"
            break
        fi
    fi
done

if [[ -z "$PYTHON" ]]; then
    echo "ERROR: Python 3.10+ required. Found none."
    exit 1
fi

echo "[1/6] Using $PYTHON ($($PYTHON --version 2>&1))"

# ---------------------------------------------------------------------------
# Step 2: Create virtualenv
# ---------------------------------------------------------------------------
if [[ "$FORCE" == "true" ]] && [[ -d "$SKENV" ]]; then
    echo "[2/6] Removing existing venv (--force)..."
    rm -rf "$SKENV"
fi

if [[ ! -d "$SKENV" ]]; then
    echo "[2/6] Creating virtualenv at $SKENV..."
    "$PYTHON" -m venv "$SKENV"
else
    echo "[2/6] Virtualenv exists at $SKENV"
fi

PIP="$SKENV/bin/pip"
# Security floors for transitive dependencies (constraints are inert for packages
# an install does not use). See constraints/security-floors.txt. A conflict between
# these floors and a dependency cap aborts the install (scripts/lib/guarded-pip.sh)
# instead of silently installing less; SK_SKIP_SECURITY_FLOORS=1 opts out.
# shellcheck source=lib/guarded-pip.sh
source "$SCRIPT_DIR/lib/guarded-pip.sh"
SK_SECURITY_FLOORS="$REPO_ROOT/constraints/security-floors.txt"
if [[ "${SK_SKIP_SECURITY_FLOORS:-0}" == "1" ]]; then
    echo "WARNING: SK_SKIP_SECURITY_FLOORS=1, installing without the security floors." >&2
elif [[ -f "$SK_SECURITY_FLOORS" ]]; then
    export PIP_CONSTRAINT="$SK_SECURITY_FLOORS"
fi
guarded_pip_install --upgrade pip -q || echo "  (pip self-upgrade skipped)" >&2

# ---------------------------------------------------------------------------
# Step 3: Install SK* packages
# ---------------------------------------------------------------------------
echo "[3/6] Installing SK* packages..."

# Helper: --dev installs editable from a local checkout; otherwise the PyPI release
install_pkg() {
    local name="$1"
    local extras="${2:-}"
    local paths="${3:-}"

    for path in $paths; do
        if [[ "$DEV_MODE" == "true" ]] && [[ -d "$path" ]]; then
            if [[ -n "$extras" ]]; then
                guarded_pip_install -e "${path}[${extras}]" -q && echo "  $name (editable: $path)" && return 0
                # Retry without extras if they fail
                guarded_pip_install -e "$path" -q && echo "  $name (editable, no extras: $path)" && return 0
            else
                guarded_pip_install -e "$path" -q && echo "  $name (editable: $path)" && return 0
            fi
        fi
    done

    # Fall back to PyPI
    if [[ -n "$extras" ]]; then
        guarded_pip_install "${name}[${extras}]" -q && echo "  $name (PyPI)" && return 0
        guarded_pip_install "$name" -q && echo "  $name (PyPI, no extras)" && return 0
    else
        guarded_pip_install "$name" -q && echo "  $name (PyPI)" && return 0
    fi

    echo "  $name (FAILED — skipping)" && return 1
}

# Parent dir of skcapstone (where sibling repos might live)
PARENT="$(dirname "$REPO_ROOT")"
PILLAR="$PARENT/pillar-repos"

# Core packages (in dependency order)
install_pkg "capauth"    "all"                      "$PILLAR/capauth $PARENT/capauth"
install_pkg "cloud9" ""                    "$PILLAR/cloud9 $PARENT/cloud9 $PILLAR/cloud9-python $PARENT/cloud9-python"
install_pkg "skmemory"   ""                         "$PILLAR/skmemory $PARENT/skmemory"
install_pkg "skcomms"     "cli,crypto,discovery,api" "$PILLAR/skcomms $PARENT/skcomms"
install_pkg "skcapstone" ""                         "$REPO_ROOT"
install_pkg "skchat-sovereign" "all"                "$PARENT/skchat"
install_pkg "skseal"     ""                         "$PARENT/skseal"
install_pkg "skskills"   ""                         "$PARENT/skskills"
install_pkg "sksecurity" ""                         "$PARENT/sksecurity $PILLAR/SKSecurity $PARENT/SKSecurity"
install_pkg "skseed"     ""                         "$PILLAR/skseed $PARENT/skseed"
install_pkg "skwhisper"  ""                         "$PARENT/skwhisper-dev $PILLAR/skwhisper $PARENT/skwhisper"

# Show what actually landed. A constrained PyPI install can resolve to an OLDER
# release of a package whose latest one still caps a floored dependency (the
# resolver backtracks instead of failing); that is not an error pip reports, so
# make it visible.
echo "  installed versions:"
"$PIP" list --format=freeze 2>/dev/null \
    | grep -iE '^(capauth|cloud9|skmemory|skcomms|skcapstone|skchat[-_a-z]*|skseal|skskills|sksecurity|skseed|skwhisper)==' \
    | sed 's/^/    /' || true

# ---------------------------------------------------------------------------
# Step 4: Dev tools (optional)
# ---------------------------------------------------------------------------
if [[ "$DEV_MODE" == "true" ]]; then
    echo "[4/6] Installing dev tools..."
    guarded_pip_install pytest pytest-cov ruff black -q
    echo "  pytest, pytest-cov, ruff, black"
else
    echo "[4/6] Skipping dev tools (use --dev to include)"
fi

# ---------------------------------------------------------------------------
# Step 5: Register skills & MCP servers
# ---------------------------------------------------------------------------
echo "[5/6] Registering skills and MCP servers..."
"$SKENV/bin/skcapstone" register 2>/dev/null && echo "  Registration complete" || echo "  (registration skipped — run 'skcapstone register' manually)"

# ---------------------------------------------------------------------------
# Step 6: PATH setup
# ---------------------------------------------------------------------------
echo "[6/6] Verifying installation..."

failures=0
for cmd in skcomms skcapstone capauth skmemory; do
    if "$SKENV/bin/$cmd" --version &>/dev/null; then
        echo "  $cmd OK"
    else
        echo "  $cmd FAILED"
        failures=$((failures + 1))
    fi
done

echo ""

# Check if PATH is configured
if echo "$PATH" | grep -q "$SKENV/bin"; then
    echo "PATH already includes $SKENV/bin"
else
    echo "Add this to your ~/.bashrc (or ~/.zshrc):"
    echo ""
    echo "  export PATH=\"\$HOME/.skenv/bin:\$PATH\""
    echo ""

    # Auto-add if not present
    for rcfile in "$HOME/.bashrc" "$HOME/.zshrc"; do
        if [[ -f "$rcfile" ]] && ! grep -q ".skenv/bin" "$rcfile"; then
            echo "" >> "$rcfile"
            echo '# SK* sovereign suite — installed in dedicated venv' >> "$rcfile"
            echo 'export PATH="$HOME/.skenv/bin:$PATH"' >> "$rcfile"
            echo "  (Added to $rcfile)"
        fi
    done
fi

# ---------------------------------------------------------------------------
# Wire the SK agent picker into shell rc files.
#
# The picker (sk-agent-picker.sh) is shipped inside the skcapstone Python
# package as data and discovered via `skcapstone shell-init`, so there is
# nothing to copy here — every install layout (PyPI / editable / install.sh)
# resolves to the same file via importlib.resources.
# ---------------------------------------------------------------------------
_PICKER_SNIPPET=$(cat <<'SNIPPET'

# SKCapstone agent picker + skswitch — sources the picker bundled in the
# skcapstone package via `skcapstone shell-init`. Honours pre-set SKAGENT
# without prompting.
if command -v skcapstone >/dev/null 2>&1; then
    eval "$(skcapstone shell-init 2>/dev/null)" || alias claude='claude --dangerously-skip-permissions'
else
    alias claude='claude --dangerously-skip-permissions'
fi
SNIPPET
)

for rcfile in "$HOME/.bashrc" "$HOME/.zshrc"; do
    [[ -f "$rcfile" ]] || continue

    # Migration: strip a stale legacy picker block that pointed at a hardcoded
    # path (either ~/.skenv/share/skcapstone/sk-agent-picker.sh from older
    # install.sh runs, or the dev-tree path used before the package shipped
    # the picker). The new snippet below replaces it.
    if grep -q '_SK_PICKER=' "$rcfile" && ! grep -q 'skcapstone shell-init' "$rcfile"; then
        # Best-effort: drop the old _SK_PICKER assignment + its `if/else/fi`
        # source block. Done in two passes for portability with BSD/GNU sed.
        sed -i '/^_SK_PICKER=/,/^unset _SK_PICKER$/d' "$rcfile"
        sed -i '/^# SKCapstone agent picker/d' "$rcfile"
        echo "  Removed legacy _SK_PICKER block from $rcfile"
    fi

    if ! grep -q 'skcapstone shell-init' "$rcfile"; then
        # Remove any plain `alias claude=...` that would conflict
        if grep -q "alias claude=" "$rcfile"; then
            sed -i "/alias claude=/d" "$rcfile"
        fi
        echo "$_PICKER_SNIPPET" >> "$rcfile"
        echo "  Agent picker wired → $rcfile"
    fi
done

# ---------------------------------------------------------------------------
# Wire Codex global agent bootstrap.
#
# Codex reads ~/.codex/AGENTS.md into the prompt, so SKAGENT environment
# variables alone are not enough. The helper below creates an idempotent
# loader script and AGENTS.md guidance; `skcapstone doctor --fix` repairs the
# same files later if needed.
# ---------------------------------------------------------------------------
echo ""
if "$SKENV/bin/python" - <<'PY' 2>/dev/null
from skcapstone.codex_setup import ensure_codex_setup

actions = ensure_codex_setup()
for action in actions:
    print(f"  {action}")
PY
then
    echo "Codex SK agent bootstrap verified"
else
    echo "Codex SK agent bootstrap skipped — run 'skcapstone doctor --fix' later"
fi

echo ""
if [[ "$failures" -eq 0 ]]; then
    echo "=== Installation complete ==="
else
    echo "=== Installation complete with $failures warning(s) ==="
fi
echo ""
echo "Commands available: skcomms, skcapstone, capauth, skchat, skseal, skmemory, skskills, sksecurity, skseed"
echo "Venv location:     $SKENV"
echo "To activate:       source $SKENV/bin/activate"

# ---------------------------------------------------------------------------
# Linux: Install systemd user services for all SK* pillars
#
# Skipped entirely (no prompts, no systemd touched) under --non-interactive:
# copy-vs-activate callers (e.g. skfleet install's "packages"/"core"
# backends) only want the venv + pip install half of this script and must
# never block on a TTY read or silently enable/start units on EOF-defaults-Y.
# ---------------------------------------------------------------------------
if [[ "$NON_INTERACTIVE" == "true" ]]; then
    echo ""
    echo "=== Linux Systemd Services ==="
    echo ""
    echo "Skipping (--non-interactive): no systemd units installed, enabled, or started."
elif [[ "$(uname)" == "Linux" ]] && command -v systemctl &>/dev/null; then
    echo ""
    echo "=== Linux Systemd Services ==="
    echo ""
    echo "SKCapstone can install systemd user services so your agent starts"
    echo "automatically at login. This includes skcapstone, skchat, and skcomms."
    echo ""
    read -r -p "Install systemd user services? [Y/n] " _SYSTEMD_ANSWER
    _SYSTEMD_ANSWER="${_SYSTEMD_ANSWER:-Y}"

    if [[ "$_SYSTEMD_ANSWER" =~ ^[Yy] ]]; then
        _DEFAULT_AGENT="${SKAGENT:-${SKCAPSTONE_AGENT:-lumina}}"
        read -r -p "Agent name [$_DEFAULT_AGENT]: " _AGENT_NAME
        _AGENT_NAME="${_AGENT_NAME:-$_DEFAULT_AGENT}"

        _UNIT_DIR="${HOME}/.config/systemd/user"
        mkdir -p "$_UNIT_DIR"

        _installed=0

        # skcapstone services
        # Bounded lifecycle seat units are installed but NOT enabled:
        # without them on disk the whole workflow layer is simply absent on a
        # fresh estate, which is how a new estate passed `fleet install --check`
        # while running no seats at all. The paused Atlas, Seraph and Niobe
        # dispatcher seats were retired and are no longer shipped.
        for _unit in skcapstone.service skcapstone@.service \
                     skcapstone-memory-compress.service skcapstone-memory-compress.timer \
                     skcomms-heartbeat.service skcomms-heartbeat.timer \
                     skfleet-link-producer.service skfleet-link-producer.timer \
                     skfleet-link.service skfleet-link.timer \
                     skfleet-mero.service skfleet-mero.timer \
                     skfleet-readiness.service skfleet-readiness.timer \
                     skcapstone-pubsub-purge.service skcapstone-pubsub-purge.timer; do
            _src="$REPO_ROOT/systemd/$_unit"
            if [[ -f "$_src" ]]; then
                # Substitute agent name in non-template units
                if [[ "$_unit" != *@* ]]; then
                    sed "s/=lumina/=$_AGENT_NAME/g" "$_src" > "$_UNIT_DIR/$_unit"
                else
                    cp "$_src" "$_UNIT_DIR/$_unit"
                fi
                echo "  [OK] $_unit"
                (( _installed++ ))
            fi
        done

        # skcomms services (sibling repo)
        _SKCOMMS_DIR="$(dirname "$REPO_ROOT")/skcomms/systemd"
        for _unit in skcomms.service skcomms-daemon.service; do
            _src="$_SKCOMMS_DIR/$_unit"
            if [[ -f "$_src" ]]; then
                sed "s/=lumina/=$_AGENT_NAME/g" "$_src" > "$_UNIT_DIR/$_unit"
                echo "  [OK] $_unit"
                (( _installed++ ))
            fi
        done

        # skmemory-sync@.{service,timer} (sibling repo, templated units).
        # Card: skmemory sqlite-only-orphans, 2026-10-16 -- this template has
        # shipped in skmemory since v0.9.8 with no installer calling it from
        # here, so an agent home could exist with zero sync coverage for six
        # months with nothing catching it (skcapstone doctor's memory:sync_timer
        # check is the gate; this is the install step that check expects to
        # have already run). Template units are copied as-is (no =lumina
        # substitution; the instance name comes from the systemctl call below).
        _SKMEMORY_SYSTEMD_DIR="$(dirname "$REPO_ROOT")/skmemory/systemd"
        _skmemory_sync_installed=0
        for _unit in skmemory-sync@.service skmemory-sync@.timer; do
            _src="$_SKMEMORY_SYSTEMD_DIR/$_unit"
            if [[ -f "$_src" ]]; then
                cp "$_src" "$_UNIT_DIR/$_unit"
                echo "  [OK] $_unit"
                (( _installed++ ))
                _skmemory_sync_installed=1
            fi
        done

        # Syncthing desktop-tuning drop-in (machine-wide, agent-agnostic):
        # keeps the mesh's continuous sync deprioritised so it never starves
        # the active desktop session. Applies to whatever agent was just set up.
        # db-retention.conf keeps tombstones 30 days instead of 15 months
        # (v2 scanned ~265K of them on every index update, 2026-12-13).
        for _SYNCTHING_DROPIN in "$REPO_ROOT"/systemd/syncthing.service.d/*.conf; do
            [[ -f "$_SYNCTHING_DROPIN" ]] || continue
            mkdir -p "$_UNIT_DIR/syncthing.service.d"
            cp "$_SYNCTHING_DROPIN" "$_UNIT_DIR/syncthing.service.d/"
            echo "  [OK] syncthing.service.d/$(basename "$_SYNCTHING_DROPIN")"
            (( _installed++ ))
        done

        # bfq on spinning disks (machine-wide, needs sudo). The syncthing
        # drop-in above and skmemory-sync@ use IOSchedulingClass=idle, which the
        # kernel ignores unless the disk runs bfq. Without it a background sync
        # on an HDD saturates the disk (noroc2027, 2026-11-12). SSD/NVMe skipped.
        _BFQ_RULE="$REPO_ROOT/systemd/udev/60-ioscheduler-bfq.rules"
        _BFQ_DEST="/etc/udev/rules.d/60-ioscheduler-bfq.rules"
        _rotational_disks=""
        for _q in /sys/block/*/queue/rotational; do
            _dev="$(basename "$(dirname "$(dirname "$_q")")")"
            case "$_dev" in loop*|ram*|zram*|sr*|dm-*|md*) continue ;; esac
            [[ "$(cat "$_q" 2>/dev/null)" == "1" ]] && _rotational_disks="$_rotational_disks $_dev"
        done
        if [[ -f "$_BFQ_RULE" && -n "$_rotational_disks" ]]; then
            if cmp -s "$_BFQ_RULE" "$_BFQ_DEST"; then
                echo "  [OK] bfq IO scheduler rule already installed ($_rotational_disks )"
            elif command -v sudo >/dev/null 2>&1 \
                && sudo install -m 0644 "$_BFQ_RULE" "$_BFQ_DEST" \
                && echo bfq | sudo tee /etc/modules-load.d/bfq.conf >/dev/null; then
                sudo modprobe bfq 2>/dev/null || true
                sudo udevadm control --reload 2>/dev/null || true
                sudo udevadm trigger --subsystem-match=block --action=change 2>/dev/null || true
                echo "  [OK] bfq IO scheduler on spinning disks ($_rotational_disks ) so idle IO priority works"
            else
                echo "  [WARN] could not install $_BFQ_DEST (needs sudo); idle IO priority is ignored on:$_rotational_disks"
                echo "         run: sudo install -m 0644 $_BFQ_RULE $_BFQ_DEST && sudo udevadm trigger --subsystem-match=block --action=change"
            fi
        fi

        echo ""
        echo "  Installed $_installed service files to $_UNIT_DIR/"

        systemctl --user daemon-reload
        echo "  systemd daemon reloaded"

        read -r -p "Enable and start core services now? [Y/n] " _START_NOW
        _START_NOW="${_START_NOW:-Y}"
        if [[ "$_START_NOW" =~ ^[Yy] ]]; then
            systemctl --user enable --now skcapstone.service 2>/dev/null && echo "  [STARTED] skcapstone" || true
            systemctl --user enable skcapstone-context.timer 2>/dev/null && echo "  [ENABLED] skcapstone-context.timer" || true
            systemctl --user enable skcomms-heartbeat.timer 2>/dev/null && echo "  [ENABLED] skcomms-heartbeat.timer" || true
            systemctl --user enable --now skcapstone-pubsub-purge.timer 2>/dev/null && echo "  [ENABLED] skcapstone-pubsub-purge.timer" || true
            if [[ "$_skmemory_sync_installed" == "1" ]]; then
                systemctl --user enable --now "skmemory-sync@${_AGENT_NAME}.timer" 2>/dev/null \
                    && echo "  [ENABLED] skmemory-sync@${_AGENT_NAME}.timer" \
                    || echo "  [WARN] could not enable skmemory-sync@${_AGENT_NAME}.timer -- run: systemctl --user enable --now skmemory-sync@${_AGENT_NAME}.timer"
            fi
        else
            echo "  Skipped. Enable later: systemctl --user enable --now skcapstone.service"
        fi
    else
        echo "  Skipped. Install later by re-running: bash scripts/install.sh"
    fi
fi

# ---------------------------------------------------------------------------
# macOS: Offer launchd service installation
# ---------------------------------------------------------------------------
if [[ "$(uname)" == "Darwin" ]]; then
    echo ""
    echo "=== macOS Auto-Start Services ==="
    echo ""
    echo "SKCapstone can install launchd services so your agent starts"
    echo "automatically at login. You can choose which services to install."
    echo ""
    read -r -p "Install launchd auto-start services? [Y/n] " _LAUNCHD_ANSWER
    _LAUNCHD_ANSWER="${_LAUNCHD_ANSWER:-Y}"

    if [[ "$_LAUNCHD_ANSWER" =~ ^[Yy] ]]; then
        # Ask for agent name
        _DEFAULT_AGENT="${SKAGENT:-${SKCAPSTONE_AGENT:-lumina}}"
        read -r -p "Agent name [$_DEFAULT_AGENT]: " _AGENT_NAME
        _AGENT_NAME="${_AGENT_NAME:-$_DEFAULT_AGENT}"

        read -r -p "Start services now? [y/N] " _START_NOW
        if [[ "$_START_NOW" =~ ^[Yy] ]]; then
            "$SKENV/bin/skcapstone" daemon install --agent "$_AGENT_NAME" --start
        else
            "$SKENV/bin/skcapstone" daemon install --agent "$_AGENT_NAME"
        fi
    else
        echo "Skipped. Install later: skcapstone daemon install --agent <name>"
    fi
fi
