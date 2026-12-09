"""
Copies a profile's stats.db from this PC to the Raspberry Pi that shows the dashboard.

The bot runs on the PC and writes stats.db there. A network share would not do: SQLite's
locking is not reliable over network file systems. So this takes a consistent snapshot
with SQLite's backup API (safe while the bot is writing), copies it over SSH and swaps it
in on the Pi in one step, so the dashboard never sees a half-copied file.

    python pi/push_stats.py testing                 # copy once
    python pi/push_stats.py testing --every 30      # keep copying every 30 s while it changes

It uses the `ssh` and `scp` commands with key login (no password prompt).
Run it with pythonw.exe to keep it out of sight, for example from a Task Scheduler task.
"""

import argparse
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE_PATH = Path(__file__).resolve().parent.parent

# Keeps ssh/scp from opening console windows when this runs under pythonw.exe.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def last_change(database: Path) -> float:
    """Newest modification time of the database and its write-ahead log."""
    times = [path.stat().st_mtime for path in (database, Path(f"{database}-wal")) if path.exists()]
    return max(times, default=0.0)


def push(database: Path, target: str, remote_path: str) -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        snapshot = Path(temp_dir) / "stats.db"
        source = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True, timeout=10)
        destination = sqlite3.connect(snapshot)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()

        options = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
        run(["scp", "-q", *options, str(snapshot), f"{target}:{remote_path}.upload"])
        run(["ssh", *options, target, f"mv -f '{remote_path}.upload' '{remote_path}'"])


def run(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True, creationflags=NO_WINDOW)
    if result.returncode != 0:
        raise RuntimeError(f"{command[0]} failed: {result.stderr.strip()}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Copy a profile's stats.db to the dashboard Pi.")
    parser.add_argument("profile", help="Name of the profile (a directory in `profiles/`).")
    parser.add_argument("--target", default="dst@192.168.1.17", help="SSH login of the Pi.")
    parser.add_argument("--remote-dir", default="pokebot-gen2", help="Bot folder on the Pi, relative to the home folder.")
    parser.add_argument("--database", help="Path to the stats.db to copy, in place of the profile's own one.")
    parser.add_argument("--every", type=float, help="Keep running, and check for changes every this many seconds.")
    parser.add_argument("--log", help="Append messages to this file (useful under pythonw.exe).")
    args = parser.parse_args()

    if args.log:
        sys.stdout = sys.stderr = open(args.log, "a", encoding="utf-8", buffering=1)

    database = Path(args.database) if args.database else BASE_PATH / "profiles" / args.profile / "stats.db"
    remote_path = f"{args.remote_dir}/profiles/{args.profile}/stats.db"
    pushed_change = None
    while True:
        try:
            if database.is_file() and last_change(database) != pushed_change:
                change = last_change(database)
                push(database, args.target, remote_path)
                pushed_change = change
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} copied {database} to {args.target}:{remote_path}")
            elif not database.is_file():
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} there is no {database} yet")
        except Exception as error:
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {error}")
            if args.every is None:
                sys.exit(1)
        if args.every is None:
            return
        time.sleep(args.every)


if __name__ == "__main__":
    main()
