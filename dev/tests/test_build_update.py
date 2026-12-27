"""An update built by dev/build_update.py is one the board will accept.

The board checks two things before it applies an update: the sha256 of
everything above the last line matches the one on it, and the signature on
that hash verifies against its public key. Both are checked here with the
board's own code (src/common/update.py), against a key
made for the test.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from dev.build_update import build_stream_file, build_update_file, resolve_build_dir

REPO_ROOT = Path(__file__).resolve().parents[2]


def board_update_module(modulus):
    """The board's update.py, trusting the key made for the test."""
    spec = importlib.util.spec_from_file_location("board_update", REPO_ROOT / "src" / "common" / "update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._public_key = lambda: modulus
    return module


@pytest.fixture
def signed_update(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_path = tmp_path / "key.pem"
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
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
    # the same update in the compressed format
    build_stream_file(str(build_dir), str(tmp_path / "update.bin"), "9.9.9", str(key_path), "sys11")
    return output, key.public_key().public_numbers().n


def test_resolve_build_dir_takes_the_build_root(tmp_path):
    (tmp_path / "build" / "sys11").mkdir(parents=True)
    assert Path(resolve_build_dir(str(tmp_path / "build"), "sys11")) == tmp_path / "build" / "sys11"


def test_board_accepts_the_signed_update(signed_update):
    output, modulus = signed_update
    board = board_update_module(modulus)

    calculated, expected, signature = board.get_check_data(str(output))

    assert calculated == expected
    assert board._signature_ok(calculated, signature)


def test_board_rejects_a_tampered_update(signed_update):
    output, modulus = signed_update
    board = board_update_module(modulus)
    text = output.read_text(encoding="utf-8")
    assert text.count("9.9.9") == 1
    output.write_text(text.replace("9.9.9", "9.9.8"), encoding="utf-8")

    calculated, expected, signature = board.get_check_data(str(output))

    assert calculated != expected
    assert not board._signature_ok(calculated, signature)


def test_update_carries_every_file_and_the_target(signed_update):
    output, _ = signed_update
    lines = output.read_text(encoding="utf-8").splitlines()

    meta = json.loads(lines[0])
    assert meta.get("version") == "9.9.9"
    body = "\n".join(lines[1:-1])
    assert "main.py" in body and "web/index.html" in body
    assert set(json.loads(lines[-1])) == {"sha256", "signature"}


def test_board_accepts_the_signed_compressed_update(signed_update):
    output, modulus = signed_update
    board = board_update_module(modulus)

    calculated, expected, signature = board.get_check_data(str(output.parent / "update.bin"))

    assert calculated == expected
    assert board._signature_ok(calculated, signature)


def test_board_accepts_only_its_own_keys_signature_over_this_message():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    modulus = key.public_key().public_numbers().n
    board = board_update_module(modulus)

    def sign(signer, pad=None, algorithm=None):
        return signer.sign(b"an update", pad or padding.PKCS1v15(), algorithm or hashes.SHA256())

    good = sign(key)
    assert board._signature_ok(b"an update", good)
    assert not board._signature_ok(b"another update", good)
    assert not board._signature_ok(b"an update", sign(other))
    assert not board._signature_ok(b"an update", sign(key, algorithm=hashes.SHA512()))
    assert not board._signature_ok(b"an update", sign(key, pad=padding.PSS(padding.MGF1(hashes.SHA256()), 32)))
    assert not board._signature_ok(b"an update", good[:-1] + bytes([good[-1] ^ 1]))
    for wrong in (b"", good[:-1], good + b"\0", b"\0" * 256, b"\0" * 255 + b"\1", modulus.to_bytes(256, "big"), b"\xff" * 256):
        assert not board._signature_ok(b"an update", wrong)
