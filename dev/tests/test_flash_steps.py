"""Tests for dev/flash.py's mpremote step runner.

The flashing itself needs a board; what is testable here is the thing that
broke the bench - an mpremote step with no timeout of its own, blocking
forever on a board that stopped answering. HIL run 59 spent its entire 900s
budget inside one `fs cp` and ended with a half-flashed board that could not
report its chip id, plus an orphaned mpremote still holding the port.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "dev"))

import flash  # noqa: E402


def test_run_step_returns_none_when_a_step_hangs(monkeypatch):
    def hang(*_args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="mpremote", timeout=kwargs["timeout"])

    monkeypatch.setattr(flash.subprocess, "run", hang)

    assert flash.run_step(["mpremote", "connect", "/dev/ttyFAKE", "exec", "pass"]) is None


def test_run_step_passes_a_timeout_to_every_step(monkeypatch):
    seen = {}

    def record(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(flash.subprocess, "run", record)
    flash.run_step(["mpremote", "connect", "/dev/ttyFAKE", "exec", "pass"])

    assert seen["timeout"] == flash.STEP_TIMEOUT
    # shell=True would leave the timeout killing the shell and mpremote behind
    # it, still holding the port for the next job to trip over.
    assert "shell" not in seen


def test_step_failed_covers_both_a_hang_and_a_non_zero_exit():
    assert flash.step_failed(None) is True
    assert flash.step_failed(subprocess.CompletedProcess([], 1)) is True
    assert flash.step_failed(subprocess.CompletedProcess([], 0)) is False


def test_the_copy_gets_a_longer_budget_than_an_exec_step():
    """A full filesystem copy is genuinely slow; an exec is not."""
    assert flash.COPY_TIMEOUT > flash.STEP_TIMEOUT


def test_a_wipe_that_fails_falls_back_to_a_reformat(monkeypatch):
    # A corrupt littlefs entry makes the file-by-file wipe fail with ENOENT;
    # the flash must reformat rather than stop.
    calls = []

    def step(argv, **_kwargs):
        calls.append(argv[-1])
        return subprocess.CompletedProcess(argv, 1 if len(calls) == 1 else 0)

    monkeypatch.setattr(flash, "run_step", step)
    flash.wipe_pico("/dev/ttyFAKE")
    assert calls[1] == flash.REFORMAT_MPYTHON


# --------------------------------------------------------------------------
# checksums: flash only what differs, and prove what landed
# --------------------------------------------------------------------------


def build_tree(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "main.py").write_text("import mmain\n")
    (tmp_path / "backend.mpy").write_bytes(b"new backend")
    (tmp_path / "web" / "index.html.gz").write_bytes(b"page")
    return flash.local_manifest(tmp_path)


def test_local_manifest_uses_board_paths(tmp_path):
    wanted = build_tree(tmp_path)

    assert sorted(wanted) == ["/backend.mpy", "/main.py", "/web/index.html.gz"]
    assert len(wanted["/main.py"]) == 64


def test_parse_manifest_needs_the_end_marker():
    text = "F abc /main.py\nD /web\nF def /web/a b.html\n"

    assert flash.parse_manifest(text) is None
    assert flash.parse_manifest(text + "END\n") == ({"/main.py": "abc", "/web/a b.html": "def"}, {"/web"})


def test_plan_sync_copies_what_differs_and_removes_what_should_not_be_there(tmp_path):
    wanted = build_tree(tmp_path)
    on_board = (
        {"/main.py": wanted["/main.py"], "/backend.mpy": "stale", "/update.json": "x", "/old/gone.mpy": "y"},
        {"/old", "/web"},
    )

    to_copy, to_delete, dirs_to_remove = flash.plan_sync(wanted, on_board)

    assert to_copy == ["/backend.mpy", "/web/index.html.gz"]
    assert to_delete == ["/old/gone.mpy", "/update.json"]
    assert dirs_to_remove == ["/old"]


class FakeBoard:
    """Stands in for the board's filesystem behind sync_files_to_pico."""

    def __init__(self, monkeypatch, files, lose=()):
        self.files = dict(files)
        self.lose = list(lose)
        self.full_copies = 0
        self.copied = []
        monkeypatch.setattr(flash, "board_manifest", lambda _port: (dict(self.files), set()) if self.files is not None else None)
        monkeypatch.setattr(flash, "wipe_pico", lambda _port: setattr(self, "files", {}))
        monkeypatch.setattr(flash, "copy_files_to_pico", self.copy_all)
        monkeypatch.setattr(flash, "copy_selected", self.copy_some)
        monkeypatch.setattr(flash.time, "sleep", lambda _s: None)

    def land(self, build_dir, paths):
        wanted = flash.local_manifest(build_dir)
        for path in paths:
            # A path in `lose` arrives corrupt once, then lands properly.
            if path in self.lose:
                self.lose.remove(path)
                self.files[path] = "corrupt"
            else:
                self.files[path] = wanted[path]

    def copy_all(self, build_dir, _port):
        self.full_copies += 1
        self.land(build_dir, flash.local_manifest(build_dir))

    def copy_some(self, build_dir, _port, paths, deletes=(), rmdirs=()):
        self.copied.append(list(paths))
        for path in deletes:
            del self.files[path]
        self.land(build_dir, paths)
        return True


