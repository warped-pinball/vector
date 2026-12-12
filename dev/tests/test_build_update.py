"""An update built by dev/build_update.py is one the board will accept.

The board checks two things before it applies an update: the sha256 of
everything above the last line matches the one on it, and the signature on
that hash verifies against its public key. Both are checked here with the
board's own code (src/common/update.py and its rsa package), against a key
made for the test.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from dev.build_update import build_bridge_file, build_stream_file, build_update_file, resolve_build_dir

REPO_ROOT = Path(__file__).resolve().parents[2]


def board_update_module():
    sys.path.insert(0, str(REPO_ROOT / "src" / "common"))
    try:
        spec = importlib.util.spec_from_file_location("board_update", REPO_ROOT / "src" / "common" / "update.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from rsa.key import PublicKey
        from rsa.pkcs1 import VerificationError, verify
    finally:
        sys.path.remove(str(REPO_ROOT / "src" / "common"))
    return module, PublicKey, verify, VerificationError


@pytest.fixture
def signed_update(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_path = tmp_path / "key.pem"
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    build_dir = tmp_path / "build" / "sys11"
    (build_dir / "web").mkdir(parents=True)
    (build_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (build_dir / "web" / "index.html").write_text("<p>hi</p>\n", encoding="utf-8")

    output = tmp_path / "update.json"
    build_update_file(
        build_dir=resolve_build_dir(str(tmp_path / "build"), "sys11"),
        output_file=str(output),
        version="9.9.9",
        private_key_path=str(key_path),
        target_hardware="sys11",
    )
    # the same update in the compressed format, and the bridge file that leads to it
    (build_dir / "update.mpy").write_bytes(b"updater")
    sha256 = build_stream_file(str(build_dir), str(tmp_path / "update.bin"), "9.9.9", str(key_path), "sys11")
    build_bridge_file(str(build_dir), str(tmp_path / "update.bridge.json"), "9.9.9", str(key_path), "sys11", "http://example/update.bin", sha256)
    return output, key.public_key().public_numbers()


def test_resolve_build_dir_takes_the_build_root(tmp_path):
    (tmp_path / "build" / "sys11").mkdir(parents=True)
    assert Path(resolve_build_dir(str(tmp_path / "build"), "sys11")) == tmp_path / "build" / "sys11"


def test_board_accepts_the_signed_update(signed_update):
    output, numbers = signed_update
    board, PublicKey, verify, _ = board_update_module()

    calculated, expected, signature = board.get_check_data(str(output))

    assert calculated == expected
    assert verify(calculated, signature, PublicKey(n=numbers.n, e=numbers.e)) == "SHA-256"


def test_board_rejects_a_tampered_update(signed_update):
    output, numbers = signed_update
    board, PublicKey, verify, VerificationError = board_update_module()
    text = output.read_text(encoding="utf-8")
    assert text.count("9.9.9") == 1
    output.write_text(text.replace("9.9.9", "9.9.8"), encoding="utf-8")

    calculated, expected, signature = board.get_check_data(str(output))

    assert calculated != expected
    with pytest.raises(VerificationError):
        verify(calculated, signature, PublicKey(n=numbers.n, e=numbers.e))


def test_update_carries_every_file_and_the_target(signed_update):
    output, _ = signed_update
    lines = output.read_text(encoding="utf-8").splitlines()

    meta = json.loads(lines[0])
    assert meta.get("version") == "9.9.9"
    body = "\n".join(lines[1:-1])
    assert "main.py" in body and "web/index.html" in body
    assert set(json.loads(lines[-1])) == {"sha256", "signature"}


@pytest.mark.parametrize("name", ["update.bin", "update.bridge.json"])
def test_board_accepts_the_signed_compressed_update_and_bridge_file(signed_update, name):
    output, numbers = signed_update
    board, PublicKey, verify, _ = board_update_module()

    calculated, expected, signature = board.get_check_data(str(output.parent / name))

    assert calculated == expected
    assert verify(calculated, signature, PublicKey(n=numbers.n, e=numbers.e)) == "SHA-256"


def test_bridge_file_names_the_compressed_update_it_was_built_with(signed_update):
    output, _ = signed_update
    board, _, _, _ = board_update_module()
    following = json.loads((output.parent / "update.bridge.json").read_text().splitlines()[0])["next"]

    calculated, _, _ = board.get_check_data(str(output.parent / "update.bin"))

    assert following == {"url": "http://example/update.bin", "sha256": calculated.hex()}
