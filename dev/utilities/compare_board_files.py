#!/usr/bin/env python3
"""Compare the files on a board against an update file.

The admin page's Download logs file has a "Files" section: every file on the
board with its size and CRC-32. This works out the same for every file in an
update file and lines the two up:

    python dev/utilities/compare_board_files.py update.json Game_log_2026-12-03.txt

and prints the files that differ, the ones the update has and the board does
not, and the ones only the board has (settings and the like are expected there).
Exits 1 when any file differs or is missing.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import zlib
from pathlib import Path


def read_update(path: Path) -> dict[str, dict]:
    """{path: {"checksum", "bytes", "execute"}} for every file line in an update file."""
    files = {}
    decoder = json.JSONDecoder()
    lines = path.read_text(encoding="utf-8").splitlines()
    # first line is the release metadata, the last is the signature
    for line in lines[1:]:
        brace = line.find("{")
        if brace <= 0:
            continue
        meta, end = decoder.raw_decode(line, brace)
        if "checksum" not in meta:
            continue
        content = base64.b64decode(line[end:])
        files[line[:brace].lstrip("/")] = {
            "checksum": f"{zlib.crc32(content):08x}",
            "bytes": len(content),
            "execute": bool(meta.get("execute")),
        }
    return files


def read_board(path: Path) -> dict[str, tuple[int, str] | None]:
    """{path: (bytes, crc32)} from a log download's Files section; None for an unreadable file."""
    files: dict[str, tuple[int, str] | None] = {}
    in_section = False
    seen = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("== "):
            in_section = line.strip() == "== Files =="
            seen = seen or in_section
            continue
        if not in_section or not line.strip() or line.endswith(" files"):
            continue
        name, _, rest = line.partition(" ")
        parts = rest.split()
        if len(parts) == 2 and parts[0].isdigit() and len(parts[1]) == 4:
            raise SystemExit(f"{path} lists CRC16 checksums: it was downloaded from older firmware, which this tool no longer reads")
        if len(parts) == 2 and parts[0].isdigit():
            files[name] = (int(parts[0]), parts[1].lower())
        else:
            files[name] = None
    if not seen:
        raise SystemExit(f"{path} has no Files section; it was downloaded from firmware older than 2.0.9")
    return files


def compare(update: dict[str, dict], board: dict[str, tuple[int, str] | None]) -> dict[str, list[str]]:
    result = {"differs": [], "missing": [], "only_on_board": [], "matches": []}
    for name, meta in sorted(update.items()):
        if meta["execute"]:
            # run once during the update and then deleted
            continue
        if name not in board:
            result["missing"].append(name)
            continue
        found = board[name]
        if found is None:
            result["differs"].append(f"{name}: unreadable on the board")
        elif found[1] != meta["checksum"] or (meta["bytes"] is not None and found[0] != meta["bytes"]):
            result["differs"].append(f"{name}: board {found[0]} bytes {found[1]}, update {meta['bytes']} bytes {meta['checksum']}")
        else:
            result["matches"].append(name)
    result["only_on_board"] = sorted(name for name in board if name not in update)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("update", type=Path, help="update file (.json) the board should match")
    parser.add_argument("log", type=Path, help="the board's Download logs file")
    args = parser.parse_args(argv)

    result = compare(read_update(args.update), read_board(args.log))
    print(f"{len(result['matches'])} files match")
    for title, key in (("Differ", "differs"), ("In the update, not on the board", "missing"), ("Only on the board", "only_on_board")):
        if result[key]:
            print(f"\n{title} ({len(result[key])}):")
            for line in result[key]:
                print(f"  {line}")
    return 1 if result["differs"] or result["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
