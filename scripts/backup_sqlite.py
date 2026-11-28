"""Create and verify an online SQLite backup."""
import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile


def backup(source, destination):
    if not source.is_file() or destination.exists():
        raise ValueError("The source must exist and the backup path must be new")
    with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        scratch = Path(temporary.name)
    try:
        with (
            closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as live,
            closing(sqlite3.connect(scratch)) as copy,
        ):
            live.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Backup integrity check failed")
        os.link(scratch, destination)
    finally:
        scratch.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    backup(args.source, args.destination)
