"""An update installs on a board, from the new updater and from the old one.

src/common/update.py runs here under CPython against a directory standing in
for the board's flash. Two journeys are covered:

  * a board on the new updater installs the update file, and
  * a board still on the 2.0.4 updater (dev/tests/data/update_2_0_4.py, kept
    as released) is handed the bridge file, which is in the only format it
    reads, and ends up with the same files.
"""

from __future__ import annotations

import builtins
import hashlib
import importlib.machinery
import importlib.util
import os
import sys
import types
import zlib
from pathlib import Path

import pytest

from dev.build_update import build_bridge_file, build_update_file

REPO_ROOT = Path(__file__).resolve().parents[2]
URL = "http://updates.test/sys11/update.bin"


class DeflateIO:
    """MicroPython's deflate.DeflateIO, as far as update.py uses it."""

    def __init__(self, stream, fmt, wbits=0):
        self.stream = stream
        self.unpacker = zlib.decompressobj()
        self.ready = b""

    def _fill(self, wanted):
        while len(self.ready) < wanted and not self.unpacker.eof:
            chunk = self.stream.read(64)
            if not chunk:
                break
            self.ready += self.unpacker.decompress(chunk)

    def readline(self):
        while b"\n" not in self.ready and not self.unpacker.eof:
            before = len(self.ready)
            self._fill(before + 1)
            if len(self.ready) == before:
                break
        end = self.ready.find(b"\n") + 1 or len(self.ready)
        line, self.ready = self.ready[:end], self.ready[end:]
        return line

    def readinto(self, buffer):
        self._fill(len(buffer))
        count = min(len(buffer), len(self.ready))
        buffer[:count] = self.ready[:count]
        self.ready = self.ready[count:]
        return count


class Response:
    status_code = 200
    reason = "OK"

    def __init__(self, body):
        self.body = body

    def read(self, size):
        chunk, self.body = self.body[:size], self.body[size:]
        return chunk

    def close(self):
        pass


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A directory standing in for a board's flash, with "/" and the working directory mapped onto it."""
    flash = tmp_path / "flash"
    flash.mkdir()

    # The board's paths are "/..." and bare names in its working directory.
    # Everything else (pytest's own files, this repo) is left alone.
    here = tuple("/" + name for name in os.listdir("/"))

    def on_flash(path):
        if isinstance(path, str) and path.startswith("/") and not path.startswith(here):
            return str(flash / path.lstrip("/"))
        return path

    monkeypatch.setattr(sys, "dont_write_bytecode", True)  # CPython would leave __pycache__ on the fake flash
    monkeypatch.chdir(flash)
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda path, *args, **kwargs: real_open(on_flash(path), *args, **kwargs))
    for name in ("listdir", "mkdir", "remove", "stat"):
        real = getattr(os, name)
        monkeypatch.setattr(os, name, lambda path, *args, real=real, **kwargs: real(on_flash(path), *args, **kwargs))

    served = {}
    monkeypatch.setitem(sys.modules, "deflate", types.SimpleNamespace(DeflateIO=DeflateIO, ZLIB=1))
    monkeypatch.setitem(sys.modules, "mrequests", types.ModuleType("mrequests"))
    monkeypatch.setitem(sys.modules, "mrequests.mrequests", types.SimpleNamespace(get=lambda url, headers=None, timeout=None: Response(served[url])))
    monkeypatch.setitem(sys.modules, "systemConfig", types.SimpleNamespace(vectorSystem="sys11"))
    monkeypatch.setattr(sys.implementation, "_machine", "Raspberry Pi Pico W with RP2040", raising=False)
    monkeypatch.setattr(sys.implementation, "version", (1, 24, 1, ""), raising=False)
    return types.SimpleNamespace(flash=flash, served=served, tmp=tmp_path)


def load(path, name):
    spec = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, str(path)))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_build(tmp_path, name, files):
    build_dir = tmp_path / name
    for path, content in files.items():
        (build_dir / path).parent.mkdir(parents=True, exist_ok=True)
        (build_dir / path).write_bytes(content)
    return build_dir


def files_on(flash):
    return {p.relative_to(flash).as_posix(): p.read_bytes() for p in sorted(flash.rglob("*")) if p.is_file()}


NEW = {"main.py": b"import mmain\n", "mmain.mpy": os.urandom(3000), "update.mpy": b"the new updater", "web/js/app.js.gz": os.urandom(9000), "config/all.jsonl.z": b"x" * 700}
OLD = {"main.py": b"import mmain\n", "mmain.mpy": b"old", "gone.mpy": b"no longer shipped", "web/old.html.gz": b"old page"}


