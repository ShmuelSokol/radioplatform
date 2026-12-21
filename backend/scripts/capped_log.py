"""Copy stdin to a log file that is rotated by size, so it can never grow without bound.

    some-command 2>&1 | python scripts/capped_log.py logs/backend.log

The live file is rotated when it passes --max-bytes (default 100 MB) and the last
--backups copies (default 4) are kept as backend.log.1 ... backend.log.4, so the
whole set stays under about (backups + 1) x max-bytes = 500 MB.

Why: a local backend started with `> radio-backend.log` wrote 45 GB in 35 days and
filled the Mac's disk on 2026-12-21. Standard library only, so it runs from any venv.
"""

import argparse
import os
import sys


def rotate(path: str, backups: int) -> None:
    if backups <= 0:
        os.remove(path)
        return
    for i in range(backups - 1, 0, -1):
        src = f"{path}.{i}"
        if os.path.exists(src):
            os.replace(src, f"{path}.{i + 1}")
    os.replace(path, f"{path}.1")


def run(stream, path: str, max_bytes: int, backups: int) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    out = open(path, "ab", buffering=0)
    size = out.tell()
    for line in iter(stream.readline, b""):
        if size and size + len(line) > max_bytes:
            out.close()
            rotate(path, backups)
            out = open(path, "ab", buffering=0)
            size = 0
        out.write(line)
        size += len(line)
    out.close()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path")
    ap.add_argument("--max-bytes", type=int, default=100 * 1024 * 1024)
    ap.add_argument("--backups", type=int, default=4)
    args = ap.parse_args(argv)
    run(sys.stdin.buffer, args.path, args.max_bytes, args.backups)


if __name__ == "__main__":
    main()
