#!/usr/bin/env python3

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

BUILD_DIR = "build"
SOURCE_DIR = "src"
OUTPUT_FILE = "update.json"

# The compressed update is packed with a window of 2**WINDOW_BITS bytes, which
# is what a board has to hold in RAM to unpack it. The stream records it, so
# changing it here needs no new updater on the boards.
WINDOW_BITS = 9

# The name a bridge file installs the updater under, beside an old board's own.
BRIDGE_MODULE = "update_v2"


def all_combos(pico_list, micropython_list):
    return [{"pico": pico, "micropython": mp} for pico in pico_list for mp in micropython_list]


compatible_configurations = {
    "sys11": all_combos(["1w"], ["1.24.1.", "1.23.0.preview"]) + all_combos(["2w"], ["1.25.0.", "1.26.0.preview"]),
    "wpc": all_combos(["2w"], ["1.25.0.", "1.26.0.preview"]),
    "em": all_combos(["2w"], ["1.26.0.preview"]),
    "data_east": all_combos(["2w"], ["1.25.0.", "1.26.0.preview"]),
    "whitestar": all_combos(["2w"], ["1.25.0.", "1.29.0."]),
    "classic": all_combos(["2w"], ["1.25.0.", "1.26.0.preview"]),
}


def resolve_build_dir(build_dir: Optional[str], target_hardware: str) -> str:
    """Return the build directory for *target_hardware*.

    ``build_dir`` may point to the root ``build`` directory. In that case the
    hardware-specific subdirectory is appended automatically.
    """

    path = Path(build_dir) if build_dir else Path(BUILD_DIR) / target_hardware
    if path.name == BUILD_DIR:
        path = path / target_hardware
    return str(path)


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> str:
    """
    Calculate a single CRC16-CCITT (0x1021) in hex-string form (uppercase).
    """
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ 0x1021
            else:
                crc <<= 1
            crc &= 0xFFFF
    return "{:04X}".format(crc)


def get_file_contents(file_path: str) -> bytes:
    with open(file_path, "rb") as f:
        return f.read()


def build_update_metadata(target_hardware: str, version: str) -> dict:
    hardware_metadata = compatible_configurations.get(target_hardware, {})
    if not hardware_metadata:
        raise ValueError(f"Unsupported target hardware: {target_hardware}")

    # combine the default metadata with hardware-specific metadata
    meta_data = {
        "update_file_format": "1.0",
        "downgradable_to": ["1.0.0"],
        "version": version,
        # This is the list of all hardware that was sold with software that checks for compatibility this way
        # It's now kept only to ensure those boards can update directly to the latest version
        "supported_hardware": ["vector_v4", "vector_v5", "wpc_vector_v1"],
        # We simply list all the micropython versions that are supported by the target hardware and not specific combinations of hardware/micropython
        # Since this is only checked by old versions of the update code the real "check" is done in the confirm_compatibility.py script
        "micropython_versions": [combo["micropython"] for combo in hardware_metadata],
    }

    return json.dumps(meta_data, separators=(",", ":"))


def make_file_line(
    file_path: str,
    file_contents: bytes,
    custom_log: Optional[str] = None,
    execute: bool = False,
) -> str:
    """
    Create a single line representing one file's update entry:
        filename + jsonDictionary + base64EncodedFileContents

    Example line:
        some_file.py{"checksum":"ABCD","bytes":1234,"log":"Uploading file"}c29tZSB
    """
    checksum = crc16_ccitt(file_contents)
    file_size = len(file_contents)
    b64_data = base64.b64encode(file_contents).decode("utf-8")

    file_meta = {
        "checksum": checksum,
        "bytes": file_size,
        "log": custom_log if custom_log else f"Uploading {file_path}",
    }
    if execute:
        file_meta["execute"] = True

    meta_json = json.dumps(file_meta, separators=(",", ":"))
    return f"{file_path}{meta_json}{b64_data}"


