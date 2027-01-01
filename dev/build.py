#! /usr/bin/env python3

import argparse
import base64
import hashlib
import gzip
import json
import zlib
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time

BUILD_DIR_DEFAULT = "build"
SOURCE_DIR_DEFAULT = "src"
MPY_CROSS = "mpy-cross"


def run_esbuild(args: list[str]) -> str:
    """Run esbuild and return what it wrote. It comes from dev/package.json;
    the first build installs it with npm ci (npm itself comes from
    dev/requirements.txt, so there is no Node to install by hand)."""
    dev_dir = os.path.dirname(os.path.abspath(__file__))
    esbuild = os.path.join(dev_dir, "node_modules", ".bin", "esbuild.cmd" if os.name == "nt" else "esbuild")
    if not os.path.exists(esbuild):
        print("Installing the web build tools (npm ci)...")
        subprocess.run("npm ci --no-audit --no-fund", shell=True, check=True, cwd=dev_dir)
    result = subprocess.run([esbuild, "--minify", "--target=es2020", "--charset=utf8", "--log-level=warning"] + args, check=True, capture_output=True, text=True, encoding="utf-8")
    return result.stdout


def remove_tree(path: str) -> None:
    """shutil.rmtree that also removes read-only entries. Windows can mark
    folders read-only (src/common/web/js often is), copytree carries the flag
    into the build, and then rmtree cannot delete them."""

    def clear_read_only(func, target, _error):
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=clear_read_only)
    else:
        shutil.rmtree(path, onerror=clear_read_only)


def get_directory_size(path: str) -> tuple[int, int]:
    total_size = 0
    file_system_block_size = 4096
    space_lost_to_blocks = 0
    for dirpath, _, filenames in os.walk(path):
        for filename in filenames:
            filepath = os.path.join(dirpath, filename)
            if os.path.exists(filepath):
                file_size = os.path.getsize(filepath)
                number_of_blocks = math.ceil(file_size / file_system_block_size)
                true_size = number_of_blocks * file_system_block_size
                space_lost_to_blocks += true_size - file_size
                total_size += true_size
    return total_size, space_lost_to_blocks


def step_report(func):
    """Decorator that prints timing and size info for each step."""

    def wrapper(*args, **kwargs):
        print(f"\nRunning step: {func.__name__}")
        original_size, _ = get_directory_size(args[0].build_dir)
        start_time = time.time()

        func(*args, **kwargs)

        elapsed_time = time.time() - start_time
        print(f"Step completed in {elapsed_time:.2f} seconds.")
        total_size, file_system_loss = get_directory_size(args[0].build_dir)
        print(f"Total size of files in build directory: {total_size / 1024:.2f} KB")
        print(f"Space lost to file system blocks: {file_system_loss / 1024:.2f} KB")
        diff = total_size - original_size
        if original_size:
            perc = (diff / original_size) * 100
            print(f"Size difference: {diff / 1024:.2f} KB ({perc:.2f}%)")
        print("-" * 40)

    wrapper.__wrapped__ = func  # the step alone, without the report
    return wrapper


