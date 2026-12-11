# HIL Bench — Pi Runner Setup

Sets up a Raspberry Pi with Vector boards attached as a GitHub Actions runner.

Assumes the Pi is assembled, boards are on a powered USB hub, arm64 userland, and the boards
sit on the same VLAN as the Pi. Board detection and flashing use the repo's existing dev
pipeline (`dev/detect_boards.py`, `dev/sync.py`), so there is nothing bench-specific to
configure.

> Raspberry Pi Connect's remote update only works on devices with A/B image support — Pi 4 and
> 5 — so the Zero 2 W can't be provisioned that way. This is a plain script you run on the Pi.

## Setup

**1. Get a registration token** from repo → Settings → Actions → Runners → New self-hosted
runner. Single-use, valid one hour.

**2. On the Pi**, as your normal login user (not root):

```bash
curl -fsSLO https://raw.githubusercontent.com/warped-pinball/vector/main/dev/hil/setup-runner.sh
chmod +x setup-runner.sh

export VECTOR_HIL_WIFI_SSID="your-bench-ssid"
export VECTOR_HIL_WIFI_PASSWORD="your-bench-password"
export RUNNER_TOKEN="paste-from-github"

./setup-runner.sh
```

Credentials go in environment variables so they stay out of the script and out of the repo.
Note they will land in your shell history — `unset RUNNER_TOKEN VECTOR_HIL_WIFI_PASSWORD`
afterwards, or prefix the exports with a space if your shell is set to ignore those.

Takes about five minutes, most of it `pip install` building the dev pipeline. It prompts for
sudo once up front rather than midway through.

If you already have the repo cloned at `~/vector`, run `dev/hil/setup-runner.sh` from there
instead of curling it — the script uses `~/vector` either way.

## What it does

1. Installs `git`, `python3-venv`, `curl`; adds you to `dialout` for serial access; forces the USB
   port to full speed (`dwc_otg.speed=1`, applies after a reboot)
2. Clones (or fetches) the repo into `~/vector` and builds a venv from `dev/requirements.txt`
3. Runs `dev/detect_boards.py` and prints what it found
4. Downloads the Actions runner into `~/actions-runner`, registers it with the `vector-hil` label
5. Writes bench credentials to the runner's `.env`
6. Installs and starts the systemd service, then verifies the unit actually stayed up

It runs as your user and calls `sudo` only where needed — the Actions runner refuses to be
configured as root, and shouldn't run as root regardless.

**Board detection is non-fatal.** A board unplugged or mid-reset prints a warning and setup
continues, rather than aborting over a transient USB state.

**Safe to re-run.** An existing clone is fetched rather than re-cloned, an existing runner
download and registration are left alone, and `.env` is rewritten touching only the
`VECTOR_HIL_*` lines it owns. Re-running is the normal way to refresh WiFi credentials or pull
a newer harness — and after the first time you don't need `RUNNER_TOKEN`, since registration is
skipped once the runner exists.

**The clone is pinned, not floating.** After fetching, the script checks out `origin/$REPO_BRANCH`
(default `main`) as a detached HEAD, so the bench always runs a known ref rather than whatever
was last left checked out. It refuses to run if the clone has uncommitted changes rather than
discarding them — if you've been debugging by hand there, commit, stash, or delete the clone.

Overridable via environment if you need them: `REPO_URL`, `REPO_BRANCH`, `RUNNER_LABELS`,
`RUNNER_VERSION`, `RUNNER_ARCH`.

### On WiFi credentials with unusual characters