def build_confirm_compatibility_code(target_hardware: str) -> bytes:
    """
    Build a Micropython script that checks for compatible hardware and micropython versions.
    Return it as raw bytes ready for base64 encoding.
    """
    code = "\n".join(
        [
            "from sys import implementation",
            "pico_strs = {",
            "   'Raspberry Pi Pico W with RP2040': '1w',",
            "   'Raspberry Pi Pico 2 W with RP2350': '2w'",
            "}",
            "pico_version = pico_strs[implementation._machine]",
            "micropython_version = '.'.join([str(i) for i in implementation.version])",
            "try:",
            "    from systemConfig import vectorSystem",
            "except:",
            "    vectorSystem = None",
            "",
            # define all valid hardware/micropython/system combinations
            "pico_and_micropython_pairs = [",
        ]
        + [f"    ({config['pico']!r}, {config['micropython']!r})," for config in compatible_configurations.get(target_hardware, [])]
        + [
            "]",
            "valid = False",
            "for pico, micropython in pico_and_micropython_pairs:",
            "    if pico_version != pico:",
            "        continue",
            "    if micropython_version != micropython:",
            "        continue",
            "    if vectorSystem is None or vectorSystem == {target_hardware!r}:".format(target_hardware=target_hardware),
            "        valid = True",
            "        break",
            "",
            "if not valid:",
            "   raise RuntimeError(f'Hardware / Micropython version / System combination not supported for this update: {pico_version} / {micropython_version} / {vectorSystem}')",
            "",
        ]
    )

    return make_file_line(
        "confirm_compatibility.py",
        code.encode("utf-8"),
        custom_log="Checking update compatibility",
        execute=True,
    )


def build_remove_extra_files_code(build_dir: str) -> bytes:
    """
    Build a Micropython script that removes any file not present in 'build_dir'.
    Return it as raw bytes ready for base64 encoding.
    """
    known_files = []
    for root, _, files in os.walk(build_dir):
        for file_name in files:
            file_path = Path(root) / file_name
            relative_path = os.path.relpath(file_path, build_dir)
            known_files.append("/" + relative_path.replace("\\", "/"))
    # the board is still reading the update while this runs
    known_files.append("/update.json")

    removal_code = "\n".join(
        [
            "import os",
            "",
            f"known_files={known_files}",
            "def rm_walk(top):",
            "    try:",
            "        entries = os.listdir(top)",
            "    except OSError:",
            "        return",
            "    for entry in entries:",
            "        path=top + '/' + entry if top != '/' else '/' + entry",
            "        try:",
            "            if os.stat(path)[0] & 0x4000:  # directory check",
            "                rm_walk(path)",
            "            elif path not in known_files:",
            "                print('Removing', path)",
            "                os.remove(path)",
            "        except OSError:",
            "            continue",
            "rm_walk('/')",
        ]
    )
    return make_file_line(
        "remove_extra_files.py",
        removal_code.encode("utf-8"),
        custom_log="Removing extra files from previous versions",
        execute=True,
    )


def build_remove_update_file_code() -> bytes:
    """
    Build a Micropython script that removes the update file itself. This is used at the end of the update process to clean up.
    Return it as raw bytes ready for base64 encoding.
    """
    code = "\n".join(
        [
            "import os",
            "try:",
            "    os.remove('/update.json')",
            "except OSError:",
            "    pass",
        ]
    )
    return make_file_line(
        "remove_update_file.py",
        code.encode("utf-8"),
        custom_log="Cleaning up update file",
        execute=True,
    )


def sign_data(data: bytes, private_key_path: Optional[str]) -> (str, str):
    """
    Compute the SHA256 over 'data'.
    If private_key_path is provided, sign that hash using the private key.
    Returns (sha256_hex, signature_b64).
    """
    sha256_digest = hashlib.sha256(data).digest()
    sha256_hex = hashlib.sha256(data).hexdigest()

    if private_key_path:
        with open(private_key_path, "rb") as key_file:
            private_key = serialization.load_pem_private_key(key_file.read(), password=None)
        signature = private_key.sign(sha256_digest, padding.PKCS1v15(), hashes.SHA256())
        signature_b64 = base64.b64encode(signature).decode("utf-8")
        return (sha256_hex, signature_b64)
    else:
        return (sha256_hex, "NOT_ENCRYPTED")


