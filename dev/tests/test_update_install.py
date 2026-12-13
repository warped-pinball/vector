"""Updates install on a board: both formats on this updater, and the compressed one from every older release.

src/common/update.py runs here under CPython against a directory standing in
for the board's flash. Covered:

  * this updater installs the usual update file (base64 lines) and the
    compressed one, directly and by following a bridge file, and
  * the updater of every release since 1.0.0 (dev/tests/data/updaters, kept
    as released) is handed the bridge file, which is in the only format it
    reads, and ends up with the files of the compressed update.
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
from unittest import mock

import pytest

from dev.build_update import build_bridge_file, build_stream_file, build_update_file

REPO_ROOT = Path(__file__).resolve().parents[2]
URL = "http://updates.test/sys11/update.bin"
RELEASE_URL = "https://github.test/releases/download/9.9.9/update.bin"
BRIDGE_URL = "http://updates.test/sys11/update.bridge.json"
UPDATERS = sorted((REPO_ROOT / "dev" / "tests" / "data" / "updaters").glob("*.py"))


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


def put_old_firmware(board):
    for path, content in OLD.items():
        (board.flash / path).parent.mkdir(parents=True, exist_ok=True)
        (board.flash / path).write_bytes(content)


def serve_smaller_update(board, build_dir, only_on_release=False):
    """Build the compressed update and its bridge file and put both on the fake update site.

    `only_on_release` leaves the update off the site, as before a release is
    mirrored there, so a board can only get it from the bridge file's second address.
    """
    stream, bridge = board.tmp / "update.bin", board.tmp / "update.bridge.json"
    sha256 = build_stream_file(str(build_dir), str(stream), "9.9.9", None, "sys11")
    build_bridge_file(str(build_dir), str(bridge), "9.9.9", None, "sys11", URL, sha256, RELEASE_URL if only_on_release else None)
    board.served[RELEASE_URL if only_on_release else URL] = stream.read_bytes()
    board.served[BRIDGE_URL] = bridge.read_bytes()
    return sha256


def imports_from_flash(board, monkeypatch):
    """Let `import` find what an update wrote to the fake flash, as it would on a board.

    The updater a bridge file carries is source here, where on a board it is
    compiled, so it is loaded from that path.
    """

    def import_from_flash(name, *args, real=builtins.__import__, **kwargs):
        if name == "update_v2":
            return sys.modules.setdefault(name, load(board.flash / "update_v2.mpy", name))
        if (board.flash / f"{name}.py").exists() and name != "main":
            return load(board.flash / f"{name}.py", name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_from_flash)
    monkeypatch.delitem(sys.modules, "update_v2", raising=False)


def this_updater():
    return load(REPO_ROOT / "src" / "common" / "update.py", "board_update")


def apply(board, monkeypatch, url):
    """Run this updater's whole apply_update, up to the restart."""
    for name in ("phew", "phew.server", "discovery", "reset_control"):
        monkeypatch.setitem(sys.modules, name, mock.MagicMock())
    monkeypatch.setitem(sys.modules, "machine", mock.MagicMock())
    monkeypatch.setitem(sys.modules, "time", mock.MagicMock())
    return [step["log"] for step in this_updater().apply_update(url, skip_signature_check=True) if "log" in step]


def test_board_still_installs_the_usual_update_file(board, monkeypatch):
    build_dir = make_build(board.tmp, "build", NEW)
    put_old_firmware(board)
    usual = board.tmp / "update.json"
    build_update_file(str(build_dir), str(usual), "9.9.9", None, "sys11")
    board.served["http://updates.test/update.json"] = usual.read_bytes()
    imports_from_flash(board, monkeypatch)

    apply(board, monkeypatch, "http://updates.test/update.json")

    assert files_on(board.flash) == NEW


def test_usual_update_file_is_not_deleted_while_it_is_being_read(board, monkeypatch):
    build_dir = make_build(board.tmp, "build", NEW)
    build_update_file(str(build_dir), str(board.flash / "update.json"), "9.9.9", None, "sys11")
    imports_from_flash(board, monkeypatch)
    update = this_updater()
    seen = []

    for _ in update.write_files():
        seen.append((board.flash / "update.json").exists())

    # there until the last line, which is the one that removes it
    assert all(seen) and not (board.flash / "update.json").exists()