def test_a_board_already_on_the_build_copies_nothing(tmp_path, monkeypatch, capsys):
    wanted = build_tree(tmp_path)
    board = FakeBoard(monkeypatch, wanted)

    flash.sync_files_to_pico(tmp_path, "/dev/ttyFAKE")

    assert board.full_copies == 0 and board.copied == []
    assert "all 3 files on the board match the build (0 copied)" in capsys.readouterr().out


def test_only_the_changed_file_is_copied(tmp_path, monkeypatch):
    wanted = build_tree(tmp_path)
    board = FakeBoard(monkeypatch, dict(wanted, **{"/backend.mpy": "stale", "/update.json": "left over"}))

    flash.sync_files_to_pico(tmp_path, "/dev/ttyFAKE")

    assert board.full_copies == 0
    assert board.copied == [["/backend.mpy"]]
    assert board.files == wanted


def test_a_board_far_from_the_build_is_wiped_and_copied_whole(tmp_path, monkeypatch):
    wanted = build_tree(tmp_path)
    board = FakeBoard(monkeypatch, {"/something_else.mpy": "x"})

    flash.sync_files_to_pico(tmp_path, "/dev/ttyFAKE")

    assert board.full_copies == 1
    assert board.files == wanted


def test_a_file_that_did_not_land_whole_is_copied_again(tmp_path, monkeypatch, capsys):
    wanted = build_tree(tmp_path)
    board = FakeBoard(monkeypatch, {}, lose=["/backend.mpy"])

    flash.sync_files_to_pico(tmp_path, "/dev/ttyFAKE")

    assert board.full_copies == 1
    assert board.copied == [["/backend.mpy"]]
    assert board.files == wanted
    assert "1 file(s) do not match the build" in capsys.readouterr().out


def test_a_flash_that_cannot_be_made_to_match_fails(tmp_path, monkeypatch):
    build_tree(tmp_path)
    FakeBoard(monkeypatch, {}, lose=["/backend.mpy"] * 10)

    with pytest.raises(SystemExit):
        flash.sync_files_to_pico(tmp_path, "/dev/ttyFAKE")


def test_the_manifest_snippet_is_valid_python():
    compile(flash.MANIFEST_MPYTHON, "manifest", "exec")


def test_without_the_option_a_flash_wipes_and_copies_everything_as_before(tmp_path, monkeypatch):
    """dev/sync.py, dev/auto_flash.py and people at a desk call this with no
    new option, and must get exactly what they always got."""
    steps = []
    monkeypatch.setattr(flash, "wipe_pico", lambda _port: steps.append("wipe"))
    monkeypatch.setattr(flash, "copy_files_to_pico", lambda _dir, _port: steps.append("copy"))
    monkeypatch.setattr(flash, "restart_pico", lambda _port: steps.append("restart"))
    monkeypatch.setattr(flash, "board_manifest", lambda _port: steps.append("checksum"))
    monkeypatch.setattr(sys, "argv", ["flash.py", str(tmp_path), "--port", "/dev/ttyFAKE"])

    flash.main()

    assert steps == ["wipe", "copy", "restart"]


def test_a_board_that_is_mid_reset_is_asked_again_rather_than_wiped(tmp_path, monkeypatch):
    wanted = build_tree(tmp_path)
    board = FakeBoard(monkeypatch, wanted)
    answers = iter([None, None])
    monkeypatch.setattr(flash, "board_manifest", lambda _port: next(answers, (dict(wanted), set())))

    flash.sync_files_to_pico(tmp_path, "/dev/ttyFAKE")

    assert board.full_copies == 0 and board.copied == []
