# SKMemory hooks: manual sessions on, Pi and fleet agents off

**Rule (Chef, 2026-12-06):** "the SKMEMORY_HOOKS=off should only apply to pi and
fleet agent sessions etc - the other manual sessions should be captured so
should default to =on".

| Session | Hooks | skwhisper digest |
| --- | --- | --- |
| Manual Claude Code, Codex or OpenCode in a terminal | on (default) | yes |
| T3 Code threads (Claude or Codex) | on (default) | yes |
| Pi, any launch | off (skmemory default for the `pi` harness) | no (Pi transcripts are not a digest root) |
| Fleet agents: dispatcher, seats, lanes, builder, review, native Codex and Cursor lanes, herdr lane panes | off (launcher sets `SKMEMORY_HOOKS=off`) | no |
| Headless one-shots: `claude -p`, `codex exec`, auth probes | off where the caller sets it | no (`skip_headless_sessions`) |

`SKMEMORY_HOOKS=off` turns every hook off for that process and `SKMEMORY_HOOKS=on`
turns every hook on, Pi included. Unset, hooks are on for claude, codex, opencode
and generic, and off for pi (skmemory `hook_cli.DEFAULT_OFF_HARNESSES`). The
per-harness default lives in the hook, so it holds after any
`skmemory hooks install`.

The 2026-11-02 "goldfish" isolation also turned hooks off for every manual
session through the shared shell profile. That part is retired: shells no longer
export the switch, so manual sessions are captured.

## Fleet launch seams that set `SKMEMORY_HOOKS=off`

Fleet coding workers set the switch in the environment of the actual child
process, at every isolation boundary the launcher uses:

| Surface | Actual child | Isolation seam |
| --- | --- | --- |
| Rotation dispatcher and lifecycle-seat/review lanes, including the `claude` lane | Pi through `skfleet-worker-wrapper.py` | transient systemd service `--setenv` in `skfleet-rotate.py` |
| Destination builder | Pi | `/usr/bin/env -i` command built by `builder_dispatch.worker_command` |
| Destination review | Pi through `skfleet-worker-wrapper.py` | `/usr/bin/env -i` child built by `production_builder.launch_review` |
| Native Codex lane | `codex exec` | bwrap `--clearenv` in `native_codex.sandbox_command` |
| Cursor plan lane | `cursor-agent` | bwrap `--clearenv` in `production_cursor_sandbox.sandbox_command` |

`tests/fleet/test_launch_memory_isolation.py` asserts each of these.

## Where fleet transcripts land (why skwhisper never digests them)

skwhisper reads transcripts directly, so the hook switch does not reach it.

| Fleet child | Transcript location |
| --- | --- |
| Pi workers, lanes, herdr lane panes | `~/.pi/agent/sessions`: not a skwhisper root |
| Native Codex lane | `CODEX_HOME=/tmp/codex` tmpfs inside bwrap: gone when the sandbox exits |
| Cursor lane | `HOME=/tmp` inside bwrap |
| Headless probes (chiap01 `skgateway-claude-auth-sync` runs `claude -p ok` on chiap08) | `~/.claude/projects`, skipped because `entrypoint` is `sdk-cli` |

Per-agent skwhisper config (chiap08 jarvis):

```toml
[paths]
session_dirs = ["~/.claude/projects", "~/.codex/sessions"]
session_max_age_days = 3
skip_headless_sessions = true
# session_exclude_globs = ["*/some-fleet-worker-root/*"]  # for any new fleet path
```

## Node-local launchers (chiap08, outside this repo)

| Launcher | Status |
| --- | --- |
| `~/.local/bin/herdr-goldfish-shell` (herdr `terminal.default_shell`) | exports `SKMEMORY_HOOKS=off` for every new pane |
| `~/.local/bin/codex-incident-workbench` | `exec env SKMEMORY_HOOKS=off codex ...` |
| `~/lanes/review_queue.py` (`lane-kick.service`) | revives lanes with `env SKMEMORY_HOOKS=off pi` |
| `~/.sk-agent-env` (shared shell profile) | no longer exports the switch: manual shells capture |

## Known gaps

- An interactive `claude` or `codex` started by a fleet tool *without* the
  switch would be captured by hooks and digested by skwhisper; nothing in the
  transcript marks it as fleet. Every new fleet launcher must set
  `SKMEMORY_HOOKS=off`, and if it writes transcripts under `~/.claude/projects`
  or `~/.codex/sessions`, add its path to `session_exclude_globs`.
- Panes that existed before the herdr shell was switched (2026-11-02), such as
  the long-running Astra orchestrator, keep the environment they started with.