def test_board_installs_an_update(board):
    build_dir = make_build(board.tmp, "build", NEW)
    for path, content in OLD.items():
        (board.flash / path).parent.mkdir(parents=True, exist_ok=True)
        (board.flash / path).write_bytes(content)
    build_update_file(str(build_dir), str(board.flash / "update.json"), "9.9.9", None, "sys11")
    update = load(REPO_ROOT / "src" / "common" / "update.py", "board_update")

    update.validate_signature(skip_signature_check=True)
    update.check_compatible(update.read_header())
    progress = list(update.write_files())

    installed = files_on(board.flash)
    installed.pop("update.json")  # apply_update removes it once the files are written
    assert installed == NEW
    assert [step["log"] for step in progress] == [f"Writing /{name}" for name in sorted(NEW)]
    assert all(40 <= step["percent"] <= 98 for step in progress)


def test_update_for_another_board_is_refused(board):
    build_dir = make_build(board.tmp, "build", NEW)
    build_update_file(str(build_dir), str(board.flash / "update.json"), "9.9.9", None, "wpc")
    update = load(REPO_ROOT / "src" / "common" / "update.py", "board_update")

    with pytest.raises(Exception, match="not supported on this board"):
        update.check_compatible(update.read_header())


def test_update_needs_only_a_512_byte_window(board):
    build_dir = make_build(board.tmp, "build", NEW)
    output = board.tmp / "update.bin"
    build_update_file(str(build_dir), str(output), "9.9.9", None, "sys11")
    packed = output.read_bytes().split(b"\n", 1)[1]
    # the zlib header's high nibble is log2(window) - 8
    assert packed[0] >> 4 == 1


def test_old_updater_installs_the_update_through_the_bridge(board, monkeypatch):
    """A board on 2.0.4 is given the bridge file and ends up on the new files."""
    new_updater = (REPO_ROOT / "src" / "common" / "update.py").read_bytes()
    build_dir = make_build(board.tmp, "build", {**NEW, "update.mpy": new_updater})
    for path, content in OLD.items():
        (board.flash / path).parent.mkdir(parents=True, exist_ok=True)
        (board.flash / path).write_bytes(content)

    payload = board.tmp / "update.bin"
    sha256 = build_update_file(str(build_dir), str(payload), "9.9.9", None, "sys11")
    build_bridge_file(str(build_dir), str(board.flash / "update.json"), "9.9.9", None, "sys11", URL, sha256)
    board.served[URL] = payload.read_bytes()

    # The board imports what the bridge wrote. The file is the updater's source
    # here, where on a board it is compiled, so it is loaded from that path.
    def import_from_flash(name, *args, real=builtins.__import__, **kwargs):
        if name == "update_v2":
            return sys.modules.setdefault(name, load(board.flash / "update_v2.mpy", name))
        if name in ("install_update", "confirm_compatibility", "remove_update_file"):
            return load(board.flash / f"{name}.py", name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_from_flash)
    monkeypatch.delitem(sys.modules, "update_v2", raising=False)
    old = load(REPO_ROOT / "dev" / "tests" / "data" / "update_2_0_4.py", "old_update")

    old.validate_signature(skip_signature_check=True)
    progress = [step["log"] for step in old.write_files()]

    assert files_on(board.flash) == {**NEW, "update.mpy": new_updater}
    # The old loop names the file it is on and ignores the line's own log text.
    assert "Writing /install_update.py" in progress


def test_bridge_refuses_an_update_that_is_not_the_one_it_names(board, monkeypatch):
    build_dir = make_build(board.tmp, "build", NEW)
    payload = board.tmp / "update.bin"
    sha256 = build_update_file(str(build_dir), str(payload), "9.9.9", None, "sys11")
    build_bridge_file(str(build_dir), str(board.flash / "update.json"), "9.9.9", None, "sys11", URL, sha256)
    other = make_build(board.tmp, "other", {"main.py": b"something else\n"})
    build_update_file(str(other), str(payload), "9.9.9", None, "sys11")
    board.served[URL] = payload.read_bytes()
    assert hashlib.sha256(payload.read_bytes()).hexdigest() != sha256
    update = load(REPO_ROOT / "src" / "common" / "update.py", "board_update")

    with pytest.raises(Exception, match="does not match the expected checksum"):
        update.bridge()
    assert "update.bin" not in files_on(board.flash)
