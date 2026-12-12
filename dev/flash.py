#! /usr/bin/env python3

import argparse
import hashlib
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


# --------------------------------------------------------------------------
# checksums: flash only what differs, and prove what landed
# --------------------------------------------------------------------------
#
# The board is asked for a SHA-256 of every file it holds, and that is
# compared with the build. Two things come out of it. A flash only has to
# copy the files that differ and remove the ones that should not be there,
# which for a board already on nearly the same build is a few files instead
# of a few hundred. And after any copy, the same comparison is the proof that
# what is on the board is what was built: a file that did not land whole is
# copied again, and a flash that cannot be made to match fails.

MANIFEST_MPYTHON = "\n".join(
    [
        "import os, hashlib, binascii",
        "def walk(d):",
        "    for e in os.ilistdir(d):",
        "        p = d.rstrip('/') + '/' + e[0]",
        "        if e[1] & 0x4000:",
        "            print('D', p)",
        "            walk(p)",
        "        else:",
        "            h = hashlib.sha256()",
        "            with open(p, 'rb') as f:",
        "                while True:",
        "                    b = f.read(1024)",
        "                    if not b:",
        "                        break",
        "                    h.update(b)",
        "            print('F', binascii.hexlify(h.digest()).decode(), p)",
        "walk('/')",
        "print('END')",
    ]
)

# Past this share of the build needing a copy, wiping and copying the lot is
# quicker and simpler than picking files.
INCREMENTAL_LIMIT = 0.5
VERIFY_ROUNDS = 3


def local_manifest(build_dir):
    """{"/path/on/board": sha256 hex} for every file in the build."""
    root = Path(build_dir)
    return {"/" + path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(root.rglob("*")) if path.is_file()}


def parse_manifest(output):
    """(files, dirs) from MANIFEST_MPYTHON's output, or None if it is cut short."""
    files, dirs = {}, set()
    complete = False
    for line in output.splitlines():
        kind, _, rest = line.strip().partition(" ")
        if kind == "F":
            digest, _, path = rest.partition(" ")
            files[path] = digest
        elif kind == "D":
            dirs.add(rest)
        elif kind == "END":
            complete = True
    return (files, dirs) if complete else None


def board_manifest(pico_port):
    """What is on the board, or None when it will not say (a corrupt
    filesystem, a board that stopped answering)."""
    result = run_step(mpremote_cmd() + ["connect", pico_port, "exec", MANIFEST_MPYTHON], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if step_failed(result):
        return None
    return parse_manifest(result.stdout)


def plan_sync(wanted, on_board):
    """(to_copy, to_delete, dirs_to_remove) to turn the board into the build."""
    files, dirs = on_board
    to_copy = sorted(path for path, digest in wanted.items() if files.get(path) != digest)
    to_delete = sorted(path for path in files if path not in wanted)
    wanted_dirs = {str(parent) for path in wanted for parent in Path(path).parents}
    # Deepest first, so a directory is empty by the time it is removed.
    dirs_to_remove = sorted((d for d in dirs if d not in wanted_dirs), key=lambda d: -d.count("/"))
    return to_copy, to_delete, dirs_to_remove


def copy_selected(build_dir, pico_port, paths, deletes=(), rmdirs=()):
    """Copy just `paths` (board paths) from the build, after removing what
    should not be on the board. Returns False if a step failed."""
    wanted_dirs = sorted({str(parent) for path in paths for parent in Path(path).parents if str(parent) != "/"}, key=lambda d: d.count("/"))
    tidy = "\n".join(
        [
            "import os",
            f"for p in {list(deletes)!r}:",
            "    os.remove(p)",
            f"for p in {list(rmdirs)!r}:",
            "    try:",
            "        os.rmdir(p)",
            "    except OSError:",
            "        pass",
            f"for p in {wanted_dirs!r}:",
            "    try:",
            "        os.mkdir(p)",
            "    except OSError:",
            "        pass",
        ]
    )
    if deletes or rmdirs or wanted_dirs:
        if step_failed(run_step(mpremote_cmd() + ["connect", pico_port, "exec", tidy])):
            return False

    by_dir = {}
    for path in paths:
        by_dir.setdefault(str(Path(path).parent), []).append(path)
    for directory, members in by_dir.items():
        # One mpremote per directory: `cp a b c :dir/` is one connection.
        sources = [str(Path(build_dir) / member.lstrip("/")) for member in members]
        argv = mpremote_cmd() + ["connect", pico_port, "fs", "cp", *sources, ":" + directory.rstrip("/") + "/"]
        if step_failed(run_step(argv, timeout=COPY_TIMEOUT)):
            return False
    return True


def sync_files_to_pico(build_dir, pico_port):
    """Make the board's filesystem match the build, and prove it (--incremental).

    Copies only what differs when the board is already close to the build.
    Falls back to the default wipe and full copy when it is not, or when the
    board cannot list its files. Either way it ends by comparing every
    file's checksum, copying again whatever does not match.
    """
    wanted = local_manifest(build_dir)
    # A board that is still coming back from a reset cannot be reached for a
    # few seconds, and that is not a reason to wipe it: ask again first.
    for attempt in range(REPL_MAX_RETRIES):
        on_board = board_manifest(pico_port)
        if on_board is not None:
            break
        print(f"Could not read the board's files. Retrying... ({attempt + 1})")
        time.sleep(REPL_RETRY_DELAY * 3)

    full = on_board is None
    if not full:
        to_copy, to_delete, dirs_to_remove = plan_sync(wanted, on_board)
        full = len(to_copy) > len(wanted) * INCREMENTAL_LIMIT
    if full:
        wipe_pico(pico_port)
        copy_files_to_pico(build_dir, pico_port)
        copied = len(wanted)
    else:
        print(f"{len(wanted) - len(to_copy)} of {len(wanted)} files already match; copying {len(to_copy)}, removing {len(to_delete)}.")
        if (to_copy or to_delete or dirs_to_remove) and not copy_selected(build_dir, pico_port, to_copy, to_delete, dirs_to_remove):
            print("Error copying the changed files; they are checked and retried below.")
        copied = len(to_copy)

    for attempt in range(VERIFY_ROUNDS):
        on_board = board_manifest(pico_port)
        if on_board is None:
            print("Could not read the board's files back to verify them.")
            time.sleep(REPL_RETRY_DELAY)
            continue
        to_copy, to_delete, dirs_to_remove = plan_sync(wanted, on_board)
        if not to_copy and not to_delete:
            print(f"Verified: all {len(wanted)} files on the board match the build ({copied} copied).")
            return
        print(f"After copying, {len(to_copy)} file(s) do not match the build and {len(to_delete)} should not be there: {', '.join((to_copy + to_delete)[:10])}. Fixing ({attempt + 1})...")
        copy_selected(build_dir, pico_port, to_copy, to_delete, dirs_to_remove)

    print(f"Error: the board's files still do not match the build after {VERIFY_ROUNDS} attempts.")
    sys.exit(1)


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
        "--incremental",
        action="store_true",
        help="Compare a checksum of every file on the Pico with the build, copy only the files that differ, and verify the result. Without this the Pico is wiped and every file copied, as always.",
    )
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

    if args.incremental:
        sync_files_to_pico(args.build_dir, pico_port)
    else:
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