def build_update_file(
    build_dir: str,
    output_file: str,
    version: str,
    private_key_path: Optional[str],
    target_hardware: str = "sys11",
    tiny: bool = False,
):
    """
    1) Create one JSON line of metadata at the top.
    2) Then a line per file in 'build_dir' (plus remove_extra_files.py).
    3) Finally one line containing {"sha256": "...", "signature": "..."} at the bottom.

    When ``tiny`` is True only ``update.mpy`` is included instead of all files.
    """

    build_dir_path = Path(build_dir)

    # confirm that the build_dir exists and is a directory that does not contain hardware-specific subdirectories
    subdirs = {p.name for p in build_dir_path.iterdir() if p.is_dir()}
    if any(name in compatible_configurations for name in subdirs):
        raise ValueError("build_dir must point to a hardware-specific subdirectory like 'build/sys11'")

    file_lines = [
        build_update_metadata(target_hardware, version),
        build_confirm_compatibility_code(target_hardware),
    ]

    if tiny:
        update_file_path = build_dir_path / "update.mpy"
        file_lines.append(
            make_file_line("update.mpy", get_file_contents(update_file_path), custom_log=f"Uploading {update_file_path}"),
        )
    else:
        # remove extra files
        file_lines.append(build_remove_extra_files_code(build_dir))

        # update files
        for root, _, files in os.walk(build_dir_path):
            for file_name in sorted(files):
                file_path = Path(root) / file_name
                relative_path = os.path.relpath(file_path, build_dir_path).replace("\\", "/")
                file_lines.append(make_file_line(relative_path, get_file_contents(str(file_path))))

    # remove update file at the end of the process
    file_lines.append(build_remove_update_file_code())

    # Sign everything except the signature line:
    # Concatenate metadata_line plus all file_lines with newlines in between.
    update_body = "\n".join(file_lines)
    sha256_hex, signature_b64 = sign_data(update_body.encode("utf-8"), private_key_path)

    signature_line = json.dumps({"sha256": sha256_hex, "signature": signature_b64}, separators=(",", ":"))

    # Final output: top line is metadata, then all file lines, then signature line
    final_output = "\n".join(file_lines + [signature_line]) + "\n"

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(final_output)


def signed(body: bytes, private_key_path: Optional[str]) -> bytes:
    """`body` with the line the board checks it against: its sha256 and that hash's signature."""
    sha256_hex, signature_b64 = sign_data(body, private_key_path)
    return body + b"\n" + json.dumps({"sha256": sha256_hex, "signature": signature_b64}, separators=(",", ":")).encode() + b"\n"


def build_stream_file(
    build_dir: str,
    output_file: str,
    version: str,
    private_key_path: Optional[str],
    target_hardware: str = "sys11",
) -> str:
    """Write the update for one target and return its sha256.

    A header line of JSON, then every file of the build as raw bytes in one
    zlib stream (src/common/update.py write_stream reads it and documents the
    layout), then the signature line.
    """
    import zlib

    build_dir_path = Path(build_dir)

    # confirm that the build_dir exists and is a directory that does not contain hardware-specific subdirectories
    subdirs = {p.name for p in build_dir_path.iterdir() if p.is_dir()}
    if any(name in compatible_configurations for name in subdirs):
        raise ValueError("build_dir must point to a hardware-specific subdirectory like 'build/sys11'")
    if target_hardware not in compatible_configurations:
        raise ValueError(f"Unsupported target hardware: {target_hardware}")

    header = {
        "update_file_format": "2.0",
        "version": version,
        "system": target_hardware,
        "compatible": [[c["pico"], c["micropython"]] for c in compatible_configurations[target_hardware]],
        "window_bits": WINDOW_BITS,
    }

    files = sorted(p for p in build_dir_path.rglob("*") if p.is_file())
    names = ["/" + p.relative_to(build_dir_path).as_posix() for p in files]
    packer = zlib.compressobj(9, zlib.DEFLATED, WINDOW_BITS)
    packed = packer.compress("".join(name + "\n" for name in names).encode() + b"\n")
    for path in files:
        content = path.read_bytes()
        packed += packer.compress(f"{len(content)}\n".encode() + content)
    packed += packer.flush()

    update = signed(json.dumps(header, separators=(",", ":")).encode() + b"\n" + packed, private_key_path)
    Path(output_file).write_bytes(update)
    return json.loads(update.rstrip().rsplit(b"\n", 1)[1])["sha256"]