class Builder:
    def __init__(self, build_dir, source_dir, target_hardware="sys11"):
        self.build_dir = build_dir
        self.source_dir = source_dir
        self.target_hardware = target_hardware
        self.release_key = None  # the fake board (dev/web_dev.py) signs with a key of its own

    @step_report
    def copy_files_to_build(self):
        """Copy all files from source_dir to build_dir."""
        print("Copying files to build directory...")
        if os.path.exists(self.build_dir):
            remove_tree(self.build_dir)

        common_src = os.path.join(self.source_dir, "common")
        shutil.copytree(common_src, self.build_dir)

        sys_src_path = os.path.join(self.source_dir, self.target_hardware)
        for root, dirs, files in os.walk(sys_src_path):
            rel_path = os.path.relpath(root, sys_src_path)
            dest_dir = os.path.join(self.build_dir, rel_path)
            if not os.path.exists(dest_dir):
                os.makedirs(dest_dir)
            for file in files:
                src_file = os.path.join(root, file)
                dest_file = os.path.join(dest_dir, file)
                shutil.copy2(src_file, dest_file)

    @step_report
    def compile_py_files(self):
        """Compile .py files to .mpy bytecode, handling boot.py and main.py specially."""
        print("Compiling .py files to .mpy...")
        boot_py = os.path.join(self.build_dir, "boot.py")
        main_py = os.path.join(self.build_dir, "main.py")
        if os.path.exists(boot_py):
            os.rename(boot_py, os.path.join(self.build_dir, "mboot.py"))
        if os.path.exists(main_py):
            os.rename(main_py, os.path.join(self.build_dir, "mmain.py"))

        for root, dirs, files in os.walk(self.build_dir):
            for file in files:
                # skip Python files whose base name ends with "viper"
                if file.endswith(".py"):
                    name_noext = os.path.splitext(file)[0]
                    if name_noext.lower().endswith("viper"):
                        # leave the .py file in place and skip compiling
                        print(f"Skipping viper file: {os.path.join(root, file)}")
                        continue
                    py_file = os.path.join(root, file)
                    cmd = f"{MPY_CROSS} -O3 {py_file}"
                    result = subprocess.run(cmd, shell=True)
                    if result.returncode != 0:
                        print(f"Error compiling {py_file}")
                        sys.exit(1)
                    os.remove(py_file)

        # Recreate boot.py and main.py to import .mpy
        mboot_mpy = os.path.join(self.build_dir, "mboot.mpy")
        if os.path.exists(mboot_mpy):
            with open(os.path.join(self.build_dir, "boot.py"), "w") as f:
                f.write("import mboot\n")

        mmain_mpy = os.path.join(self.build_dir, "mmain.mpy")
        if os.path.exists(mmain_mpy):
            with open(os.path.join(self.build_dir, "main.py"), "w") as f:
                f.write("import mmain\n")

    @step_report
    def bundle_web(self):
        """Turn build/web into one page: index.html with the stylesheet, the
        scripts and the logo inside it.

        The sources stay separate files under src/*/web. A system's own files
        were already laid over the common ones by copy_files_to_build, which
        is how EM gets its own js/system.js and admin sections. esbuild follows
        the imports from js/app.js, so only what a system uses is in its page.
        """
        print("Bundling web files...")
        web_dir = os.path.join(self.build_dir, "web")
        if not os.path.isdir(web_dir):
            print("No 'web' directory found in build_dir; skipping.")
            return

        # the page checks release notes against the same public key as the board
        key = self.release_key or re.search(r"\bn=(\d+)", self.read_file(os.path.join(self.source_dir, "common", "update.py"))).group(1)
        script = run_esbuild([os.path.join(web_dir, "js", "app.js"), "--bundle", "--format=iife", "--loader:.svg=text", f'--define:RELEASE_KEY="{key}"'])
        # the stylesheet's font goes into the page with it
        style = run_esbuild([os.path.join(web_dir, "css", "app.css"), "--bundle", "--loader:.woff2=dataurl"])

        index_path = os.path.join(web_dir, "index.html")
        page = self.read_file(index_path)
        # collapse the template's own indentation and comments
        page = re.sub(r"<!--.*?-->", "", page, flags=re.S)
        page = re.sub(r">\s+<", "><", page).strip()
        # a literal </script> inside the script would end it early
        script = script.strip().replace("</script", "<\\/script")
        # The page may run this one script and nothing else, and may only talk
        # to the board it came from. Text that gets onto the page by mistake
        # (a player's name, a network's name) can then never run as code or
        # send the saved admin password anywhere.
        policy = "; ".join(
            (
                "default-src 'none'",
                "script-src 'sha256-" + base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() + "'",
                "style-src 'unsafe-inline'",
                "img-src 'self' data: blob: https:",
                "font-src data:",
                "frame-src https://www.youtube-nocookie.com",  # the video on About
                "connect-src 'self'",
                "manifest-src 'self'",
                "base-uri 'none'",
                "form-action 'none'",
            )
        )
        for tag, content in (
            (r'<meta name="content-security-policy"[^>]*>', f'<meta http-equiv="Content-Security-Policy" content="{policy}">'),
            (r'<link[^>]*href="css/app\.css"[^>]*>', f"<style>{style.strip()}</style>"),
            (r'<script[^>]*src="js/app\.js"[^>]*></script>', "<script>" + script + "</script>"),
        ):
            page, found = re.subn(tag, lambda match: content, page)
            if found != 1:
                raise ValueError(f"index.html must have exactly one tag matching {tag}")
        self.write_file(index_path, page)

        for folder in ("js", "css", "svg", "fonts"):
            remove_tree(os.path.join(web_dir, folder))

    def validate_linkto_references(self, config_dir):
        """Validate LinkTo references in JSON config files before combining."""
        configs = {}

        # Load all JSON files
        for root, dirs, files in os.walk(config_dir):
            for file in files:
                if file.endswith(".json"):
                    file_path = os.path.join(root, file)
                    with open(file_path, "r") as f:
                        data = json.load(f)
                    file_name = os.path.splitext(file)[0]
                    configs[file_name] = data

        # Validate LinkTo references
        link_count = 0
        errors = []

        for filename, data in configs.items():
            if isinstance(data.get("GameInfo"), dict) and "LinkTo" in data["GameInfo"]:
                link_count += 1
                target = data["GameInfo"]["LinkTo"]

                # Check target exists
                if target not in configs:
                    errors.append(f"ERROR: {filename} links to {target}, but {target}.json not found")
                    continue

                # Check target doesn't have LinkTo (no chaining)
                target_data = configs[target]
                if isinstance(target_data.get("GameInfo"), dict) and "LinkTo" in target_data["GameInfo"]:
                    errors.append(f"ERROR: {filename} links to {target}, but {target} also contains LinkTo (chaining not allowed)")

        # Report results
        if errors:
            print("LinkTo validation failed:")
            for error in errors:
                print(f"  {error}")
            raise ValueError(f"Found {len(errors)} LinkTo validation error(s)")

        if link_count > 0:
            print(f"Validated {link_count} LinkTo reference(s) - all valid")

    @step_report
    def combine_json_configs(self):
        """Combine JSON files in build/config into a deflate-compressed all.jsonl.z file."""
        print("Combining JSON config files...")
        config_dir = os.path.join(self.build_dir, "config")
        if not os.path.isdir(config_dir):
            print("No 'config' directory found; skipping.")
            return

        # Validate LinkTo references before combining
        self.validate_linkto_references(config_dir)

        output_path = os.path.join(config_dir, "all.jsonl.z")
        compressor = zlib.compressobj(level=9, wbits=8)
        with open(output_path, "wb") as outfile:
            for root, dirs, files in os.walk(config_dir):
                for file in files:
                    if file.endswith(".json"):
                        file_path = os.path.join(root, file)
                        with open(file_path, "r") as f:
                            data = json.load(f)
                        file_name = os.path.splitext(file)[0]
                        line = f"{file_name}{json.dumps(data, separators=(',',':'))}\n"
                        outfile.write(compressor.compress(line.encode("utf-8")))
                        os.remove(file_path)
            outfile.write(compressor.flush())

    @step_report
    def zip_files(self):
        """gzip applicable files in build/web."""
        print("Zipping web files...")
        web_dir = os.path.join(self.build_dir, "web")
        if not os.path.isdir(web_dir):
            print("No 'web' directory found; skipping zip step.")
            return

        self.gzip_directory(web_dir)

    def gzip_directory(self, directory):
        print(f"Gzipping files in {directory}...")
        for root, dirs, files in os.walk(directory):
            for file in files:
                if file.endswith(".gz"):
                    # Skip existing gzip files
                    continue
                file_path = os.path.join(root, file)
                with open(file_path, "rb") as f:
                    content = f.read()

                gz_path = file_path + ".gz"

                # Replicate the "-n" effect from the CLI by setting a fixed timestamp
                # This is required to ensure the gzip files are
                # byte-for-byte identical to get matching checksums
                zipper = gzip.GzipFile(gz_path, "wb", compresslevel=9, mtime=0)
                zipper.write(content)
                zipper.close()

                os.remove(file_path)

    def read_file(self, filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()

    def write_file(self, filepath, content):
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)


def main():
    parser = argparse.ArgumentParser(description="Build the project into a specified build directory.")
    parser.add_argument("--build-dir", default=BUILD_DIR_DEFAULT, help="Path to the build directory")
    parser.add_argument("--source-dir", default=SOURCE_DIR_DEFAULT, help="Path to the source directory")
    parser.add_argument(
        "--target_hardware",
        default="sys11",
        help="Target system for the build (e.g., data_east, sys11, whitestar, wpc, em, etc.)",
    )
    args = parser.parse_args()

    if args.build_dir == BUILD_DIR_DEFAULT:
        args.build_dir = os.path.join(args.build_dir, args.target_hardware)

    builder = Builder(args.build_dir, args.source_dir, args.target_hardware)

    # Run build steps in sequence
    builder.copy_files_to_build()
    builder.compile_py_files()
    builder.bundle_web()
    builder.combine_json_configs()
    builder.zip_files()

    # Potentially create a final zip or artifact of the entire build_dir here
    # e.g., shutil.make_archive("my_build_artifact", "zip", args.build_dir)

    print("Build complete.")


if __name__ == "__main__":
    main()
