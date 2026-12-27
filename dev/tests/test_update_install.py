"""Updates install on a board: both formats on this updater, and the usual one on every older release.

src/common/update.py runs here under CPython against a directory standing in
for the board's flash. Covered:

  * this updater installs the usual update file (base64 lines) and the
    compressed one, and
  * the updater of every release since 1.0.0 (dev/tests/data/updaters, kept
    as released) still installs the usual update file as it is built now.
"""

from __future__ import annotations

import base64
import builtins
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import types
import zlib
from pathlib import Path
from unittest import mock

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from dev.build_update import build_stream_file, build_update_file

REPO_ROOT = Path(__file__).resolve().parents[2]
URL = "http://updates.test/sys11/update.bin"
USUAL_URL = "http://updates.test/sys11/update.json"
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
    for name in ("listdir", "mkdir", "remove", "rename", "stat"):
        real = getattr(os, name)
        monkeypatch.setattr(os, name, lambda *paths, real=real, **kwargs: real(*map(on_flash, paths), **kwargs))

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


def serve_updates(board, build_dir):
    """Build the update in both formats and put them on the fake update site."""
    for build, url in ((build_update_file, USUAL_URL), (build_stream_file, URL)):
        output = board.tmp / url.rsplit("/", 1)[1]
        build(str(build_dir), str(output), "9.9.9", None, "sys11")
        board.served[url] = output.read_bytes()


def imports_from_flash(board, monkeypatch):
    """Let `import` find what an update wrote to the fake flash, once each, as it would on a board."""
    imported = {}

    def import_from_flash(name, *args, real=builtins.__import__, **kwargs):
        if name in imported:
            return imported[name]
        if (board.flash / f"{name}.py").exists() and name != "main":
            imported[name] = load(board.flash / f"{name}.py", name)
            return imported[name]
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_from_flash)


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
    serve_updates(board, build_dir)
    imports_from_flash(board, monkeypatch)

    apply(board, monkeypatch, USUAL_URL)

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
    serve_updates(board, build_dir)

    progress = apply(board, monkeypatch, URL)

    assert files_on(board.flash) == NEW
    assert [line for line in progress if line.startswith("Writing /")] == [f"Writing /{name}" for name in sorted(NEW)]


