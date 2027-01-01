# Hardware-in-the-loop (HIL) testing

A self-hosted GitHub Actions runner that flashes real Vector boards with the
code under test and checks that they boot, serve their API and accept every
game config. This page says what it covers, how a run goes and why it is safe
to run from a public repository. [RUNNER_SETUP.md](RUNNER_SETUP.md) is the
guide to the bench itself.

## What it covers

| Goal | Stage |
|---|---|
| The code boots and the boards run normally | flash + health check |
| The API answers over USB and over WiFi | flash + health check |
| The security fixes hold (auth, signed updates) | security checks |
| Every game config can be set and booted | config matrix |
| EM settings, sensor calibration and a whole EM game | flash + health check |

Not covered: gameplay and bus behaviour on the ROM based systems (the boards
are bare, no machine is attached), the access point setup flow, and updating from older releases.

## The bench

- Host: the mini PC `vector-HIL` (x86, Ubuntu), registered as a runner with the
  label `vector-hil`. It takes one job at a time.
- Boards: `sys11` twice (a Pico W and a Pico 2 W), `wpc`, `data_east`,
  `classic`, `em` and `whitestar`, bare, powered over USB, on WiFi on the bench
  network. A missing one fails the run: every system in `REQUIRED_TARGETS`
  (`plan.py`) has to be there, and every board the map lists for a system it
  lists more than once.
- Hub: a hub that switches power per port, so a hung board can be power cycled
  without anyone touching it.
- Which board is which comes from `VECTOR_HIL_BOARD_MAP` on the runner (chip
  id to target). Nothing about the bench lives in git.

## Who can run it, and why that is safe

The repository is public, and a pull request is code we want to run on
hardware. What is being protected, most valuable first: the update signing
key, the LAN, the runner host, the boards.

- **A person presses run, every time.** A pull request's bench job waits on
  the `hardware-lab` environment, which has required reviewers. For a fork the
  approval is also the security review: the run executes the PR's own
  `.github/` and `dev/hil/`, so read that diff first. The repo setting
  *Require approval for all outside collaborators* stops a fork from editing
  the gate out of its copy of the workflow.
- **No secrets on the bench job.** In particular the signing key is never
  referenced by a job on the self-hosted runner.
- **Least permissions.** The bench job has `contents: read`. Actions are
  pinned by commit, and Python dependencies by version.
- The runner is persistent, not ephemeral. An ephemeral one would need a
  token with admin rights stored on the host, which is a worse secret to hold.
  This is acceptable only because nothing runs before a maintainer approves.

A push to `main` and the Run workflow button are already a maintainer's doing
and skip the approval.

## How a run goes

`.github/workflows/hil.yml` is the whole thing.

1. **Plan** (GitHub-hosted, before approval). `plan.py` decides what the run
   covers from the files the change touched.
2. **Approve** (pull requests only).
3. **Bench**, on the runner. Four stages, each with its own time cap. Every
   stage runs even when an earlier one fails, and the verdict is taken at the
   end, so one broken board does not cost the result from the others.

| stage | script | what it does |
|---|---|---|
| recover | `recover.py` | brings back any board that is hung or off USB |
| flash + health check | `flash_and_check.py` | builds, flashes, checks the API over USB and WiFi |
| security checks | `security_checks.py` | auth and update signature checks over WiFi |
| config matrix | `config_matrix.py` | sets each planned config, reboots, checks the board took it |

A watchdog job cancels a run the runner has not picked up in 15 minutes,
because GitHub would otherwise let it wait a day. A new push to a pull request
replaces that PR's waiting run and never touches another PR's.

Every stage script starts the same way, in `bench.prepare_bench`: rescue any
board sitting in the bootloader, power cycle any board that is off USB, list
the boards, drop the ones that do not answer, work out each board's target and
check the bench is complete. Health checks, security checks and the matrix run
on all boards at the same time.

### How much a run covers

| run | depth | what it boots |
|---|---|---|
| pull request | lite | only the boards whose firmware the change reaches; on each, the configs the change touched plus one config of every shape |
| push to main | full | every config on every board the change reaches |
| Run workflow | full (or lite) | everything, on any branch |

