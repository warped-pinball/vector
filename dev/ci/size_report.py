#!/usr/bin/env python3
"""How much flash and RAM a change costs, per board.

    python dev/ci/size_report.py build --src . --out /tmp/head
    python dev/ci/size_report.py build --src ../main --out /tmp/base
    python dev/ci/size_report.py report --head /tmp/head --base /tmp/base --markdown report.md

`build` builds every target and its update file exactly as a release does.
`report` works out, for every target on every Pico it supports:

  * what the firmware takes on the board's flash. The files are written into
    a littlefs image with MicroPython's settings (4 KB blocks, files up to 512
    bytes stored inline in their directory) and the used blocks are counted,
    so block rounding and directory overhead are in the number.
  * whether the board can still update itself. Vector downloads the whole
    update file next to the installed firmware and then rewrites every file
    from it, so both have to fit at once. The update is replayed step by step
    in the image, the way src/common/update.py does it, at smaller and smaller
    flash sizes, to find how much room is left before an update would fail.

RAM cannot be estimated off the board. It is measured on the HIL bench
(dev/hil/flash_and_check.py writes it down) and `bench-report` renders that.

The flash sizes in boards.json were read from the bench boards, and the image
was checked against them: the same files written to a littlefs in RAM on a
Pico W and a Pico 2 W took the blocks the image says, with two differences
that are allowed for below (SPLIT_ALLOWANCE, STATVFS_BLOCKS_PER_DIR).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLOCK = 4096

# A release update is signed and a PR build is not. The signature is 344
# base64 characters where an unsigned file says NOT_ENCRYPTED.
SIGNATURE_EXTRA_BYTES = 344 - len("NOT_ENCRYPTED")

# The board's littlefs splits a directory that is filling up a little sooner
# than the one used here. With the firmware's 50 or so files in the root that
# was 2 to 4 blocks more on every bench board, so the larger is assumed.
SPLIT_ALLOWANCE = 4

# os.statvfs on the board counts every directory's two blocks twice, so a
# board reports this much more in use, per directory, than it really uses.
# (A 34 block filesystem reported 38 blocks used.) Only matters when the
# board's own number is compared with the estimate.
STATVFS_BLOCKS_PER_DIR = 2

MARKER = "<!-- vector-size-report -->"


def load_boards() -> dict:
    return json.loads((HERE / "boards.json").read_text())


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------


def targets_of(src: Path) -> list[dict]:
    """The full (not tiny) targets a source tree builds, with the Picos each supports."""
    targets = json.loads((src / "dev" / "ci" / "targets.json").read_text())
    code = "import json, sys; sys.path.insert(0, 'dev'); import build_update; print(json.dumps({k: sorted({c['pico'] for c in v}) for k, v in build_update.compatible_configurations.items()}))"
    picos = json.loads(subprocess.run([sys.executable, "-c", code], cwd=src, check=True, capture_output=True, text=True).stdout)
    return [{"id": t["id"], "label": t["label"], "picos": picos.get(t["id"], [])} for t in targets if not t.get("tiny")]


def build(src: Path, out: Path) -> None:
    """Build every target of `src` with its own build scripts, into `out`."""
    out.mkdir(parents=True, exist_ok=True)
    targets = targets_of(src)
    for target in targets:
        name = target["id"]
        build_dir = out / name
        subprocess.run([sys.executable, "dev/build.py", "--build-dir", str(build_dir), "--target_hardware", name], cwd=src, check=True, stdout=subprocess.DEVNULL)
        # The update keeps one name on both sides of a comparison, whatever its format.
        command = [sys.executable, "dev/build_update.py", "--build-dir", str(build_dir), "--output", str(out / f"{name}.update.json"), "--version", "0.0.0", "--target_hardware", name]
        if "--bridge-output" in (src / "dev" / "build_update.py").read_text():
            command += ["--bridge-output", str(out / f"{name}.bridge.json"), "--url", f"http://software.warpedpinball.com/vector/{name}/updates/0.0.0/update.bin"]
        subprocess.run(command, cwd=src, check=True)
        print(f"built {name}")
    (out / "targets.json").write_text(json.dumps(targets))


# --------------------------------------------------------------------------
# the board's filesystem
# --------------------------------------------------------------------------


def new_fs(blocks: int):
    """An empty littlefs image set up the way MicroPython's rp2 port mounts one."""
    from littlefs import LittleFS

    return LittleFS(block_size=BLOCK, block_count=blocks, read_size=32, prog_size=256, cache_size=1024, lookahead_size=32, inline_max=512)


