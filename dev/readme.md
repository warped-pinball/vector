# Development Setup

These scripts build and deploy Vector to a Raspberry Pi Pico.

## Environment

Vector requires Python 3 and the `mpy-cross` and `mpremote` tools.

### Using `venv`

```bash
python3 -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows (Git Bash)
source .venv/Scripts/activate
pip install -r dev/requirements.txt
pre-commit install
```

### Using Conda

```bash
conda create -n vector python=3
conda activate vector
pip install -r dev/requirements.txt
pre-commit install
```

## Build and Flash

Run the `sync.py` script from the repository root. Pass the target hardware (`sys11`, `wpc`, `em`, or `auto`) as the first argument and optionally the Pico serial port as the second argument.

```bash
python dev/sync.py sys11 /dev/ttyACM0
```

The script builds the project, wipes the Pico, copies the files and connects to the REPL.

To automatically detect and flash all connected boards, run:

```bash
python dev/sync.py auto
```
Additional Parameters:

| Option | Description |
|--------|-------------|
| `--test-data` | Syncs test_data.json to the board (overwrites data) |

Each board is identified, firmware for each hardware platform is built once,
and all boards are flashed in parallel. Build artifacts are always written to
`build/<hardware>` so individual builds do not interfere with one another.
When more than one board is flashed, build and flash logs are suppressed and
progress updates in place starting at `0 of N boards complete` with a small
ellipsis animation until all boards finish.

## Automatic Configuration

Create a `dev/config.json` file so the sync script can configure Wi‑Fi and game settings automatically:

```json
{
  "ssid": "Your WiFi SSID",
  "password": "Your WiFi Password",
  "gamename": "GenericSystem11",
  "Gpassword": "Your admin password"
}
```

> [!TIP]
> Optionally, if you create a `dev/config_{system}.json` (`wpc`,`sys11`,`em`), it will use that config instead. Useful if you find yourself flashing different machine system versions often.

Save the file with your values before running `sync.py`.

## Building Update Packages

To generate an over‑the‑air update file run:

```bash
python dev/build_update.py --version 1.2.3 --target_hardware sys11
```
The script packages files from `build/<hardware>` by default and writes
`update.json` to the repository root. Supplying `--build-dir` is optional; if
you point it at the root `build` directory the script automatically selects the
appropriate hardware subfolder.

### The compressed update

Every build also publishes the same update in a smaller format:

```bash
python dev/build_update.py --version 1.2.3 --target_hardware sys11 \
  --stream-output update.bin
```

`update.bin` is three parts: a header line of JSON, one deflate stream, and
the signature line. Unpacked, the stream is a line for every file (path, size
and CRC-32), a blank line, then the bytes of each file in that order. It is
bare deflate, without zlib's header and checksum. A board checks the
signature, decompresses the stream straight onto its flash, so it needs room
for the compressed file only, and then reads every file back and compares it
with its CRC-32. The stream uses a 512 byte window (`WINDOW_BITS` in
`dev/build_update.py`), which is what the board holds in RAM; the header says
which window the stream needs, so that can change without a new updater on
the boards. It always holds the whole build, because installing it removes
every file it does not list.

The updater tells the two formats apart by the file's first line, so a board
takes either from the same update link. The site lists them in separate
files: `latest.json` names the usual `update.json` and `latest-v2.json` names
`update.bin`. Boards read `latest.json` (`updatesURL` in each
`src/<system>/systemConfig.py`); moving them to the compressed update means
pointing that at `latest-v2.json`. To try it before then, give a board the
`.bin` address as a developer build.

`dev/tests/test_update_install.py` installs both formats on a stand-in for
the board's flash, and runs the updater of every release since 1.0.0 (kept in
`dev/tests/data/updaters`) on the usual update file.

## Flash and RAM report

Every pull request that touches the firmware gets one comment saying what it
costs, per target and per Pico:

- **Flash**, from the *Size report* workflow: the firmware as it sits on the
  board's filesystem in 4 KB blocks, the change against the base, and how much
  room is left for a board to download an update next to the firmware it is
  running. Run it by hand with:

  ```bash
  python dev/ci/size_report.py build --src . --out /tmp/head
  python dev/ci/size_report.py report --head /tmp/head
  ```

- **RAM**, from the HIL bench, because only a real board can say: heap in use
  after boot and the largest free block, each against what main measured. The
  flash each board reports is checked against the estimate.

`dev/ci/boards.json` holds the flash size of each Pico, as read off the bench
boards.
