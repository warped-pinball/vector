#! /usr/bin/env python3

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from detect_boards import detect_board_type, list_pico_ports

REPL_RETRY_DELAY = 1
REPL_MAX_RETRIES = 5
BUILD_DIR_DEFAULT = "build"

# Nothing here should take minutes. mpremote has no timeout of its own, so a
# board that stops answering mid-step leaves it blocked on a USB read forever
# and the only thing that ever notices is whatever wraps this script. On the
# HIL bench that wrapper is a 900s timeout, and one wedged board spent the
# whole of it inside `fs cp`, ending the run with a half-flashed board that
# could not even report its chip id. Bound each step instead: a hung one fails
# in a couple of minutes and the caller gets to retry it.
STEP_TIMEOUT = 120  # a single exec-style step
COPY_TIMEOUT = 300  # the whole filesystem copy, which is genuinely slow
COPY_MAX_RETRIES = 3


def mpremote_cmd():
    """Prefer the mpremote executable, fall back to `python -m mpremote`."""
    return ["mpremote"] if shutil.which("mpremote") else [sys.executable, "-m", "mpremote"]


def run_step(argv, timeout=STEP_TIMEOUT, **kwargs):
    """Run one mpremote step under a timeout that actually fires.

    argv rather than a shell string, deliberately: with shell=True the timeout
    kills the shell and leaves mpremote behind still holding the port, which
    is how CI runs end with "Terminate orphan process: (mpremote)" and the
    next job finds the board busy.

    Returns the CompletedProcess, or None if the step timed out - callers
    treat that like any other failure, and may retry it.
    """
    try:
        return subprocess.run(argv, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        print(f"Timed out after {timeout}s: {' '.join(argv[:4])} ...")
        return None


def step_failed(result):
    """True for a step that timed out (None) or exited non-zero."""
    return result is None or result.returncode != 0


def autodetect_pico_port():
    """Auto-detect the Pico port. Returns the first port that actually responds
    as a Vector board, rather than just the first serial port mpremote sees
    (which may be an unrelated COM port). Exits on failure."""
    try:
        for port in list_pico_ports():
            if detect_board_type(port):
                return port
        print("Unable to detect Pico port using mpremote. Please specify the correct port manually.")
    except Exception as e:
        print(f"Error detecting Pico port: {e}")
    sys.exit(1)


def wipe_pico(pico_port):
    """Wipe the Pico filesystem."""
    print("Wiping Pico's filesystem...")
    mpython = "\n".join(
        [
            "import os",
            "def remove(path):",
            "    try:",
            "        os.remove(path)",
            "    except OSError:",
            "        for entry in os.listdir(path):",
            "            remove('/'.join((path, entry)))",
            "        os.rmdir(path)",
            "for entry in os.listdir('/'):",
            "    remove('/' + entry)",
        ]
    )
    result = run_step(mpremote_cmd() + ["connect", pico_port, "exec", mpython])
    if step_failed(result):
        # A flash interrupted mid-write can leave littlefs listing a file that
        # os.remove() then reports as ENOENT, so the wipe above can never
        # finish. The bench's Data East board sat in that state for days.
        # Everything on the filesystem is about to be replaced anyway, so
        # reformat it instead of giving up.
        print("Wipe failed; reformatting the Pico's filesystem instead...")
        result = run_step(mpremote_cmd() + ["connect", pico_port, "exec", REFORMAT_MPYTHON])
        if step_failed(result):
            print("Error wiping Pico's filesystem.")
            sys.exit(1)


# Reformat the internal flash filesystem in place. rp2.Flash() is the block
# device MicroPython mounts at / on both the RP2040 and RP2350 ports.
REFORMAT_MPYTHON = "\n".join(
    [
        "import os, rp2",
        "bdev = rp2.Flash()",
        "os.umount('/')",
        "os.VfsLfs2.mkfs(bdev, progsize=256)",
        "os.mount(os.VfsLfs2(bdev, progsize=256), '/')",
        "assert os.listdir('/') == []",
    ]
)


def copy_files_to_pico(build_dir, pico_port):
    """Copy from build_dir to Pico."""
    print("Copying files to Pico from:", build_dir)
    original_dir = os.getcwd()
    os.chdir(build_dir)
    try:
        # The longest step, and the one that actually hangs: a board that
        # stops draining its USB endpoint part way through a copy takes
        # mpremote down with it. Retrying re-copies from the top, which is
        # harmless - every file is overwritten anyway.
        argv = mpremote_cmd() + ["connect", pico_port, "fs", "cp", "-r", ".", ":"]
        for attempt in range(COPY_MAX_RETRIES):
            result = run_step(argv, timeout=COPY_TIMEOUT)
            if not step_failed(result):
                break
            print(f"Error copying files to Pico. Retrying... ({attempt + 1})")
            time.sleep(REPL_RETRY_DELAY)
        if step_failed(result):
            print(f"Error copying files to Pico after {COPY_MAX_RETRIES} attempts.")
            sys.exit(1)
    finally:
        os.chdir(original_dir)
    print("Sync complete.")


def restart_pico(pico_port):
    # Avoid shell quoting issues across platforms by using argv + shell=False.
    cmd = mpremote_cmd() + ["connect", pico_port, "exec", "--no-follow", "import machine; machine.reset()"]
    result = run_step(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    if step_failed(result):
        print("Error restarting the Pico.")
        if result is not None and result.stderr:
            print(result.stderr.strip())
        sys.exit(1)

    print("Pico restarted.")


def wipe_config_data(pico_port):
    print("Wiping config data on Pico...")
    script = "\n".join(["import SPI_DataStore as datastore", "datastore.blankAll()", "import Adjustments", "Adjustments.blank_all()"])
    argv = mpremote_cmd() + ["connect", pico_port, "exec", script]
    for attempt in range(3):
        time.sleep(REPL_RETRY_DELAY)
        result = run_step(argv)
        if not step_failed(result):
            break
        print(f"Error wiping config on Pico. Retrying... ({attempt + 1})")
    if step_failed(result):
        print("Error wiping config on Pico after 3 attempts.")
        sys.exit(1)


def apply_local_config_to_pico(pico_port, config_file="dev/config.json"):
    """Apply a local config file to the Pico's SPI_DataStore."""
    config_path = Path(config_file).resolve()
    if not config_path.exists():
        print("No local config file found at:", config_path)
        return

    print("Applying local configuration to Pico...")
    with open(config_path, "r") as cf:
        local_config = json.load(cf)
    config_script_lines = [
        "import SPI_DataStore as datastore",
        "config = datastore.read_record('configuration')",
    ]
    for key, value in local_config.items():
        config_script_lines.append(f"config['{key}'] = '{value}'")
    config_script_lines.append("datastore.write_record('configuration', config)")

    argv = mpremote_cmd() + ["connect", pico_port, "exec", ";".join(config_script_lines)]
    for attempt in range(3):
        time.sleep(REPL_RETRY_DELAY)
        result = run_step(argv)
        if not step_failed(result):
            print("Configuration updated successfully on Pico.")
            return
        print(f"Error applying configuration to Pico. Retrying... ({attempt + 1})")
    print("Error applying configuration to Pico after 3 attempts.")
    sys.exit(1)


def write_test_data(pico_port, test_data_file="dev/test_data.json"):
    """Write test data to the Pico."""
    test_data_file_path = Path(__file__).parent / "test_data.json"
    if not test_data_file_path.exists():
        print("Test data file not found.")
        return
    with open(test_data_file_path, "r") as f:
        test_data = json.load(f)

    test_data_script = "\n".join(
        # set player names
        [
            "import SPI_DataStore as datastore",
            "import ScoreTrack",
        ]
        + [f'datastore.write_record("names", {json.dumps(record)}, {index})' for index, record in enumerate(test_data["names"])]
        # set leaderboard data
        + [
            "from ScoreTrack import update_leaderboard, update_tournament",
        ]
        # add leaderboard and tournament data
        # + [f"update_leaderboard({json.dumps(record)})" for record in test_data["leaders"]]
        + [f'datastore.write_record("leaders", {json.dumps(record)}, {index})' for index, record in enumerate(test_data["leaders"])]
        + [f"update_tournament({json.dumps(record)})" for record in test_data["tournament"]]
        + [
            'extras = datastore.read_record("extras", 0)',
            f'extras["other"] = {test_data["settings"]["score_capture"]}',
            'datastore.write_record("extras", extras, 0)',
        ]
        # add individual player data
        + [f"ScoreTrack.update_individual_score({json.dumps(record)})" for record in test_data["individual"]]
    )

    argv = mpremote_cmd() + ["connect", pico_port, "exec", test_data_script]
    for attempt in range(3):
        time.sleep(REPL_RETRY_DELAY)
        result = run_step(argv)
        if not step_failed(result):
            break
        print(f"Error writing test data to Pico. Retrying... ({attempt + 1})")
    if step_failed(result):
        print("Error writing test data to Pico.")
        sys.exit(1)
    print("Test data written successfully to Pico.")


def main():
    # TODO hook up these arguments
    parser = argparse.ArgumentParser(description="Flash an already-built project directory to the Pico.")
    parser.add_argument(
        "build_dir",
        default=BUILD_DIR_DEFAULT,
        nargs="?",
        help="Path to the build directory.",
    )
    parser.add_argument("--env", default="dev", help="Deployment environment (dev, test, prod, etc.)")
    parser.add_argument(
        "--port",
        help="Specify the Pico port manually. If not provided, autodetect is attempted.",
    )
    parser.add_argument("--wipe", action="store_true", help="Wipe Pico filesystem before copying files.")
    parser.add_argument(
        "--write-config",
        nargs="?",
        const="__DEFAULT__",
        metavar="PATH",
        help=(
            "Wipe config on Pico and write configuration from PATH. "
            "If provided with no PATH, uses the default config for the selected build_dir (dev/config.json, or dev/config_sys11.json/dev/config_wpc.json if present)."
        ),
    )
    parser.add_argument(
        "--test-data",
        action="store_true",
        help="Write test data from test_data.json to Pico.",
    )
    parser.add_argument("--restart", action="store_true", help="Restart Pico after flashing.")
    args = parser.parse_args()

    pico_port = args.port if args.port else autodetect_pico_port()
    print("PICO PORT      ----------------->>> ", pico_port)

    wipe_pico(pico_port)

    copy_files_to_pico(args.build_dir, pico_port)

    if args.write_config is not None:
        if args.write_config == "__DEFAULT__":
            # Optionally sync a specific config file for that OS if it exists, else default to dev/config.json.
            config_file = "dev/config.json"
            if args.build_dir == "build/sys11" and os.path.isfile("dev/config_sys11.json"):
                config_file = "dev/config_sys11.json"
            elif args.build_dir == "build/wpc" and os.path.isfile("dev/config_wpc.json"):
                config_file = "dev/config_wpc.json"
            elif args.build_dir == "build/em" and os.path.isfile("dev/config_em.json"):
                config_file = "dev/config_em.json"
        else:
            config_file = args.write_config

        if not os.path.isfile(config_file):
            print("Config file not found:", config_file)
            sys.exit(1)

        wipe_config_data(pico_port)
        apply_local_config_to_pico(pico_port, config_file=config_file)

    if args.test_data:
        write_test_data(pico_port)

    restart_pico(pico_port)


if __name__ == "__main__":
    main()
