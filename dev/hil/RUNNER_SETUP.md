# HIL bench: runner setup and care

How to set up the host that runs the hardware-in-the-loop tests, and what to
do when something on the bench is wrong. [DESIGN.md](DESIGN.md) explains what
the tests cover and how a run goes.

The bench today is the mini PC `vector-HIL` (x86, Ubuntu) with seven boards on
one USB hub that switches power per port. The boards are on WiFi on the same
network as the host.

## Setting up a host

**1. Get a registration token** from the repo: Settings, Actions, Runners, New
self-hosted runner. It is single use and lasts one hour.

**2. On the host**, as your normal login user (not root):

```bash
curl -fsSLO https://raw.githubusercontent.com/warped-pinball/vector/main/dev/hil/setup-runner.sh
chmod +x setup-runner.sh

export VECTOR_HIL_WIFI_SSID="your-bench-ssid"
export VECTOR_HIL_WIFI_PASSWORD="your-bench-password"
export RUNNER_TOKEN="paste-from-github"

./setup-runner.sh
```

The script installs what it needs, clones the repo into `~/vector` with a venv
from `dev/requirements.txt`, downloads the Actions runner into
`~/actions-runner`, registers it with the `vector-hil` label, writes the bench
settings to the runner's `.env` and starts the service. It asks for sudo once.
It is safe to run again: that is the normal way to change the WiFi settings,
and after the first time it does not need `RUNNER_TOKEN`.

The runner reads `.env` line by line and takes everything after the first `=`
as the value, so do not quote or escape an SSID or password with spaces in it.
`.env` is read when the service starts, so after any change:

```bash
cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start
```

**3. Let the runner switch hub ports.** Install `uhubctl`
(`sudo apt install uhubctl`) and add this rule so it works without sudo:

```
# /etc/udev/rules.d/52-usb.rules
SUBSYSTEM=="usb", DRIVER=="hub|usb", MODE="0664", GROUP="dialout"
SUBSYSTEM=="usb", DRIVER=="hub|usb", RUN+="/bin/sh -c \"chown -f root:dialout $sys$devpath/*port*/disable || true\"", RUN+="/bin/sh -c \"chmod -f 660 $sys$devpath/*port*/disable || true\""
```

then `sudo udevadm trigger --attr-match=subsystem=usb`. Run `uhubctl` as the
runner user: the hub's line should end in `ppps` (per-port power switching).

**4. Two repo settings**, set once by an admin:

1. Settings, Environments, `hardware-lab`: enable **Required reviewers** and
   add whoever may start a bench run.
2. Settings, Actions, General, Fork pull request workflows: *Require approval
   for all outside collaborators*.

## Telling the boards apart

Nothing on a board says what hardware it is. The firmware reports what was
last flashed, which is exactly wrong after a mis-flash. So the bench pins each
board by its chip id, which never changes.

Blink each board in turn and watch the bench:

```bash
cd ~/vector && PATH="$PWD/.venv/bin:$PATH" .venv/bin/python dev/hil/flash_and_check.py --identify
```

Then record what you saw. The value is the whole map, so list every board:

```bash
sed -i '/^VECTOR_HIL_BOARD_MAP=/d' ~/actions-runner/.env
echo 'VECTOR_HIL_BOARD_MAP=<chip1>=sys11,<chip2>=wpc,<chip3>=data_east,<chip4>=classic,<chip5>=em,<chip6>=whitestar,<chip7>=sys11' >> ~/actions-runner/.env
cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start
```

Use the directory names under `src/` (`data_east`, not `de`). The map must
cover every board the bench sees, and two boards can have the same target. Adding a board means adding it here, or the
run stops and prints these instructions filled in with the real chip ids.
`--inventory-only` prints the chip ids without blinking or flashing anything.

## Adding or moving a board

- **Moving a board to another hub socket** needs nothing. The next healthy run
  learns where it is (`~/.cache/vector-hil/hub_ports.json`).
- **Adding a board**: plug it into a socket on a hub that switches power, add
  it to `VECTOR_HIL_BOARD_MAP`, and add its target to `REQUIRED_TARGETS` in
  `dev/hil/plan.py` once it should be required on every run.
- **Adding a hub**: it has to switch power per port for real. Most do not,
  whatever they report. The ones known to work are listed at
  <https://github.com/mvp/uhubctl#compatible-usb-hubs>. Check a new hub by
  switching one socket off (`uhubctl -l <hub> -p <port> -a off`) and seeing
  the board stop answering on WiFi.

If the bench has really lost a board for a while, say so on purpose instead of
letting every run fail. If another board covers the same system, taking the
lost one out of `VECTOR_HIL_BOARD_MAP` is enough. If not:

```bash
echo 'VECTOR_HIL_REQUIRED_TARGETS=sys11,wpc,data_east' >> ~/actions-runner/.env
cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start
```

## Starting a run

- **Pull request**: the PR's *HIL / Approve bench run* check, then the run
  page, **Review deployments**, tick `hardware-lab`, Approve. A pull request
  that touches no firmware and no harness skips the bench and needs no
  approval.
- **Any branch**: the Run workflow button on the HIL workflow. `depth` is
  `full` unless you pick `lite`. `stages: recover` is the cheapest end to end
  check: it proves the runner picks up jobs, says which recovery steps this
  host can use, and lists every board. It takes under a minute.
- **By hand on the host**, with the venv on `PATH` (a login shell does not
  read the runner's `.env`, so export what the scripts need from it first):

```bash
cd ~/vector && export PATH="$PWD/.venv/bin:$PATH"

.venv/bin/python dev/hil/recover.py
.venv/bin/python dev/hil/flash_and_check.py
.venv/bin/python dev/hil/security_checks.py
.venv/bin/python dev/hil/config_matrix.py

# just the WPC board, first five configs, without flashing
.venv/bin/python dev/hil/config_matrix.py --target wpc --limit 5 --skip-flash
```

Do not run anything by hand on the boards while a GitHub run is using them,
or the other way round. The recovery step leaves a board alone when another
program has its serial port open, and the run then fails as "bench is missing"
that board.

## When something is wrong

Start with a `stages: recover` run, or `dev/hil/recover.py` by hand. It prints
what it can do on this host and what it found.

- **A board is hung or off USB.** Recovery power cycles its hub socket. If it
  says it could not, run `uhubctl` as the runner user: no `ppps` hub listed
  means the udev rule is missing or the hub cannot switch.
- **A board is in the bootloader** (shows up as a drive, not a serial port).
  Every stage puts firmware back on it first, using TrenchCoat. That needs
  `udisksctl` to mount the drive.
- **`the bench is missing <target>`.** The board is not on USB, did not
  answer, or is not in `VECTOR_HIL_BOARD_MAP`. The job summary lists what is
  on the bus.
- **`VECTOR_HIL_BOARD_MAP is set but does not cover: ...`** A board was added
  without adding it to the map. The message says what to add.
- **`.env` changes have no effect.** Restart the runner service.
- **`Permission denied` on `/dev/ttyACM*`.** The runner user is not in
  `dialout`, or was added after the service started. Restart the service or
  reboot.
- **Registration failed.** The token expired. Get a new one and run the setup
  script again.
- **A board crashed at boot and the run still passed.** That is the known
  Pico 2 W boot crash (see DESIGN.md). The job summary lists every one.

Never `cat /dev/ttyACM*` to watch a board. A tty goes back to echo mode once
every handle is closed, so a bare `cat` echoes the board's own output back
into it and the board tries to parse its log lines as API requests. Use
`mpremote connect <port> repl`.