def test_board_installs_the_compressed_update(board, monkeypatch):
    build_dir = make_build(board.tmp, "build", NEW)
    put_old_firmware(board)
    serve_smaller_update(board, build_dir)

    progress = apply(board, monkeypatch, URL)

    assert files_on(board.flash) == NEW
    assert [line for line in progress if line.startswith("Writing /")] == [f"Writing /{name}" for name in sorted(NEW)]


def test_board_follows_a_bridge_file_to_the_compressed_update(board, monkeypatch):
    build_dir = make_build(board.tmp, "build", NEW)
    put_old_firmware(board)
    serve_smaller_update(board, build_dir)

    apply(board, monkeypatch, BRIDGE_URL)

    # nothing the bridge file carries for old boards is left behind
    assert files_on(board.flash) == NEW


def test_board_takes_the_update_from_the_release_when_the_site_does_not_have_it(board, monkeypatch):
    build_dir = make_build(board.tmp, "build", NEW)
    put_old_firmware(board)
    serve_smaller_update(board, build_dir, only_on_release=True)

    apply(board, monkeypatch, BRIDGE_URL)

    assert files_on(board.flash) == NEW


def test_board_takes_the_update_from_the_release_when_the_site_has_another(board, monkeypatch):
    build_dir = make_build(board.tmp, "build", NEW)
    put_old_firmware(board)
    serve_smaller_update(board, build_dir, only_on_release=True)
    board.served[URL] = b"a page that is not the update\n"

    apply(board, monkeypatch, BRIDGE_URL)

    assert files_on(board.flash) == NEW


def test_compressed_update_for_another_board_is_refused(board):
    build_dir = make_build(board.tmp, "build", NEW)
    build_stream_file(str(build_dir), str(board.flash / "update.json"), "9.9.9", None, "wpc")
    update = this_updater()

    with pytest.raises(Exception, match="not supported on this board"):
        update.check_compatible(update.read_header())


def test_compressed_update_needs_only_a_512_byte_window(board):
    build_dir = make_build(board.tmp, "build", NEW)
    output = board.tmp / "update.bin"
    build_stream_file(str(build_dir), str(output), "9.9.9", None, "sys11")
    packed = output.read_bytes().split(b"\n", 1)[1]
    # the zlib header's high nibble is log2(window) - 8
    assert packed[0] >> 4 == 1


@pytest.mark.parametrize("only_on_release", [False, True], ids=["site", "release"])
@pytest.mark.parametrize("updater", UPDATERS, ids=lambda path: path.stem)
def test_every_released_updater_reaches_the_compressed_update_through_the_bridge(board, monkeypatch, updater, only_on_release):
    """A board on any release since 1.0.0 is given the bridge file and ends up on the new files."""
    new_updater = (REPO_ROOT / "src" / "common" / "update.py").read_bytes()
    build_dir = make_build(board.tmp, "build", {**NEW, "update.mpy": new_updater})
    put_old_firmware(board)
    serve_smaller_update(board, build_dir, only_on_release)
    imports_from_flash(board, monkeypatch)
    # hardware the early updaters look for before they accept an update
    monkeypatch.setitem(sys.modules, "SPI_Store", types.SimpleNamespace(sflash_driver_init=lambda: None, sflash_is_on_board=True))
    monkeypatch.setitem(sys.modules, "machine", types.SimpleNamespace(Pin=mock.MagicMock(return_value=types.SimpleNamespace(value=lambda: False))))
    old = load(updater, "old_update")

    # the steps of that release's apply_update, short of checking the signature and restarting
    for _ in old.download_update(BRIDGE_URL):
        pass
    if hasattr(old, "validate_compatibility"):
        old.validate_compatibility()
    progress = [step["log"] for step in old.write_files()]

    assert files_on(board.flash) == {**NEW, "update.mpy": new_updater}
    # The old loop names the file it is on and ignores the line's own log text.
    assert "Writing /install_update.py" in progress


def test_bridge_refuses_an_update_that_is_not_the_one_it_names(board):
    build_dir = make_build(board.tmp, "build", NEW)
    serve_smaller_update(board, build_dir)
    (board.flash / "update.json").write_bytes(board.served[BRIDGE_URL])
    other = make_build(board.tmp, "other", {"main.py": b"something else\n"})
    build_stream_file(str(other), str(board.tmp / "other.bin"), "9.9.9", None, "sys11")
    board.served[URL] = (board.tmp / "other.bin").read_bytes()
    update = this_updater()

    with pytest.raises(Exception, match="does not match the expected checksum"):
        update.bridge()
    assert "update.bin" not in files_on(board.flash)
