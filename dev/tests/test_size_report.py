"""dev/ci/size_report.py: what a build takes on flash, and whether a board can still update.

The update is replayed in a littlefs image the way src/common/update.py
applies it, so these use a real update file built by dev/build_update.py.
"""

from __future__ import annotations

import os

import pytest

from dev.build_update import build_update_file
from dev.ci import size_report
from dev.hil import bench


def make_build(tmp_path, name, sizes):
    """A build directory of files of the given sizes, and its update file."""
    build_dir = tmp_path / name
    for path, size in sizes.items():
        target = build_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(os.urandom(size))
    update = tmp_path / f"{name}.update.json"
    build_update_file(str(build_dir), str(update), "1.0.0", None, target_hardware="sys11")
    return size_report.build_files(build_dir), update.read_bytes()


def test_small_files_take_no_block_and_others_round_up():
    assert [size_report.file_blocks(size) for size in (0, 512, 513, 4096, 4097)] == [0, 0, 1, 1, 2]


def test_installed_blocks_counts_block_rounding_and_directories(tmp_path):
    files, _ = make_build(tmp_path, "a", {"main.py": 20, "big.mpy": 5000, "web/page.gz": 600})
    # The root pair, the web directory's pair, two blocks for big.mpy, one for the page.
    assert size_report.installed_blocks(files) == 7 + size_report.SPLIT_ALLOWANCE
    assert size_report.directories(files) == 1


def test_update_replays_and_reports_free_space(tmp_path):
    old, _ = make_build(tmp_path, "old", {"main.py": 20, "a.mpy": 9000, "gone.mpy": 3000})
    new, update = make_build(tmp_path, "new", {"main.py": 20, "a.mpy": 12000, "web/b.gz": 5000})
    result = size_report.replay_update(64, old, new, update)
    assert result["free_after_download"] == 64 - size_report.installed_blocks(old) - size_report.file_blocks(len(update))
    assert 0 < result["lowest_free"] <= result["free_after_download"]


def test_update_fails_on_a_flash_too_small_for_firmware_and_update_together(tmp_path):
    files, update = make_build(tmp_path, "a", {"a.mpy": 30000, "b.mpy": 30000})
    installed = size_report.installed_blocks(files)
    with pytest.raises(size_report.UpdateFailed):
        size_report.replay_update(installed + 4, files, files, update)

    smallest = size_report.smallest_flash(files, files, update, 128)
    assert smallest >= installed + size_report.file_blocks(len(update))
    size_report.replay_update(smallest, files, files, update)
    with pytest.raises(size_report.UpdateFailed):
        size_report.replay_update(smallest - 1, files, files, update)


def test_report_shows_growth_against_the_base(tmp_path, monkeypatch):
    monkeypatch.setattr(size_report, "load_boards", lambda: {"1w": {"label": "Pico W", "flash_blocks": 64}})
    base_files, base_update = make_build(tmp_path, "base", {"a.mpy": 9000})
    head_files, head_update = make_build(tmp_path, "head", {"a.mpy": 9000, "new.mpy": 8000})
    side = {"label": "Sys11", "picos": ["1w"]}
    target = size_report.measure_target({**side, "files": head_files, "update": head_update}, {**side, "files": base_files, "update": base_update}, size_report.load_boards())

    assert target["blocks"] - target["base"]["blocks"] == 2
    assert target["changed"] == [{"path": "/new.mpy", "bytes": 8000, "blocks": 2, "state": "new"}]
    row = target["picos"]["1w"]
    assert row["spare_next"] < row["base_spare_next"]

    text = size_report.render_storage({"targets": {"sys11": target}})
    assert "| Sys11, Pico W | 44 KB | $\\color{red}{\\blacktriangle}$ 8 KB |" in text
    assert "`new.mpy` (new)" in text


def test_report_warns_when_the_update_no_longer_fits(tmp_path, monkeypatch):
    monkeypatch.setattr(size_report, "load_boards", lambda: {"1w": {"label": "Pico W", "flash_blocks": 20}})
    files, update = make_build(tmp_path, "a", {"a.mpy": 30000})
    target = size_report.measure_target({"label": "Sys11", "picos": ["1w"], "files": files, "update": update}, None, size_report.load_boards())
    text = size_report.render_storage({"targets": {"sys11": target}})
    assert "[!CAUTION]" in text and "update fails" in text