def build_bridge_file(
    build_dir: str,
    output_file: str,
    version: str,
    private_key_path: Optional[str],
    target_hardware: str,
    next_url: str,
    next_sha256: str,
    fallback_url: Optional[str] = None,
):
    """Write the file that takes a board on the old updater to the update at `next_url`.

    It is in the old format, the only one those boards read: a metadata line,
    then one line per file. It installs the new updater beside the old one and
    runs its bridge(), which downloads and installs the real update. A board
    already on the new updater reads `next` from the first line and goes
    straight there. This is what a release's update link points at, so one
    link serves every board. `fallback_url` is a second place the same
    update can be downloaded from, tried when `next_url` fails.
    """
    metadata = json.loads(build_update_metadata(target_hardware, version))
    metadata["next"] = {"url": next_url, "sha256": next_sha256}
    if fallback_url:
        metadata["next"]["fallback"] = fallback_url

    lines = [
        json.dumps(metadata, separators=(",", ":")),
        build_confirm_compatibility_code(target_hardware),
        make_file_line(f"{BRIDGE_MODULE}.mpy", get_file_contents(str(Path(build_dir) / "update.mpy")), custom_log="Installing the new updater"),
        make_file_line(
            "install_update.py",
            f"from {BRIDGE_MODULE} import bridge as main\n".encode(),
            custom_log="Downloading and installing the update, this takes a few minutes",
            execute=True,
        ),
        build_remove_update_file_code(),
    ]
    Path(output_file).write_bytes(signed("\n".join(lines).encode("utf-8"), private_key_path))


def main():
    parser = argparse.ArgumentParser(description="Build single-line-per-file update file with minimal overhead.")
    parser.add_argument(
        "--build-dir",
        help="Path to the build directory (defaults to build/<target_hardware>).",
    )
    parser.add_argument("--output", default=OUTPUT_FILE, help="Path to the output file.")
    parser.add_argument("--version", help="Version string (e.g., '0.3.0')", required=True)
    parser.add_argument(
        "--target_hardware",
        default="sys11",
        help="Target system for the update (e.g., data_east, sys11, whitestar, wpc, em, etc.)",
    )
    parser.add_argument("--private-key", help="Path to a PEM-encoded private key for signing.")
    parser.add_argument("--tiny", action="store_true", help="Build a tiny update containing only update.mpy.")
    parser.add_argument("--stream-output", help="Also write the compressed update here. Needs --bridge-output and --url.")
    parser.add_argument("--bridge-output", help="The bridge file that takes a board on any updater to the compressed update.")
    parser.add_argument("--url", help="Where the compressed update will be downloaded from, which the bridge file sends boards to.")
    parser.add_argument("--fallback-url", help="A second place the compressed update can be downloaded from, tried when --url fails.")
    args = parser.parse_args()
    if len({bool(args.stream_output), bool(args.bridge_output), bool(args.url)}) != 1:
        parser.error("--stream-output, --bridge-output and --url go together")

    build_dir = resolve_build_dir(args.build_dir, args.target_hardware)
    build_update_file(
        build_dir=build_dir,
        output_file=args.output,
        version=args.version,
        private_key_path=args.private_key,
        target_hardware=args.target_hardware,
        tiny=args.tiny,
    )
    if args.stream_output:
        sha256 = build_stream_file(build_dir, args.stream_output, args.version, args.private_key, args.target_hardware)
        build_bridge_file(build_dir, args.bridge_output, args.version, args.private_key, args.target_hardware, args.url, sha256, args.fallback_url)


if __name__ == "__main__":
    main()