def test_update_button_takes_a_board_to_the_compressed_update(board, monkeypatch):
    """From the address in systemConfig to the new files on flash, every signature checked on the way."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = board.tmp / "key.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    output = board.tmp / "update.bin"
    sha256 = build_stream_file(str(make_build(board.tmp, "build", NEW)), str(output), "9.9.9", str(pem), "sys11")
    board.served[URL] = output.read_bytes()

    config = load(REPO_ROOT / "src" / "sys11" / "systemConfig.py", "sys11_config")
    payload = json.dumps({"product": "sys11", "version": "9.9.9", "url": URL, "sha256": sha256})
    signature = base64.b64encode(key.sign(payload.encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
    latest = {"signed": {"payload": payload, "signature": signature}}
    answers = {config.updatesURL: types.SimpleNamespace(chunked=False, _sf=io.StringIO(json.dumps(latest)), close=lambda: None)}
    monkeypatch.setitem(sys.modules, "systemConfig", config)
    monkeypatch.setitem(sys.modules, "mrequests.mrequests", types.SimpleNamespace(get=lambda url, headers=None, timeout=None: answers.get(url) or Response(board.served[url])))
    for name in ("phew", "phew.server", "discovery", "reset_control", "machine"):
        monkeypatch.setitem(sys.modules, name, mock.MagicMock())
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    put_old_firmware(board)
    update = this_updater()
    monkeypatch.setattr(update, "_public_key", lambda: key.public_key().public_numbers().n)

    update.refresh_release()
    release = update.latest_release()
    list(update.apply_update(release["url"], expected_sha256=release["sha256"]))

    assert files_on(board.flash) == NEW


def rsa_loaded():
    return [name for name in sys.modules if name == "rsa" or name.startswith("rsa.")]


class PowerCut(Exception):
    pass


def files_that_can_be_lost(board, monkeypatch, install):
    """Start `install` again and again, stopping it halfway through one more file each time.

    Returns the paths of the old firmware that were neither whole and old nor whole and new
    after any of those stops, leaving out files the new firmware does not have.
    """
    lost = set()
    real_open = builtins.open
    for stop_at in range(1, len(NEW) + 1):
        for path in list(files_on(board.flash)):
            if path != "update.json":
                (board.flash / path).unlink()
        put_old_firmware(board)
        opened = 0

        def failing_open(path, mode="r", *args, **kwargs):
            nonlocal opened
            handle = real_open(path, mode, *args, **kwargs)
            if mode == "wb" and str(path).lstrip("/").split(".new")[0] in NEW:
                opened += 1
                if opened == stop_at:
                    handle.write(b"half a fi")
                    handle.close()
                    raise PowerCut()
            return handle

        with monkeypatch.context() as patch:
            patch.setattr(builtins, "open", failing_open)
            imports_from_flash(board, patch)
            with pytest.raises(PowerCut):
                for _ in install():
                    pass
        left = files_on(board.flash)
        lost |= {path for path in OLD.keys() & NEW.keys() if left.get(path) not in (OLD[path], NEW[path])}
    return lost


@pytest.mark.parametrize("url", [USUAL_URL, URL])
def test_an_update_that_stops_partway_loses_no_file(board, monkeypatch, url):
    serve_updates(board, make_build(board.tmp, "build", NEW))
    (board.flash / "update.json").write_bytes(board.served[url])
    update = this_updater()

    assert files_that_can_be_lost(board, monkeypatch, update.write_files if url == USUAL_URL else update.write_stream) == set()


@pytest.mark.parametrize("updater", UPDATERS, ids=lambda path: path.stem)
def test_no_released_updater_loses_a_file_when_it_stops_partway(board, monkeypatch, updater):
    """Those updaters delete a file before writing it. The usual update file works around that."""
    serve_updates(board, make_build(board.tmp, "build", NEW))
    (board.flash / "update.json").write_bytes(board.served[USUAL_URL])

    assert files_that_can_be_lost(board, monkeypatch, load(updater, "old_update").write_files) == set()


def test_updater_does_not_load_the_rsa_package():
    """It takes about as much RAM as a Pico W has to spare."""
    source = (REPO_ROOT / "src" / "common" / "update.py").read_text()
    assert "import rsa" not in source and "from rsa" not in source


def test_usual_update_file_frees_the_signature_code_an_older_updater_left(board, monkeypatch):
    serve_updates(board, make_build(board.tmp, "build", NEW))
    put_old_firmware(board)
    imports_from_flash(board, monkeypatch)
    old = load(REPO_ROOT / "dev" / "tests" / "data" / "updaters" / "2_0_4.py", "old_update")
    list(old.download_update(USUAL_URL))
    for name in ("rsa", "rsa.pkcs1"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    steps = old.write_files()
    assert next(steps)["log"] == "Writing /confirm_compatibility.py"
    # by the second file the first one has run, and nothing has been replaced yet
    next(steps)
    assert not rsa_loaded()
    assert files_on(board.flash).items() >= OLD.items()


@pytest.mark.parametrize("system", ["classic", "data_east", "em", "sys11", "whitestar", "wpc"])
def test_every_board_reads_the_pointer_to_the_compressed_update(system):
    config = load(REPO_ROOT / "src" / system / "systemConfig.py", f"{system}_config")
    assert config.vectorSystem == system
    assert config.updatesURL == f"http://software.warpedpinball.com/vector/{system}/latest-v2.json"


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


@pytest.mark.parametrize("updater", UPDATERS, ids=lambda path: path.stem)
def test_every_released_updater_still_installs_the_usual_update_file(board, monkeypatch, updater):
    """A board on any release since 1.0.0 is given the usual update file and ends up on the new files."""
    build_dir = make_build(board.tmp, "build", NEW)
    put_old_firmware(board)
    serve_updates(board, build_dir)
    imports_from_flash(board, monkeypatch)
    # hardware the early updaters look for before they accept an update
    monkeypatch.setitem(sys.modules, "SPI_Store", types.SimpleNamespace(sflash_driver_init=lambda: None, sflash_is_on_board=True))
    monkeypatch.setitem(sys.modules, "machine", types.SimpleNamespace(Pin=mock.MagicMock(return_value=types.SimpleNamespace(value=lambda: False))))
    old = load(updater, "old_update")

    # the steps of that release's apply_update, short of checking the signature and restarting
    for _ in old.download_update(USUAL_URL):
        pass
    if hasattr(old, "validate_compatibility"):
        old.validate_compatibility()
    for _ in old.write_files():
        pass

    assert files_on(board.flash) == NEW