A pull request that reaches no firmware and no harness (docs, tests, other
workflows) needs no bench: the job is skipped and nobody has to press run.
`src/common`, `dev/hil`, `dev/build.py`, `dev/flash.py` and `hil.yml` reach
every board. `src/<system>` reaches that system's board. A bare version bump
is ignored.

"One config of every shape" is `plan.representative_configs`: the fewest
configs that between them have every section, key, type switch and
empty-or-filled list that any of that system's configs has. That is six to
eight boots a board instead of 28 to 83. What lite gives up is booting every
config against changed code. What stands in for it: every config's content is
checked off the board on every pull request
(`dev/ci/validate_json_configs.py`), configs of one shape take the same path
through the firmware, and the full run follows on main before a release is cut
from it. A lite run takes about 6 minutes, a full one about half an hour.

### Flashing

The bench flashes with `dev/flash.py --incremental`: it compares a SHA-256 of
every file on the board with the build, copies only what differs or is
missing, removes extras, and checks again afterwards. A board that already has
the build takes about 5 seconds. If the board's file list cannot be read, or
more than half the files differ, it wipes and copies everything, which is also
what `dev/flash.py` does without the option. Changing game config never needs
a flash: the matrix writes the config name and reboots.

### A boot that crashes

The Pico 2 W boards sometimes die at boot with `ImportError: no module named
X` or `OSError: ENOENT` on a file that is on the board. It comes in bursts:
the same module, two to four boots in a row. The cause is not known yet. The
filesystem is intact when it happens, and the RP2040 board never does it.

`bench.boot_and_watch` is the one place that decides how many boots a crash
gets. A crash with that signature is checked against the board, which is
sitting at the REPL with the evidence: `CRASH_PROBE` lists its files and repeats
the import. It does nothing heavier than that: a longer probe once kept a
board busy past its time limit and cost the run. If every file the build put
there is listed, the crash is the lookup failing and the boot gets up to six tries
with a pause between them. A build that really lost a file fails that test and
gets two boots, as does any other exception. Every crash is reported with the
probe's output, in the log and the job summary, whether or not a later boot
got past it. `boot_soak.py` reboots one board in a loop to chase it by hand.

### Recovery

`recover.py` runs first in every job, and the other stages use its drain and
power cycle whenever a board will not take a reset (`bench.reset_board`) or
drops off USB while its boot is being watched (`bench.boot_and_watch`). Cheapest first, re-testing after each:

1. **Drain.** Read the board's console and send Ctrl-C. A board blocked on a
   full USB buffer comes back as soon as somebody reads it. A board that will
   not take the Ctrl-C goes straight to the next step.
2. **Power cycle** the board's hub socket with `uhubctl`.
3. **Reflash** MicroPython over the ROM bootloader with TrenchCoat. Only in
   the recover stage, because it leaves the board on TrenchCoat's bundled
   firmware until the next stage flashes the build under test.

A board can hang so hard that it drops off USB altogether, and then it has no
serial port to aim any of that at. So each run writes down which hub socket
every healthy board is in, and a mapped board that is missing from USB gets
its remembered socket power cycled. A socket that has another device in it is
never switched.

Two rules learned the hard way:

- There is no USB reset step. One that landed on a Pico 2 W in the middle of a
  boot hung it until somebody pulled the plug.
- A board whose serial port another program has open is left alone. It is
  busy, not hung.

## Two ways to reach a board

Vector serves the same routes over WiFi and over USB serial. Requests over USB
skip authentication, so anything about auth is tested over WiFi, and USB is
the convenient way to set a board up for a test. The WiFi client signs
requests the way the web UI does: fetch a challenge, then send an HMAC of the
password over the challenge, path, query and body.

## Files

| file | what it is |
|---|---|
| `plan.py` | what a run covers, from the changed files |
| `bench.py` | everything the stages share: inventory, flashing, booting, the USB API client |
| `recover.py` | the recovery steps |
| `flash_and_check.py`, `security_checks.py`, `config_matrix.py` | the three test stages |
| `em_checks.py` | the extra checks for the EM board, run by `flash_and_check.py` |
| `trench_coat.py` | drives TrenchCoat for the reflash and for boards stuck in the bootloader |
| `boot_soak.py` | manual tool: reboot one board in a loop |
| `setup-runner.sh` | sets up a new runner host |