The runner reads `.env` line by line, splits on the first `=`, and takes the rest of the line
verbatim ([`Runner.Listener/Program.cs`](https://github.com/actions/runner/blob/v2.336.0/src/Runner.Listener/Program.cs#L179-L197)) —
there is no `EnvironmentFile=` in the generated systemd unit and `runsvc.sh` doesn't source it
either. So spaces, quotes and backslashes in an SSID or password are safe and must **not** be
escaped; quoting would store literal quote characters. A newline is the one value that cannot
be represented, and the script rejects it up front.

### Why not an ephemeral runner

DESIGN.md §9 calls for `--ephemeral`. This script registers a persistent runner instead, which
is a deliberate deviation with a reason: ephemeral runners deregister after every job, so
something has to mint a fresh registration token each time — which means storing a PAT with
`administration: write` on the Pi, readable by the same user that runs job code. That PAT is a
much more valuable secret than the runner's own credentials, which only let you receive jobs.

The trade works because nothing runs on the Pi until a maintainer approves that run
(DESIGN.md §4), and for a fork PR that approval includes reading its diff. Revisit this if runs
ever start without that approval, for example to run fork PRs automatically: at that point
ephemeral runners via JIT config stop being optional.

To re-register against a different repo or token, remove the registration first — the script
deliberately won't do this behind your back:

```bash
cd ~/actions-runner && sudo ./svc.sh uninstall && ./config.sh remove --token <REMOVAL_TOKEN>
```

## Telling the boards apart

Nothing on a board reports what hardware it is. `systemConfig.vectorSystem` is a build-time
constant baked into whatever was last flashed, so `dev/detect_boards.py` tells you what a board
is *running*, not what it is — which is exactly wrong after a mis-flash. `machine.unique_id()`
is the RP2040 chip id: stable per board and survives reflashing, but silent about the system.

Since the bench boards are dedicated, pin them by chip id once and the question goes away.

Blink each board in turn and watch the bench:

```bash
cd ~/vector && PATH="$PWD/.venv/bin:$PATH" .venv/bin/python dev/hil/flash_and_check.py --identify
```

(`$VECTOR_HIL_VENV` is exported by the runner *service*, so it is not set in a login shell —
hence the explicit `.venv` path here.)

Then record what you saw:

```bash
# the value is the whole map - list every board, including ones already correct
sed -i '/^VECTOR_HIL_BOARD_MAP=/d' ~/actions-runner/.env
echo 'VECTOR_HIL_BOARD_MAP=<chip1>=sys11,<chip2>=wpc,<chip3>=data_east,<chip4>=classic' >> ~/actions-runner/.env
cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start
```

Valid targets are the ones with game configs to boot against: `sys11`, `wpc`, `data_east`, `em`, `classic`.
Use the directory name, not the name people say out loud — the Data East board is `data_east`,
not `de` (the harness suggests the right one if you get it wrong, and refuses the run rather
than flashing anything).
The tree also builds `whitestar`, and the bench **cannot** drive it — it has a `systemConfig.py`
and no `config/` directory, so there is nothing to flash and boot. A board wired for it cannot be
mapped until that target has configs; mapping it to a different system would flash the wrong
firmware to real hardware, so the harness refuses it by name. The map must cover *every* board the
harness sees - adding a board to the bench means adding it here, or the run stops with
`VECTOR_HIL_BOARD_MAP is set but does not cover: ...`. That failure (and the other map-related
ones) prints these same instructions, pre-filled with the bench's actual chip ids.

With the map set, `flash_and_check.py` uses it and ignores self-report entirely. Without it,
the harness falls back to self-report but **refuses to flash when two boards claim the same
system**, since that means at least one is running firmware for a system it isn't wired for.

`--inventory-only` prints the chip ids without blinking or flashing anything.

A board in BOOTSEL is covered by the same map. Its ROM bootloader publishes the board's unique
id as the USB serial number, which is the id `machine.unique_id()` reports once firmware is
running, so a board can be recognised and put back without ever being a serial device. If one
ever turns up under two different ids, map both — a spare entry costs nothing.

## Every system, every run

The bench exists to cover `sys11`, `wpc`, `data_east` and `classic`, and a run that quietly
tests three of them still reports green about the fourth. So a missing board fails the run: the boards that are
present are still flashed and checked, and the verdict at the end says which system was absent.

If the bench has genuinely lost a board for a while, say so deliberately rather than letting the
check rot:

```bash
echo 'VECTOR_HIL_REQUIRED_TARGETS=sys11,wpc,data_east' >> ~/actions-runner/.env
cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start
```

Unset, it defaults to all four. `em` is not required yet; add it to `REQUIRED_TARGETS` in
`bench.py` once the bench has an EM board. Set to an empty value, the check is off entirely.

## When it runs

Every push to a PR that is ready for review, fork or not, queues a bench run that waits for a
person to press run; drafts are skipped (DESIGN.md §4). Two repo settings make that work, and a
repo admin sets them once:

1. **Settings → Environments → `hardware-lab`** (create it if missing) → enable **Required
   reviewers** and add whoever may start a bench run.
2. **Settings → Actions → General → Fork pull request workflows** → *Require approval for all
   outside collaborators*. This is what stops a fork from editing the approval out of its copy
   of `hil.yml`.

To start a run: the PR's **HIL / Approve bench run** check → the run page → **Review
deployments** → tick `hardware-lab` → Approve. A new push replaces the waiting run with a new
one. If the Pi is offline, an approved run is cancelled after 15 minutes instead of waiting a
day. The Run workflow button (`workflow_dispatch`) starts a run on any branch with no approval.

## Verify

The runner should show **Idle** under Settings → Actions → Runners with the `vector-hil` label.

End to end, dispatch [`.github/workflows/hil.yml`](../../.github/workflows/hil.yml) with
**stages: `recover`**. That is the cheapest full-path check there is — it proves the runner
picks up jobs and the bench environment reaches them, then prints which recovery rungs this
host can actually use and surveys every board by chip id. It takes under a minute on a healthy
bench and repairs a wedged board on an unhealthy one.

`VECTOR_HIL_VENV` and the `VECTOR_HIL_*` variables are exported into every job from `.env`, so
workflows don't hardcode paths. A missing one fails at the point of use with a message naming
it rather than being pre-flighted separately.

## If something breaks

- **Boards drop off USB, or only some show up** — check `dmesg | grep -c 'FSM NP'`. A large
  count means the Zero 2 W's USB controller is timing out on the hub chain. `setup-runner.sh`
  adds `dwc_otg.speed=1` to `/boot/firmware/cmdline.txt` to force full speed, which fixed it on
  the bench; reboot after running it. `cat /proc/cmdline` shows whether it is in effect.
- **`registration failed`** — almost always an expired token. They last one hour. Get a fresh
  one and re-run.
- **Jobs get OOM-killed** (`dmesg -T | grep -i oom`) — 512 MB is tight on a Zero 2 W.
  `sudo apt install -y zram-tools` gets you compressed swap with no further config.
- **Runner won't start, globalization error** — libicu missing. Re-run
  `~/actions-runner/bin/installdependencies.sh`, or add
  `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` to `~/actions-runner/.env`.
- **`.env` changes have no effect** — it is read at service start.
  `cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start`.
- **`Permission denied` on `/dev/ttyACM*`** — the `dialout` group hasn't taken effect in the
  running service. Reboot, or stop and start the service.
- **You need to tell two boards of the same type apart** — `detect_boards.py` identifies boards
  by querying `systemConfig.vectorSystem`, so port order doesn't matter for distinct board
  types. Only add udev rules if you have two of the same type.

## Running the harnesses by hand

Both take the bench venv on `PATH` — the runner's `.env` provides it inside a job, but a
login shell does not read it:

```bash
cd ~/vector && export PATH="$PWD/.venv/bin:$PATH"

# flash every board and health-check its API (G1/G2)
.venv/bin/python dev/hil/flash_and_check.py

# boot every board against every config it can be flashed with (G3)
.venv/bin/python dev/hil/config_matrix.py

# ...or just the WPC board, first five configs, no reflash
.venv/bin/python dev/hil/config_matrix.py --target wpc --limit 5 --skip-flash
```

A full config matrix is roughly 20–22s per config per board (measured on the bench) and WPC
alone has 63, so budget well over half an hour for an unfiltered run. `--configs`, `--limit` and `--target` are there
to keep an iteration loop short; `--changed-since REF` runs the configs a branch touched
first, which is what the workflow does on a push.

The matrix leaves each board on its generic config when it finishes, including after a
failure, so a run never strands a board on a game config you did not ask for. If a board
stops answering it is abandoned after two consecutive setup failures and the run moves on to
the next board, rather than timing out against a board that is not coming back.

**Never `cat /dev/ttyACM*` to watch a board.** A tty reverts to ECHO-on once every handle is
closed, so a bare `cat` makes the kernel echo the board's own output back into it, and the
board then tries to parse its log lines as USB API requests. Use `stty -F /dev/ttyACM0 raw
-echo 115200` first, or `mpremote connect /dev/ttyACM0 repl`.

## Recovering a wedged board

A board can deadlock with its USB device still enumerated and the firmware gone: the port is
there, `mpremote` opens it, nothing answers. `dev/hil/recover.py` escalates through its
rungs and stops as soon as the board replies. Run it from
the `recover` stage of [`hil.yml`](../../.github/workflows/hil.yml), which runs first on every bench job, or by hand:

```bash
cd ~/vector && PATH="$PWD/.venv/bin:$PATH" .venv/bin/python dev/hil/recover.py
```

The ladder is also a library, not just a script. Every harness runs the **cheap rungs
automatically** against a board that stops answering — inventory drains and power cycles it
(or USB-resets it where power cannot be switched), then probes again — so a board that wedges *after* the recover stage no longer costs
the rest of the run. The reflash rung is deliberately **not** automatic: it is destructive, and
it leaves the board running TrenchCoat's bundled firmware rather than the build under test, so a
matrix that carried on afterwards would be testing the wrong thing and reporting it as if it
were not. That one stays a decision for a person running `recover.py` by hand — or for the
recover stage itself, where `flash_and_check.py` re-flashes everything immediately afterwards.

Before the ladder it deals with the one state none of the rungs can reach: a board in
**BOOTSEL/UF2 mode**. Such a board is not a serial device at all — the ROM bootloader
enumerates as USB mass storage, so `mpremote devs` shows nothing and `lsusb` shows everything,
which is exactly how a healthy bench came to report "no boards found". Every harness now looks
for those boards, identifies each one by the id its bootloader publishes, mounts its drive and
writes the TrenchCoat UF2 for the target the map gives it — after which the board is an ordinary
serial device again and the run carries on. A board the map does not cover is left alone, with
its id and the line to add printed to the job summary: there is no way to guess which system's
firmware it wants, and writing the wrong one is worse than leaving it.

A board can also hang so hard that it drops off USB altogether (the WPC board did on
2026-12-09, for eleven hours). It then has no serial port for any rung to be aimed at, so
`recover.py` writes down which hub socket every healthy board is in
(`~/.cache/vector-hil/hub_ports.json`, or `$VECTOR_HIL_STATE_DIR`), and a mapped board that is
not on USB at all gets that socket power cycled before the survey. Move a board to another
socket whenever you like: one healthy run learns the new place. A socket with a different
device in it is never switched.

It then opens with a report of which rungs this runner can actually use. As measured on the bench
on 2026-12-11:

| rung | state | what it needs |
|---|---|---|
| drain the console | works | serial access, which the `dialout` group already gives |
| power cycle the hub port | works | a hub that switches power per port, and the udev rule below |
| reset the USB device | fallback only | used when the power cycle could not be tried; write access to `/dev/bus/usb/*` |
| reflash via TrenchCoat | works | `udisksctl` to mount the drive, or `picotool` when there isn't one |

The boards are USB bus powered, so cutting a hub port is a genuine cold boot. The hub has to
switch power per port for real: run `uhubctl` and look for `ppps` on the hub's line. The bench
hub (VIA Labs `2109:2817`, 7 ports) does, and each port was checked by watching a board stop
answering on WiFi while it was off. Most hubs do not, whatever they report; the ones that do are
listed at <https://github.com/mvp/uhubctl#compatible-usb-hubs>. This rule lets the runner user
switch ports without sudo:

```
# /etc/udev/rules.d/52-usb.rules
SUBSYSTEM=="usb", DRIVER=="hub|usb", MODE="0664", GROUP="dialout"
SUBSYSTEM=="usb", DRIVER=="hub|usb", RUN+="/bin/sh -c \"chown -f root:dialout $sys$devpath/*port*/disable || true\"", RUN+="/bin/sh -c \"chmod -f 660 $sys$devpath/*port*/disable || true\""
```

then `sudo udevadm trigger --attr-match=subsystem=usb`.

The USB reset comes after the power cycle and only when power could not be switched. A reset
that landed on an RP2350 board in the middle of a boot is what hung the WPC board that night.

`picotool` is the fallback that matters when a board comes back wrong. Copying a UF2 needs the
board's mass storage to work, and a board power-cycled mid-flash can present a drive nothing
will mount — one on this bench came back with a DOS partition table where a bootloader drive
should have a bare filesystem. `picotool` speaks the bootrom's own USB protocol and needs no
drive at all, so `sudo apt install picotool` is worth doing before you need it. It is always
aimed at a single board by USB bus and address, never at whatever it finds first.

The reflash rung hands the board to [TrenchCoat](https://github.com/warped-pinball/trench-coat),
pinned by commit in `dev/hil/trench_coat.py`, which resets into the ROM bootloader, wipes the
flash with `nuke.uf2` and writes the real firmware. It is destructive: run
`dev/hil/flash_and_check.py` afterwards to put Vector back on the board.

See [DESIGN.md](DESIGN.md) for the test architecture and the security model for fork PRs.
