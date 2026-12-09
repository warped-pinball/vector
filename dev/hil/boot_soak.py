#!/usr/bin/env python3
"""Reboot one board over and over and record every boot that crashes.

Run from the repo root on the bench host, with the bench venv on PATH:

    python dev/hil/boot_soak.py --target wpc --boots 100

This is for chasing an intermittent crash at boot, not for CI. It does not
flash: it soaks whatever is on the board. Each cycle sets a game config, like
the config matrix does, resets, and watches the console. A boot that crashes
is examined with bench.CRASH_PROBE and the board is reset again. One JSON
line per boot goes to --out, so a run that is interrupted keeps what it saw.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402
from config_matrix import source_configs  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, help="which board to soak, e.g. wpc")
    parser.add_argument("--boots", type=int, default=100)
    parser.add_argument("--configs", help="comma-separated configs to cycle through (default: all of the target's)")
    parser.add_argument("--same-config", action="store_true", help="never change the config; reboot into whatever is set")
    parser.add_argument("--settle", type=float, default=0, help="seconds to leave a booted board running before the next reset")
    parser.add_argument("--out", default="boot-soak.jsonl")
    args = parser.parse_args()

    bench.ensure_tools_on_path()
    board_map = bench.parse_board_map(os.environ.get("VECTOR_HIL_BOARD_MAP"))
    boards = bench.resolve_targets(bench.inventory(board_map), board_map)
    board = next((b for b in boards if b["target"] == args.target), None)
    if board is None:
        raise SystemExit(f"no {args.target} board on the bench")
    port = board["port"]
    names = [n.strip() for n in args.configs.split(",")] if args.configs else list(source_configs(args.target))

    crashes = 0
    connection = None
    with open(args.out, "a") as out:
        for boot in range(args.boots):
            config = None if args.same_config else names[boot % len(names)]
            record = {"boot": boot, "config": config, "at": time.strftime("%H:%M:%S")}
            try:
                if connection is None:
                    bench.reset_board_with_drain(port)
                else:
                    if config:
                        bench.set_game_config(connection, config)
                    try:
                        bench.repl_reset(connection)
                    finally:
                        connection.close()
                        connection = None
                started = time.monotonic()
                connection, _log = bench.wait_for_server(port, timeout=90)
                record.update(result="ok", seconds=round(time.monotonic() - started, 1))
                time.sleep(args.settle)
            except bench.BootCrash as crash:
                crashes += 1
                text = str(crash)
                record.update(result="crash", error=text.splitlines()[-3:], tail=crash.transcript[-12:], probe=bench.probe_crashed_board(port, text))
            except bench.CheckFailure as exc:
                record.update(result="failure", error=str(exc).splitlines()[:6])
                bench.drain_port(port)
            out.write(json.dumps(record) + "\n")
            out.flush()
            print(json.dumps(record) if record["result"] != "ok" else f"{boot:4} ok {record['seconds']}s {config}", flush=True)

    print(f"{crashes} crash(es) in {args.boots} boots")
    return 0


if __name__ == "__main__":
    sys.exit(main())
