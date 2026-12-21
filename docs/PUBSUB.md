# Pub/sub retention

The sovereign pub/sub bus (`src/skcapstone/pubsub.py`) is a directory tree, not a broker:

```
~/.skcapstone/pubsub/
├── subscriptions.json
├── topics/<topic>/msg-<id>.json   one file per message, with published_at and ttl_seconds
└── dead-letter/                   undeliverable messages, kept for inspection
```

Each message carries its own TTL (24 hours by default). Something has to delete messages
once that TTL has passed, on every host that has the tree, or files pile up without limit.
The pubsub directory is in `.stignore`, so this is local disk and inode load, not sync
traffic, but a large directory still hurts: one gateway host reached 4.3 million files in
`topics/skgateway.warn/` and a load of 290, and a sweep that opens every file is itself an
IO storm.

## Design: a cheap purge on a timer, independent of any daemon

Retention is `skcapstone pubsub purge` (`src/skcapstone/pubsub_retention.py`), run hourly
by the user timer `skcapstone-pubsub-purge.timer`.

Why a timer and not purge-on-publish or the daemon:

- **Not every publisher is Python.** skgateway writes `msg-*.json` files straight into
  `topics/skgateway.<level>/` from Node (`skgateway/src/integration.mjs`), so a hook in
  `PubSub.publish` never runs for the topic that grew largest. A timer purges whatever
  is on disk, whoever wrote it.
- **The daemon is not everywhere.** `PubSub.start_expiry_task` is an asyncio loop that only
  a long-running process could host, and gateway-only hosts run none. A oneshot unit needs
  nothing else to be running.
- **One place, bounded.** Purging inside every publish would put directory scans on the
  publisher's hot path. The timer does all of it in one low-priority job
  (`Nice=19`, `IOSchedulingClass=idle`) with a hard time budget.

How it stays cheap:

| Rule | Cost |
|---|---|
| A `msg-*.json` file older than the hard cap (`--max-age`, default 168 h = 7 days) by mtime is removed without being opened. No publisher in the tree uses a TTL above 24 h. | one `stat` per file |
| A younger file is opened and parsed to honour its own `published_at` + `ttl_seconds`, at most `--max-parse` (default 20,000) per run. Past that, younger files wait for the next run; the age cap keeps working. | bounded reads |
| An unreadable file inside the cap is removed once its mtime is older than the default 24 h TTL. | |
| `.msg-*.tmp` leftovers from an interrupted atomic write are removed after an hour. | |
| `dead-letter/` (and up to two levels of subdirectories) is cleared by mtime only, at the same hard cap. | one `stat` per file |
| The run stops after `--time-budget` seconds (CLI default 120; the unit passes 300 because it runs unattended at idle priority) and reports `complete: false`; the next run continues. Directories are streamed with `os.scandir`, never listed or sorted in memory. | bounded wall time |

A message file's mtime is its publish time: both writers write a temp file and rename it,
and Syncthing preserves mtimes. `PubSub.purge_expired()` uses the same function.

## Operating it

```bash
skcapstone pubsub purge --dry-run          # what would go, nothing removed
skcapstone pubsub purge --json             # machine-readable report
systemctl --user list-timers skcapstone-pubsub-purge.timer
journalctl --user -u skcapstone-pubsub-purge.service -n 20
```

The service has `ConditionPathIsDirectory=%h/.skcapstone/pubsub`, so on a host without the
tree it is skipped, not failed.

The unit assumes the default home, `~/.skcapstone`, like the other skcapstone user units.
On a host that sets `SKCAPSTONE_HOME` elsewhere, add a drop-in
(`systemctl --user edit skcapstone-pubsub-purge.service`) that overrides
`ConditionPathIsDirectory=`, `ReadWritePaths=` and `ExecStart=` with
`--home <that path>`; otherwise the unit is skipped there.

How the timer gets installed:

- `skcapstone daemon install` copies and enables it (it is in `ALL_UNITS` / `TIMER_UNITS`,
  `src/skcapstone/systemd.py`).
- `scripts/install.sh` copies it and enables it with the core services.
- The fleet profiles require it on `control` and `builder-standby` and allow it on
  `worker-gpu` (`scripts/fleet/gen-profile-manifests.py`), so the converge step after a
  rollout enables it there.

## Retiring the stopgap `sk-pubsub-purge` units

Before this shipped, two hosts got a hand-made stopgap: user units
`sk-pubsub-purge.{service,timer}` running
`find ~/.skcapstone/pubsub/topics -mindepth 2 -maxdepth 2 -type f -name 'msg-*.json' -mmin +2880 -delete`
daily. Remove them only after both of these are true on that host:

1. The released skcapstone with `skcapstone pubsub purge` is in `~/.skenv` and
   `skcapstone-pubsub-purge.timer` is enabled and has run once successfully.
2. The released skgateway that stops publishing routine classifications is running
   (on gateway hosts).

On each host, as the user that owns `~/.skcapstone`:

```bash
# 1. the replacement is in place and works
~/.skenv/bin/skcapstone pubsub purge --dry-run
systemctl --user enable --now skcapstone-pubsub-purge.timer
systemctl --user start skcapstone-pubsub-purge.service
systemctl --user status skcapstone-pubsub-purge.service --no-pager   # Result: success
systemctl --user list-timers skcapstone-pubsub-purge.timer --no-pager

# 2. remove the stopgap
systemctl --user disable --now sk-pubsub-purge.timer
systemctl --user stop sk-pubsub-purge.service 2>/dev/null || true
rm -f ~/.config/systemd/user/sk-pubsub-purge.service ~/.config/systemd/user/sk-pubsub-purge.timer
systemctl --user daemon-reload
systemctl --user reset-failed sk-pubsub-purge.service 2>/dev/null || true

# 3. confirm
systemctl --user list-timers --all | grep -E 'pubsub-purge'   # only skcapstone-pubsub-purge.timer
find ~/.skcapstone/pubsub/topics -name 'msg-*.json' | wc -l
```

If the stopgap units were installed somewhere other than `~/.config/systemd/user/`, find
them with `systemctl --user cat sk-pubsub-purge.service` (the first line names the file).