def test_delta_triangle_points_with_the_number_and_is_coloured_by_good_or_bad():
    up, down = "$\\color{%s}{\\blacktriangle}$", "$\\color{%s}{\\blacktriangledown}$"
    # flash in use: less is good
    assert size_report.delta(12, 10) == up % "red" + " 8 KB"
    assert size_report.delta(10, 12) == down % "green" + " 8 KB"
    # room to grow: more is good
    assert size_report.delta(12, 10, good="up") == up % "green" + " 8 KB"
    assert size_report.delta(10, 12, good="up") == down % "red" + " 8 KB"
    assert size_report.delta(10, 10) == "no change"
    assert size_report.delta(10, None) == "new"


def test_comment_keeps_the_other_section():
    first = size_report.merge_comment(None, "estimate", "flash numbers")
    assert size_report.MARKER in first and "flash numbers" in first and "Not measured yet" in first

    second = size_report.merge_comment(first, "bench", "ram numbers")
    assert "flash numbers" in second and "ram numbers" in second and "Not measured yet" not in second

    third = size_report.merge_comment(second, "estimate", "newer flash numbers")
    assert "newer flash numbers" in third and "ram numbers" in third and "\nflash numbers" not in third


BOARD_SAID = """R machine Raspberry Pi Pico W with RP2040
R numbers 101232 62768 4096 212 117
stack: 1404 out of 7936
GC: total: 164000, used: 101232, free: 62768
 No. of 1-blocks: 1234, 2-blocks: 321, max blk sz: 512, max free sz: 1500
"""


def test_bench_measurement_is_parsed_and_reported():
    measured = bench.parse_resources(BOARD_SAID)
    assert measured == {
        "machine": "Raspberry Pi Pico W with RP2040",
        "pico": "1w",
        "mem_alloc": 101232,
        "mem_free": 62768,
        "max_free": 24000,
        "flash_block_size": 4096,
        "flash_blocks": 212,
        "flash_free_blocks": 117,
    }
    assert bench.parse_resources("R machine x\n") is None

    before = {**measured, "mem_alloc": 100208, "commit": "abcdef0123"}
    estimate = {"targets": {"sys11": {"blocks": 77, "directories": 9}}}
    text = size_report.render_bench({"sys11:1w": measured}, {"sys11:1w": before}, estimate)
    assert "| Sys11, Pico W | 98.9 KB | $\\color{red}{\\blacktriangle}$ 1.0 KB | 62% of 160.2 KB | 61.3 KB | 23.4 KB | no change |" in text
    assert "main at abcdef0" in text
    assert "matches the flash estimate (Sys11)" in text
    assert "no baseline" in size_report.render_bench({"sys11:1w": measured}, {})

    # System 11 runs on both Picos, and the two are never compared with each other.
    other = {**measured, "machine": "Raspberry Pi Pico 2 W with RP2350", "pico": "2w", "flash_blocks": 640}
    both = size_report.render_bench({"sys11:1w": measured, "sys11:2w": other}, {"sys11:1w": before})
    assert "| Sys11, Pico W |" in both and "| Sys11, Pico 2 W | 98.9 KB | no baseline |" in both

    # The board counts each directory twice, so 77 blocks in 9 directories reads as 95 there.
    wrong = {"targets": {"sys11": {"blocks": 60, "directories": 9}}}
    assert "expects the board to report 312 KB in use and it reports 380 KB" in size_report.render_bench({"sys11:1w": measured}, {}, wrong)


def test_resources_measured_before_the_pico_was_in_the_key_still_count(tmp_path):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text('{"sys11": {"pico": "1w", "mem_alloc": 1}, "wpc": {"pico": "2w", "mem_alloc": 2}}')
    new.write_text('{"sys11:1w": {"pico": "1w", "mem_alloc": 3}}')

    assert {k: v["mem_alloc"] for k, v in size_report.read_resources([new, old]).items()} == {"sys11:1w": 3, "wpc:2w": 2}
