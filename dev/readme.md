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
  "Gpassword": ""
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

### The compressed update and its bridge file

Every build also publishes the same update in a smaller format, which nothing
points boards at yet:

```bash
python dev/build_update.py --version 1.2.3 --target_hardware sys11 \
  --stream-output update.bin --bridge-output update.bridge.json \
  --url http://example.com/update.bin
```

- `update.bin` is every file of the build as raw bytes in one zlib stream,
  behind a header line of JSON and in front of the signature line. A board
  checks the signature and then decompresses the stream straight onto its
  flash, so it needs room for the compressed file only. The stream uses a 512
  byte window (`WINDOW_BITS` in `dev/build_update.py`), which is what the
  board holds in RAM; the stream itself says which window it needs, so that
  can change without a new updater on the boards. It always holds the whole
  build, because installing it removes every file it does not list.
- `update.bridge.json` is a small file in the usual format, so every release
  since 1.0.0 can read it. A board on an older updater installs the current
  updater from it and runs it, and that downloads and installs the update at
  `--url`. A board whose updater knows the compressed format reads the
  address from the bridge file's first line and goes straight there.
  `--fallback-url` adds a second address for the same file, tried when the
  first fails. A release build uses the site for the first and the GitHub
  release for the second, because the site holds only the latest production
  release, and only once it has been synced.

To try it, give a board the bridge file's address as its update link.
`dev/tests/test_update_install.py` runs the updater of every release since
1.0.0 through a bridge file.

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