def build_files(build_dir: Path) -> dict[str, bytes]:
    return {"/" + p.relative_to(build_dir).as_posix(): p.read_bytes() for p in sorted(build_dir.rglob("*")) if p.is_file()}


def install(fs, files: dict[str, bytes]) -> None:
    for path, content in files.items():
        fs.makedirs(os.path.dirname(path), exist_ok=True)
        with fs.open(path, "wb") as handle:
            handle.write(content)


def installed_blocks(files: dict[str, bytes]) -> int:
    fs = new_fs(4096)
    install(fs, files)
    return fs.used_block_count + SPLIT_ALLOWANCE


def directories(files: dict[str, bytes]) -> int:
    return len({path.rsplit("/", 1)[0] for path in files} - {""})


def file_blocks(size: int) -> int:
    """Blocks one file takes: none when it is stored inline in its directory."""
    return 0 if size <= 512 else -(-size // BLOCK)


class UpdateFailed(Exception):
    pass


def unpack(update: bytes) -> dict[str, bytes] | None:
    """The files in an update, in the order the board writes them, or None for the old format."""
    import zlib

    header, _, rest = update.partition(b"\n")
    try:
        if json.loads(header).get("update_file_format") != "2.0":
            return None
    except ValueError:
        return None
    stream = zlib.decompressobj().decompress(rest)
    names, _, stream = stream.partition(b"\n\n")
    files = {}
    for name in names.decode().split("\n"):
        size, _, stream = stream.partition(b"\n")
        files[name], stream = stream[: int(size)], stream[int(size) :]
    return files


def replay_update(blocks: int, old: dict[str, bytes], new: dict[str, bytes], update: bytes, bridge: bytes | None = None) -> dict:
    """Run one update on a flash of `blocks` blocks, as src/common/update.py does.

    Returns the free blocks right after the download and the fewest free
    blocks at any later moment. Raises UpdateFailed when the flash fills up or
    a file comes out different from the build.

    The board downloads the update next to the installed firmware, removes
    the files the new version does not have, then replaces the rest one at a
    time straight from the compressed update, and deletes the update last.

    With `bridge`, the board is on the old updater: it holds the bridge file
    and the new updater it carried as well, and the update itself is
    /update.bin.
    """
    from littlefs.errors import LittleFSError

    files = unpack(update)
    if files is None:
        return replay_old_update(blocks, old, new, update)

    blocks -= SPLIT_ALLOWANCE
    if blocks < 4:
        raise UpdateFailed("the flash is too small")
    fs = new_fs(blocks)

    def write(path, content):
        with fs.open(path, "wb") as handle:
            for start in range(0, len(content), 512):
                handle.write(content[start : start + 512])

    try:
        install(fs, old)
        kept = ["/update.json"]
        if bridge:
            write("/update.json", bridge)
            write("/update_v2.mpy", new["/update.mpy"])
            kept.append("/update.bin")
        write(kept[-1], update)
        after_download = peak = fs.used_block_count

        for root, _dirs, names in list(fs.walk("/")):
            for name in names:
                extra = root.rstrip("/") + "/" + name
                if extra not in files and extra not in kept:
                    fs.remove(extra)
        for path, content in files.items():
            fs.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                fs.remove(path)
            except (LittleFSError, OSError):
                pass
            write(path, content)
            peak = max(peak, fs.used_block_count)
        for path in kept:
            fs.remove(path)

        for path, content in new.items():
            with fs.open(path, "rb") as handle:
                if handle.read() != content:
                    raise UpdateFailed(f"{path} was written wrong")
    except (LittleFSError, OSError) as exc:
        raise UpdateFailed(f"the flash filled up ({exc})")
    return {"free_after_download": blocks - after_download, "lowest_free": blocks - peak}


def replay_old_update(blocks: int, old: dict[str, bytes], new: dict[str, bytes], update: bytes) -> dict:
    """replay_update for the format before 2.0 (base64 lines), which the base of a comparison may still build.

    Delete this once main builds the new format.

    Returns the free blocks right after the download and the fewest free
    blocks at any later moment. Raises UpdateFailed when the flash fills up or
    a file comes out different from the build.

    remove_extra_files.py deletes every file that is not part of the new
    build, and that includes update.json itself while it is still being read.
    littlefs then counts its blocks as free and hands them out again once the
    rest are used, which is how an update on a nearly full flash goes wrong:
    the board reads its update back as garbage. The replay does the same, and
    counts those blocks as still in use until the last line has been read.
    """
    from littlefs.errors import LittleFSError

    blocks -= SPLIT_ALLOWANCE
    if blocks < 4:
        raise UpdateFailed("the flash is too small")
    fs = new_fs(blocks)
    try:
        install(fs, old)
        with fs.open("/update.json", "wb") as handle:
            for start in range(0, len(update), 512):
                handle.write(update[start : start + 512])
        after_download = fs.used_block_count
        update_blocks = file_blocks(len(update))
        peak = after_download
        update_removed = False

        source = fs.open("/update.json", "rb")
        source.readline()  # metadata
        lines = update.count(b"\n") - 2  # every line but the metadata and the signature
        for _ in range(lines):
            line = b""
            while True:
                chunk = source.readline(200)
                line += chunk
                if not chunk or chunk.endswith(b"\n"):
                    break
            try:
                text = line.decode()
                path, rest = text.split("{", 1)
                meta, payload = rest.split("}", 1)
                meta = json.loads("{" + meta + "}")
                payload = payload.strip()
                chunks = [base64.b64decode(payload[start : start + 200], validate=True) for start in range(0, len(payload), 200)]
            except ValueError:
                raise UpdateFailed("the update file was overwritten while the board was still reading it")
            if not path.startswith("/"):
                path = "/" + path

            fs.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                fs.remove(path)
            except (LittleFSError, OSError):
                pass
            with fs.open(path, "wb") as handle:
                for chunk in chunks:
                    handle.write(chunk)
            peak = max(peak, fs.used_block_count + (update_blocks if update_removed else 0))

            if meta.get("execute"):
                if path == "/remove_extra_files.py":
                    for root, _dirs, names in list(fs.walk("/")):
                        for name in names:
                            extra = root.rstrip("/") + "/" + name
                            if extra not in new:
                                fs.remove(extra)
                                update_removed = update_removed or extra == "/update.json"
                elif path == "/remove_update_file.py":
                    try:
                        fs.remove("/update.json")
                    except (LittleFSError, OSError):
                        pass
                try:
                    fs.remove(path)
                except (LittleFSError, OSError):
                    pass
        source.close()

        for path, content in new.items():
            with fs.open(path, "rb") as handle:
                if handle.read() != content:
                    raise UpdateFailed(f"{path} was written wrong")
    except (LittleFSError, OSError) as exc:
        raise UpdateFailed(f"the flash filled up ({exc})")
    return {"free_after_download": blocks - after_download, "lowest_free": blocks - peak}


def smallest_flash(old: dict[str, bytes], new: dict[str, bytes], update: bytes, top: int, bridge: bytes | None = None) -> int:
    """The fewest blocks of flash this update still works on, searched below `top`."""

    def works(blocks):
        try:
            replay_update(blocks, old, new, update, bridge)
            return True
        except UpdateFailed:
            return False

    if not works(top):
        return top + 1
    low, high = 2, top  # high always works
    while high - low > 1:
        middle = (low + high) // 2
        if works(middle):
            high = middle
        else:
            low = middle
    return high


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

CATEGORIES = ("code", "web pages", "game configs", "other")


def category(path: str) -> str:
    if path.startswith("/web/"):
        return "web pages"
    if path.startswith("/config/"):
        return "game configs"
    if path.endswith((".mpy", ".py")):
        return "code"
    return "other"


def load_side(directory: Path | None) -> dict:
    """{target id: {"label", "picos", "files", "update"}} for one built tree."""
    if directory is None or not (directory / "targets.json").exists():
        return {}
    side = {}
    for target in json.loads((directory / "targets.json").read_text()):
        update = (directory / f"{target['id']}.update.json").read_bytes()
        bridge = directory / f"{target['id']}.bridge.json"
        side[target["id"]] = {
            **target,
            "files": build_files(directory / target["id"]),
            "update": update + b" " * SIGNATURE_EXTRA_BYTES,
            "bridge": bridge.read_bytes() + b" " * SIGNATURE_EXTRA_BYTES if bridge.exists() else None,
        }
    return side


def measure_target(head: dict, base: dict | None, boards: dict) -> dict:
    """Every number the report shows for one target."""
    files = head["files"]
    result = {
        "label": head["label"],
        "files": len(files),
        "bytes": sum(len(c) for c in files.values()),
        "blocks": installed_blocks(files),
        "directories": directories(files),
        "update_bytes": len(head["update"]),
        "categories": {name: sum(file_blocks(len(c)) for p, c in files.items() if category(p) == name) for name in CATEGORIES},
        "picos": {},
    }
    if base:
        result["base"] = {
            "files": len(base["files"]),
            "bytes": sum(len(c) for c in base["files"].values()),
            "blocks": installed_blocks(base["files"]),
            "update_bytes": len(base["update"]),
            "categories": {name: sum(file_blocks(len(c)) for p, c in base["files"].items() if category(p) == name) for name in CATEGORIES},
        }
        changed = []
        for path in sorted(set(files) | set(base["files"])):
            now, before = len(files.get(path, b"")), len(base["files"].get(path, b""))
            if now != before:
                changed.append(
                    {
                        "path": path,
                        "bytes": now - before,
                        "blocks": file_blocks(now) - file_blocks(before),
                        "state": "new" if path not in base["files"] else "removed" if path not in files else "changed",
                    }
                )
        result["changed"] = sorted(changed, key=lambda c: (-abs(c["blocks"]), -abs(c["bytes"])))

    top = max(boards[p]["flash_blocks"] for p in head["picos"]) if head["picos"] else 0
    # The update a board gets depends on what it runs now: a board on main
    # taking this change, and a board on this change taking the next release
    # (taken to be the same size).
    old = base["files"] if base else files
    # A base that still builds the old format is a board on the old updater,
    # which reaches this update through the bridge file.
    bridge = head.get("bridge") if base and unpack(base["update"]) is None else None
    smallest = {
        "onto_main": smallest_flash(old, files, head["update"], top, bridge),
        "next": smallest_flash(files, files, head["update"], top),
    }
    if base:
        smallest["base_next"] = smallest_flash(base["files"], base["files"], base["update"], top)
    for pico in head["picos"]:
        flash = boards[pico]["flash_blocks"]
        row = {"flash_blocks": flash, "used_percent": 100 * result["blocks"] / flash}
        try:
            row.update(replay_update(flash, old, files, head["update"], bridge))
        except UpdateFailed as exc:
            row["update_fails"] = str(exc)
        row["spare"] = flash - smallest["onto_main"]
        row["spare_next"] = flash - smallest["next"]
        if base:
            row["base_spare_next"] = flash - smallest["base_next"]
        result["picos"][pico] = row
    return result


def measure(head_dir: Path, base_dir: Path | None) -> dict:
    boards = load_boards()
    head, base = load_side(head_dir), load_side(base_dir)
    return {"block": BLOCK, "targets": {name: measure_target(side, base.get(name), boards) for name, side in head.items()}}


def kb(blocks_or_bytes: float, unit: int = BLOCK) -> str:
    value = blocks_or_bytes * unit / 1024
    return f"{value:,.0f} KB" if unit == BLOCK else f"{value:,.1f} KB"


UP = "$\\color{%s}{\\blacktriangle}$"
DOWN = "$\\color{%s}{\\blacktriangledown}$"


def delta(now: float, before: float | None, unit: int = BLOCK, good: str = "down") -> str:
    """A change against the base, as a triangle and an amount.

    The triangle points the way the number moved. Its colour says whether
    that is good news: green when the change leaves more room, red when it
    leaves less. `good` is the direction that is good news for this number.
    """
    if before is None:
        return "new"
    change = (now - before) * unit / 1024
    amount = f"{abs(change):,.0f} KB" if unit == BLOCK else f"{abs(change):,.1f} KB"
    if change == 0 or amount.startswith("0 ") or amount.startswith("0.0 "):
        return "no change"
    direction = "up" if change > 0 else "down"
    return f"{(UP if change > 0 else DOWN) % ('green' if direction == good else 'red')} {amount}"


def render_storage(data: dict) -> str:
    boards = load_boards()
    lines = [
        "### Flash storage (estimate)",
        "",
        "Built from this change and from its base, then laid out in a littlefs image like the board's, in 4 KB blocks.",
        "",
        "| Board | Firmware on flash | vs base | Flash used | Free once an update is downloaded | Firmware can still grow by |",
        "|---|--:|--:|--:|--:|--:|",
    ]
    warnings = []
    for target in data["targets"].values():
        base = target.get("base")
        for pico, row in target["picos"].items():
            name = f"{target['label']}, {boards[pico]['label']}"
            if "update_fails" in row:
                free = "**update fails**"
                warnings.append(f"**{name}: a board on the base could not install this change.** {row['update_fails'].capitalize()}.")
            else:
                free = kb(row["free_after_download"])
            spare = min(row["spare"], row["spare_next"])
            if spare <= 0 and "update_fails" not in row:
                warnings.append(f"**{name}: once this is installed the board could not take another update of the same size.**")
            # Every block of firmware also makes the update file bigger, and
            # both have to fit, so spare flash buys less growth than its size.
            share = 1 + target["update_bytes"] / (target["blocks"] * BLOCK)
            grow = f"{kb(max(spare, 0) / share)}"
            lines.append(f"| {name} | {kb(target['blocks'])} | {delta(target['blocks'], base and base['blocks'])} | {row['used_percent']:.0f}% of {kb(row['flash_blocks'])} | {free} | {grow} |")
    lines += [
        "",
        "**Free once an update is downloaded** is for a board on the base downloading this change's update file, before it rewrites any file. "
        "**Firmware can still grow by** is how much bigger the firmware on flash could get before a board can no longer update itself. "
        "It comes from replaying the update on smaller and smaller flash until it fails, for this update and for the next one of the same size.",
        "",
        "In a **vs base** column the triangle points the way the number moved, and it is green when that leaves more room and red when it leaves less.",
    ]
    if warnings:
        lines = ["> [!CAUTION]"] + [f"> {w}" for w in warnings] + [""] + lines

    lines += ["", "<details><summary>Update file, file counts and where the space goes</summary>", ""]
    lines += [
        "| Target | Update file | vs base | Files | vs base | Lost to blocks and directories | " + " | ".join(c.capitalize() for c in CATEGORIES) + " |",
        "|---|--:|--:|--:|--:|--:|" + "--:|" * len(CATEGORIES),
    ]
    for target in data["targets"].values():
        base = target.get("base")
        rounding = target["blocks"] * BLOCK - target["bytes"]
        files_delta = "new" if not base else f"{target['files'] - base['files']:+d}" if target["files"] != base["files"] else "no change"
        cells = [f"{kb(target['categories'][c])} ({delta(target['categories'][c], base and base['categories'][c])})" for c in CATEGORIES]
        lines.append(
            f"| {target['label']} | {kb(target['update_bytes'], 1)} | {delta(target['update_bytes'], base and base['update_bytes'], 1)} | {target['files']} | {files_delta} | {kb(rounding, 1)} | "
            + " | ".join(cells)
            + " |"
        )
    lines += ["", "</details>"]

    changed = {}
    for target in data["targets"].values():
        for change in target.get("changed", []):
            entry = changed.setdefault(change["path"], {**change, "targets": []})
            entry["targets"].append(target["label"])
    if changed:
        rows = sorted(changed.values(), key=lambda c: (-abs(c["blocks"]), -abs(c["bytes"])))
        lines += ["", f"<details><summary>Files that changed size ({len(rows)})</summary>", "", "| File | Change | On flash | Targets |", "|---|--:|--:|---|"]
        every = len(data["targets"])
        for change in rows[:40]:
            where = "all" if len(change["targets"]) == every else ", ".join(change["targets"])
            note = "" if change["state"] == "changed" else f" ({change['state']})"
            lines.append(f"| `{change['path'].lstrip('/')}`{note} | {change['bytes']:+,d} bytes | {delta(change['blocks'], 0) if change['blocks'] else 'same blocks'} | {where} |")
        if len(rows) > 40:
            lines.append(f"| and {len(rows) - 40} more | | | |")
        lines += ["", "A file only takes more flash when it crosses a 4 KB boundary, or grows past 512 bytes (smaller files live inside their directory).", "", "</details>"]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# what the bench measured
# --------------------------------------------------------------------------


def render_bench(head: dict, base: dict, estimate: dict | None = None) -> str:
    """The RAM table, from dev/hil/flash_and_check.py's resources files.

    `head` and `base` are {target: measurement}. `base` holds what main's
    last bench runs measured and may lack a target.
    """
    boards = load_boards()
    labels = {t["id"]: t["label"] for t in json.loads((HERE / "targets.json").read_text())}
    lines = [
        "### RAM on the bench boards (measured)",
        "",
        "Read off each board after it booted this change and answered the health check, with the garbage collector run first.",
        "",
        "| Board | RAM in use | vs main | Heap used | RAM free | Largest free block | vs main |",
        "|---|--:|--:|--:|--:|--:|--:|",
    ]
    agree, notes = [], []
    for target, now in sorted(head.items()):
        before = base.get(target)
        name = labels.get(target, target)
        pico = boards.get(now.get("pico"), {}).get("label", now.get("machine", "?"))
        heap = now["mem_alloc"] + now["mem_free"]
        lines.append(
            f"| {name}, {pico} | {kb(now['mem_alloc'], 1)} | {delta(now['mem_alloc'], before['mem_alloc'], 1) if before else 'no baseline'} "
            f"| {100 * now['mem_alloc'] / heap:.0f}% of {kb(heap, 1)} | {kb(now['mem_free'], 1)} | {kb(now['max_free'], 1)} | {delta(now['max_free'], before['max_free'], 1, good='up') if before else ''} |"
        )
        known = boards.get(now.get("pico"))
        if known and known["flash_blocks"] != now["flash_blocks"]:
            notes.append(f"{name}: this board's flash holds {kb(now['flash_blocks'])}, and dev/ci/boards.json says {kb(known['flash_blocks'])} for a {known['label']}.")
        guess = (estimate or {}).get("targets", {}).get(target)
        if guess:
            # what the board should say if the estimate is right
            expected = guess["blocks"] + STATVFS_BLOCKS_PER_DIR * guess["directories"]
            reported = now["flash_blocks"] - now["flash_free_blocks"]
            if abs(expected - reported) > 4:
                notes.append(f"{name}: the flash estimate expects the board to report {kb(expected)} in use and it reports {kb(reported)}.")
            else:
                agree.append(name)
    lines += [
        "",
        "**Largest free block** is the biggest single allocation the board could still make. The TLS handshake of an update download needs one large block, so this matters more than the total.",
    ]
    if agree:
        lines.append(f"The flash each board reports in use matches the flash estimate ({', '.join(agree)}).")
    commits = sorted({m["commit"][:7] for m in base.values() if m.get("commit")})
    if commits:
        lines.append(f"Compared with main at {', '.join(commits)}.")
    missing = sorted(set(head) - set(base))
    if missing and base:
        lines.append(f"No measurement of main yet for: {', '.join(missing)}.")
    if notes:
        lines += [""] + [f"- {n}" for n in notes]
    return "\n".join(lines)


def read_resources(paths: list[Path]) -> dict:
    """Merge resources files into {target: measurement}; earlier files win."""
    merged = {}
    for path in paths:
        try:
            for target, measurement in json.loads(path.read_text()).items():
                merged.setdefault(target, measurement)
        except (OSError, ValueError):
            continue
    return merged


# --------------------------------------------------------------------------
# the pull request comment
# --------------------------------------------------------------------------


def merge_comment(existing: str | None, section: str, body: str) -> str:
    """Put one section into the comment, keeping the other one as it was.

    The estimate and the bench measurement come from different workflows at
    different times and share one comment.
    """
    sections = {}
    for name in ("estimate", "bench"):
        start, end = f"<!-- {name} -->", f"<!-- /{name} -->"
        if existing and start in existing and end in existing:
            sections[name] = existing.split(start, 1)[1].split(end, 1)[0].strip()
    sections[section] = body.strip()
    if "bench" not in sections:
        sections["bench"] = (
            "### RAM and flash on the bench boards (measured)\n\nNot measured yet. RAM only shows up on a real board: this fills in when a maintainer starts the HIL run for this pull request."
        )
    parts = [MARKER, "## Flash and RAM"]
    for name in ("estimate", "bench"):
        if name in sections:
            parts += [f"<!-- {name} -->", sections[name], f"<!-- /{name} -->"]
    return "\n\n".join(parts) + "\n"


def post_comment(repo: str, pr: str, section: str, body: str) -> None:
    """Create or update this report's comment on the pull request, with gh."""

    def gh(*args, **kwargs):
        return subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True, **kwargs).stdout

    existing = None
    for page in range(1, 20):
        comments = json.loads(gh(f"repos/{repo}/issues/{pr}/comments?per_page=100&page={page}"))
        existing = next((c for c in comments if MARKER in (c.get("body") or "")), existing)
        if existing or len(comments) < 100:
            break
    payload = json.dumps({"body": merge_comment(existing and existing["body"], section, body)})
    if existing:
        gh("-X", "PATCH", f"repos/{repo}/issues/comments/{existing['id']}", "--input", "-", input=payload)
    else:
        gh("-X", "POST", f"repos/{repo}/issues/{pr}/comments", "--input", "-", input=payload)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("build", help="build every target and its update file")
    cmd.add_argument("--src", type=Path, default=Path("."), help="the source tree to build")
    cmd.add_argument("--out", type=Path, required=True)

    cmd = commands.add_parser("report", help="the flash estimate for one change")
    cmd.add_argument("--head", type=Path, required=True, help="a directory `build` wrote for the change")
    cmd.add_argument("--base", type=Path, help="the same for what it is compared with")
    cmd.add_argument("--markdown", type=Path, help="write the report here (default: print it)")
    cmd.add_argument("--json", type=Path, help="write the numbers here")

    cmd = commands.add_parser("bench-report", help="the RAM table from the bench's measurements")
    cmd.add_argument("--head", type=Path, nargs="+", required=True, help="resources.json from this run")
    cmd.add_argument("--base", type=Path, nargs="*", default=[], help="resources.json files from main, newest first")
    cmd.add_argument("--estimate", type=Path, help="the --json file `report` wrote for the same change")
    cmd.add_argument("--markdown", type=Path)

    cmd = commands.add_parser("comment", help="put one section of the report on a pull request")
    cmd.add_argument("--repo", required=True)
    cmd.add_argument("--pr", required=True)
    cmd.add_argument("--section", choices=("estimate", "bench"), required=True)
    cmd.add_argument("--markdown", type=Path, required=True)

    args = parser.parse_args()
    if args.command == "build":
        build(args.src.resolve(), args.out.resolve())
        return 0
    if args.command == "comment":
        post_comment(args.repo, args.pr, args.section, args.markdown.read_text())
        return 0

    if args.command == "report":
        data = measure(args.head, args.base)
        if args.json:
            args.json.write_text(json.dumps(data, indent=1))
        text = render_storage(data)
    else:
        estimate = json.loads(args.estimate.read_text()) if args.estimate and args.estimate.exists() else None
        text = render_bench(read_resources(args.head), read_resources(args.base), estimate)
    if args.markdown:
        args.markdown.write_text(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
