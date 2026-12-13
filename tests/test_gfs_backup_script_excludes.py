"""The GFS shell script must not re-archive data that is already a backup or
is a throwaway checkout (2026-12-13: these two trees were ~1.2G of every
1.2G-compressed nightly archive on noroc2027)."""

import os
import subprocess
import tarfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "skcapstone-gfs-backup.sh"


def _touch(p: Path, text: str = "x") -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_archive_skips_snapshots_and_skcode_worktrees(tmp_path):
    home = tmp_path
    sk = home / ".skcapstone"
    _touch(sk / "coordination" / "board.json")
    _touch(sk / "skcode" / "activity" / "noroc2027" / "events.jsonl")
    _touch(sk / "snapshots" / "coordination" / "coordination-20261213T000000Z.tar.zst")
    _touch(sk / "skcode" / "worktrees" / "sandbox-1" / "README.md")

    env = {**os.environ, "HOME": str(home)}
    subprocess.run(["bash", str(SCRIPT)], env=env, check=True, timeout=120)

    archives = sorted((sk / "backups" / "gfs" / "daily").glob("*.tar.gz"))
    assert len(archives) == 1
    with tarfile.open(archives[0]) as tf:
        names = tf.getnames()

    assert ".skcapstone/coordination/board.json" in names
    assert ".skcapstone/skcode/activity/noroc2027/events.jsonl" in names
    assert not any(n.startswith(".skcapstone/snapshots") for n in names)
    assert not any(n.startswith(".skcapstone/skcode/worktrees") for n in names)
