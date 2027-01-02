#!/usr/bin/env python3
"""Flash every attached Vector board and health-check its API after boot.

Run from the repo root on the bench host:

    cd ~/vector && PATH="$PWD/.venv/bin:$PATH" .venv/bin/python dev/hil/flash_and_check.py

Inside an Actions job the runner's .env already provides VECTOR_HIL_VENV, so
plain `python dev/hil/flash_and_check.py` is enough there. In a login shell it
is not - .env is read by the runner service, not by your shell.

Stages, in order:

  1. inventory   - probe every attached board for its RP2040 chip id and the
                   system its *current firmware* reports
  2. resolve     - decide which target each board should be flashed with
  3. build       - build each needed target once
  4. flash       - wipe, copy, write bench config, reboot
  5. health      - wait for boot, then exercise the API over USB and HTTP

A note on identification, because it is the subtle part: nothing on the board
reports what *hardware* it is. ``systemConfig.vectorSystem`` is a build-time
constant baked into whatever was last flashed, and ``machine.unique_id()`` is
the RP2040 chip id - stable per board, but it says nothing about which system
the board is wired for. So "autodetection" can only tell you what a board is
currently *running*, which is exactly wrong after a mis-flash. See
resolve_targets() for how that is handled.
"""

import argparse
import gzip
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402
import em_checks  # noqa: E402
from api_checks import check_switch_diagnostics  # noqa: E402
from bench import (  # noqa: E402
    _TIMINGS,
    BENCH_WARN_FAULTS,
    DEFAULT_GAMENAME,
    EXPECTED_FAULTS,
    HTTP_TIMEOUT,
    REPO_ROOT,
    CheckFailure,
    UsbApiClient,
    _dump_boot_log,
    as_block,
    board_map_instructions,
    boot_and_watch,
    build,
    check_hostname,
    config_abbrev,
    each_board_at_once,
    endgroup,
    ensure_tools_on_path,
    flash_boards,
    get,
    group,
    identify,
    inventory,
    log,
    parse_board_map,
    prime_usb,
    reset_board,
    source_version,
    wait_out_post_flash_boot,
)

# A radio restart: how long to leave the board alone, then how long it has to
# rejoin the bench wifi. Past that the periodic wifi check (every 2 minutes)
# would be doing the rescue, not the restart itself.
RADIO_RESTART_SETTLE = 4
RADIO_RESTART_TIMEOUT = 60

# Read-only routes exercised over HTTP. Kept side-effect free so the check can
# run against a board repeatedly without changing its state.
# Route -> expected body kind. Not everything is JSON: /api/game/name is
# documented as "Plain-text game name" (backend.py:451) and returns a bare
# string, even though route_wrapper still labels it application/json.
HTTP_ROUTES = (
    ("/api/version", "json"),
    ("/api/fault", "json"),
    ("/api/game/name", "text"),
    ("/api/game/status", "json"),
    ("/api/game/live", "json"),
    ("/api/game/active_config", "json"),
    ("/api/game/configs_list", "json"),
    ("/api/diagnostics/switches", "json"),
    ("/api/leaders", "json"),
    ("/api/players", "json"),
    ("/api/machine_id", "json"),
    ("/api/wifi/status", "json"),
    ("/api/settings/get_tournament_mode", "json"),
    ("/api/auth/challenge", "json"),
)


def check_faults(board):
    faults = get(board["client"], "/api/fault") or []
    if isinstance(faults, dict):
        faults = faults.get("faults", [])
    codes = {str(f)[:6] for f in faults}

    log(f"    faults: {faults if faults else 'none'}")

    unexpected = codes - EXPECTED_FAULTS - BENCH_WARN_FAULTS
    if unexpected:
        raise CheckFailure(f"unexpected fault(s): {sorted(unexpected)}")

    warned = codes & BENCH_WARN_FAULTS
    if warned:
        log(f"::warning::{board['port']} raised {sorted(warned)} - bare-board bus noise, " "the board is in safe mode and the game config was NOT loaded")
    return warned


def health_check_usb(board):
    client = board["client"]
    target = board["target"]
    expected_version = source_version(target)

    version = get(client, "/api/version")
    reported = version.get("version") if isinstance(version, dict) else version
    log(f"    version: {reported}")
    if expected_version not in str(reported):
        raise CheckFailure(f"version {reported!r} does not match built {expected_version!r}")

    safe_mode = check_faults(board)

    status = get(client, "/api/game/status")
    if not isinstance(status, dict):
        raise CheckFailure(f"/api/game/status returned {type(status).__name__}, expected an object")
    log(f"    game status keys: {sorted(status)[:6]}")

    configs = bench.configs_list(lambda: get(client, "/api/game/configs_list"), f"{target} over USB")
    if not isinstance(configs, dict) or not configs:
        raise CheckFailure("/api/game/configs_list stayed empty - the board cannot read its config bundle (its log at /api/logs says why)")
    log(f"    configs available: {len(configs)}")
    board["usb_config_count"] = len(configs)

    diagnostics = check_switch_diagnostics(get(client, "/api/diagnostics/switches"))
    log(f"    switch diagnostics: {len(diagnostics)} records")

    expected_config = DEFAULT_GAMENAME[target]
    # An EM board answers with its game's name, and flashing put that back to
    # the factory one.
    expected_active = em_checks.FACTORY_NAME if target == "em" else expected_config
    if safe_mode:
        log("    skipping active-config check (board is in safe mode)")
    else:
        active = get(client, "/api/game/active_config")
        log(f"    active config: {active}")
        if expected_active not in json.dumps(active):
            raise CheckFailure(f"active config {active!r} is not the {expected_active!r} we flashed")

    leaders = get(client, "/api/leaders")
    if leaders is None:
        raise CheckFailure("/api/leaders returned no body")

    # Unauthenticated over USB by design (backend.py:280) - just prove it routes.
    get(client, "/api/auth/challenge")

    wifi = get(client, "/api/wifi/status")
    log(f"    wifi: {wifi}")

    # In safe mode the config never loaded, so the board is on the MAC fallback.
    abbrev = None if safe_mode else config_abbrev(target, expected_config)
    board["hostname"] = check_hostname(wifi, abbrev)
    log(f"    DHCP hostname: {board['hostname']}")

    ip = None
    try:
        last_ip = get(client, "/api/last_ip")
        ip = last_ip.get("ip") if isinstance(last_ip, dict) else None
    except CheckFailure:
        pass
    return ip, wifi


def check_usb_streamed_response(board):
    """Prove the USB API renders a streamed (generator) response, and the board
    keeps answering afterwards.
    """
    client = board["client"]
    payload = {"url": "hil://not-a-real-update", "sha256": "0" * 64}
    try:
        response = client.send_and_receive(route="/api/update/apply", payload=payload, timeout=30)
    except TimeoutError:
        raise CheckFailure("/api/update/apply sent no response over USB - the streamed body was not rendered")

    if response.get("status") != 200:
        raise CheckFailure(f"/api/update/apply returned {response.get('status')}, expected 200")
    body = response.get("body")
    if not isinstance(body, str) or "Starting update" not in body or "Error applying update" not in body:
        raise CheckFailure(f"/api/update/apply streamed an unexpected body: {body!r}")
    log("    streamed response OK")

    # A failed update must hand the task schedule back, or every scheduled
    # task, the USB API included, stops until the board is reset.
    try:
        get(client, "/api/version")
    except TimeoutError:
        raise CheckFailure("the board stopped answering USB requests after a failed update")
    log("    still answering after a failed update")


def http_get(url, attempts=3):
    """GET a URL, decompressing gzip and retrying transient failures."""
    last_error = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "vector-hil"})
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
                body = response.read()
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    body = gzip.decompress(body)
                return response.status, body
        except Exception as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(2)
    raise CheckFailure(f"GET {url} failed after {attempts} attempts: {last_error!r}")


def http_status(url):
    """Return the status code, including for responses urllib treats as errors."""
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "vector-hil"})
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def health_check_http(board):
    ip = board.get("ip")
    if not ip:
        raise CheckFailure("board reported no IP address - it did not join the bench wifi")
    base = f"http://{ip}"

    # The index page is served pre-gzipped; http_get transparently inflates it.
    status, body = http_get(f"{base}/")
    if status != 200:
        raise CheckFailure(f"http / returned {status}")
    head = body[:2000].lower()
    if b"<html" not in head and b"<!doctype" not in head:
        raise CheckFailure(f"http / did not return an HTML page (first bytes: {body[:80]!r})")
    log(f"    GET {'/':34} 200  {len(body)} bytes (html)")

    payloads = {}
    for route, kind in HTTP_ROUTES:
        status, body = http_get(f"{base}{route}")
        if status != 200:
            raise CheckFailure(f"http {route} returned {status}")
        if kind == "json":
            try:
                payloads[route] = json.loads(body)
            except json.JSONDecodeError:
                raise CheckFailure(f"http {route} did not return JSON: {body[:120]!r}")
            if route == "/api/diagnostics/switches":
                check_switch_diagnostics(payloads[route])
            rendered = _summarise(payloads[route])
        else:
            if not body.strip():
                raise CheckFailure(f"http {route} returned an empty body")
            payloads[route] = body.decode(errors="replace").strip()
            rendered = repr(payloads[route])[:60]
        log(f"    GET {route:34} 200  {rendered}")

    # Both transports must agree. They share the route table but not the
    # plumbing, so a mismatch means one of the two bridges is misbehaving.
    http_version = str(payloads["/api/version"].get("version"))
    if http_version != str(board["usb_version"]):
        raise CheckFailure(f"http version {http_version} disagrees with USB {board['usb_version']}")

    http_configs = payloads["/api/game/configs_list"]
    if len(http_configs) != board["usb_config_count"]:
        http_configs = bench.configs_list(lambda: json.loads(http_get(f"{base}/api/game/configs_list")[1]), f"{board['target']} over HTTP")
    if len(http_configs) != board["usb_config_count"]:
        raise CheckFailure(f"http lists {len(http_configs)} configs, USB lists {board['usb_config_count']}")

    # Authentication is enforced over HTTP and deliberately bypassed over USB
    # (backend.py:280), so this is the only transport that can prove the gate
    # works. password_check is the one auth route with no side effects.
    status = http_status(f"{base}/api/auth/password_check")
    if status != 401:
        raise CheckFailure(f"/api/auth/password_check returned {status} without credentials, expected 401 - " "HTTP authentication is not being enforced")
    log(f"    GET {'/api/auth/password_check':34} 401  (auth enforced, as expected)")

    # A challenge must not be reusable: the handler deletes it on use.
    first = http_get(f"{base}/api/auth/challenge")[1]
    second = http_get(f"{base}/api/auth/challenge")[1]
    if json.loads(first).get("challenge") == json.loads(second).get("challenge"):
        raise CheckFailure("/api/auth/challenge issued the same nonce twice")

    http_hostname = payloads["/api/wifi/status"].get("hostname")
    if http_hostname != board.get("hostname"):
        raise CheckFailure(f"http reports hostname {http_hostname!r}, USB {board.get('hostname')!r}")
    report_router_name(ip, http_hostname)

    log(f"    {len(HTTP_ROUTES)} routes + index + auth checks OK over HTTP")


def check_radio_restart(board):
    """Prove the wifi radio can be powered off and on without restarting the board.

    This is the recovery the firmware uses when the radio stays joined but
    stops sending (wifi_health.py). The request goes over USB, which keeps
    working while the radio is down; the board then has to answer HTTP again
    with the boot id it had before, which shows the Pico itself never restarted.
    """
    base = f"http://{board['ip']}"
    before = json.loads(http_get(f"{base}/api/version")[1]).get("boot_id")
    if not before:
        raise CheckFailure("/api/version reported no boot_id before the radio restart")

    restarts_before = get(board["client"], "/api/wifi/status").get("radio_restart_count")
    if restarts_before is None:
        raise CheckFailure("/api/wifi/status does not report radio_restart_count")

    get(board["client"], "/api/wifi/restart_radio")
    started = time.time()
    time.sleep(RADIO_RESTART_SETTLE)

    deadline = time.time() + RADIO_RESTART_TIMEOUT
    last_error = None
    while time.time() < deadline:
        try:
            after = json.loads(http_get(f"{base}/api/version", attempts=1)[1]).get("boot_id")
        except CheckFailure as exc:
            last_error = exc
            time.sleep(3)
            continue
        if after != before:
            raise CheckFailure(f"the board restarted during a radio restart (boot id {before} became {after})")
        wifi = get(board["client"], "/api/wifi/status")
        # Answering HTTP is not proof on its own: a restart that never ran, or
        # failed part way, can leave the old connection up.
        if wifi.get("radio_restart_count") != restarts_before + 1:
            raise CheckFailure(f"the radio restart did not run: {wifi}")
        if wifi.get("radio_restart_error"):
            raise CheckFailure(f"the radio restart failed on the board: {wifi['radio_restart_error']}")
        if not wifi.get("connected"):
            raise CheckFailure(f"the board answers HTTP but reports wifi not connected: {wifi}")
        log(f"    radio restarted and rejoined within {int(time.time() - started) + 1}s, same boot id")
        return
    raise CheckFailure(f"the board did not come back on wifi within {RADIO_RESTART_TIMEOUT}s of a radio restart: {last_error}")


# Letters, digits and hyphens, and short enough for the 18 the board keeps.
OVERRIDE_NAME = "WP-HIL-OVERRIDE"


def restart(board):
    """Restart the board and return a client for the new boot."""
    board["client"].close()
    board["client"] = None
    reset_board(board["port"])
    connection, board["boot_log"] = boot_and_watch(board["port"], build_dir=REPO_ROOT / "build" / board["target"])
    prime_usb(connection)
    board["client"] = UsbApiClient(connection)
    return board["client"]


def check_network_name_override(board):
    """A name set by hand survives a restart and is the one the board uses.

    Sets it over USB, restarts, checks the board came up under it (and, with
    HTTP, whether the router learned it), then clears it so later stages see
    the automatic name again. Clearing is in a finally: a board left on the
    test name would fail every config in the matrix.
    """
    client = board["client"]
    try:
        saved = get(client, "/api/settings/set_network_name", payload={"name": OVERRIDE_NAME.lower()})
        if not isinstance(saved, dict) or saved.get("name") != OVERRIDE_NAME:
            raise CheckFailure(f"set_network_name answered {saved!r}, expected the cleaned name {OVERRIDE_NAME!r}")

        client = restart(board)

        names = get(client, "/api/settings/get_network_name")
        log(f"    network name after restart: {names}")
        hostname = get(client, "/api/wifi/status").get("hostname")
        if hostname != OVERRIDE_NAME:
            raise CheckFailure(f"after a restart the board calls itself {hostname!r}, not the {OVERRIDE_NAME!r} set by hand")
        if board.get("ip"):  # HTTP ran, so the router can be asked too
            report_router_name(board["ip"], OVERRIDE_NAME)
        log("    name set by hand survives a restart and is used")
    finally:
        if board.get("client"):
            cleared = get(board["client"], "/api/settings/set_network_name", payload={"name": ""})
            if not isinstance(cleared, dict) or cleared.get("name") != "":
                raise CheckFailure(f"clearing the network name answered {cleared!r}")


def report_router_name(ip, hostname):
    """Say whether the network learned the board's DHCP host name.

    The board's own answer only proves it *set* the name. Whether it reached
    the router shows up here, on routers that register DHCP clients in their
    DNS (most home routers and dnsmasq do). Not every network does, so this
    reports rather than fails.
    """
    try:
        reverse = socket.gethostbyaddr(ip)[0]
    except OSError as exc:
        reverse = f"no reverse DNS ({exc})"
    try:
        forward = socket.gethostbyname(hostname)
    except OSError as exc:
        forward = f"does not resolve ({exc})"
    log(f"    router DNS: {ip} -> {reverse}; {hostname} -> {forward}")
    if reverse.split(".")[0].lower() == hostname.lower() or forward == ip:
        log(f"    the router knows this board as {hostname}")
    else:
        log(f"::warning::{ip}: the network's DNS does not show {hostname} - check the router's client list by hand")


def _summarise(payload):
    """One-line rendering of a response body for the log."""
    if isinstance(payload, dict):
        if len(payload) == 1:
            key, value = next(iter(payload.items()))
            return f"{key}={value!r}"
        return f"{len(payload)} keys"
    if isinstance(payload, list):
        return f"{len(payload)} items"
    return repr(payload)[:60]


def write_step_summary(boards, failures, missing):
    """Render the run as a table in the Actions job summary, when there is one."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return

    lines = ["## Flash + health check", "", "| board | target | result |", "|---|---|---|"]
    for b in boards:
        state = "FAIL" if any(b["port"] in f for f in failures) else "ok"
        lines.append(f"| `{b['port']}` | {b.get('target', '?')} | {state} |")
    for target in missing:
        lines.append(f"| - | {target} | ABSENT |")

    if failures:
        lines += ["", "### Failures", ""]
        for failure in failures:
            head, _, rest = failure.partition("\n")
            lines.append(f"- {head}")
            if rest.strip():
                lines += as_block(rest)

    with open(path, "a") as handle:
        handle.write("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", action="append", help="only flash and check boards for this target (repeatable); default: the run's plan, else every board")
    parser.add_argument("--skip-http", action="store_true", help="USB checks only; do not exercise the network stack")
    parser.add_argument("--skip-flash", action="store_true", help="health-check what is already on the boards")
    parser.add_argument("--resources", metavar="FILE", help="after the health check, stop each board's app, read its RAM and flash use and write them to FILE (dev/ci/size_report.py reports them)")
    parser.add_argument("--inventory-only", action="store_true", help="print each board's chip id and stop - use this to build VECTOR_HIL_BOARD_MAP")
    parser.add_argument("--identify", action="store_true", help="blink each board in turn so you can tell which physical board is which")
    args = parser.parse_args()

    ensure_tools_on_path()
    board_map = parse_board_map(os.environ.get("VECTOR_HIL_BOARD_MAP"))

    if args.identify:
        group("Inventory")
        boards = inventory()
        endgroup()
        group("Identify")
        identify(boards)
        endgroup()
        return 0

    if args.inventory_only:
        group("Inventory")
        boards = inventory()
        endgroup()
        log(board_map_instructions(boards, board_map))
        return 0

    workdir = REPO_ROOT / "build"
    workdir.mkdir(exist_ok=True)
    failures = []

    boards, missing, board_map = bench.prepare_bench(args.target)

    if missing:
        failures.append("the bench is missing " + ", ".join(missing))

    if not args.skip_flash:
        for target in sorted({b["target"] for b in boards}):
            group(f"Build {target}")
            build(target)
            log(f"built {target} at version {source_version(target)}")
            endgroup()

        group(f"Flash {len(boards)} board(s)")
        errors = flash_boards(boards, workdir)
        for b in boards:
            if b["port"] in errors:
                failures.append(f"{b['port']} ({b['target']}): {errors[b['port']]}")
                b["skip"] = True
        endgroup()

    recovered_crashes = []

    def health_check(b):
        group(f"Health check {b['target']} on {b['port']}")
        try:
            # Set by flash_boards, and absent under --skip-flash: a board we
            # did not just flash is not mid-boot and needs no grace period.
            if b.get("flashed_at") is not None:
                wait_out_post_flash_boot(b["port"], b["flashed_at"])
            bench.reset_board(b["port"])
            # A crash at boot gets the same retries as in the config matrix
            # (bench.boot_and_watch), and one a retry got past is still
            # reported below.
            crashes = []
            try:
                connection, boot_log = boot_and_watch(b["port"], build_dir=workdir / b["target"], crashes=crashes)
            finally:
                recovered_crashes.extend(f"{b['target']}: {crash}" for crash in crashes)
            b["boot_log"] = boot_log
            prime_usb(connection)
            b["client"] = UsbApiClient(connection)
            ip, _wifi = health_check_usb(b)
            check_usb_streamed_response(b)
            b["ip"] = ip
            b["usb_version"] = source_version(b["target"])
            log("    USB API OK")

            if args.skip_http:
                log("    HTTP checks skipped")
            else:
                health_check_http(b)
                check_radio_restart(b)
                log("    HTTP API OK")

            check_network_name_override(b)
            if b["target"] == "em":
                em_checks.save_settings(b["client"])
                em_checks.check_saved_settings(restart(b), "after a restart")
                em_checks.check_calibration(b["client"])
            if args.resources:
                # Last, after the name check's restart, because it stops the
                # board's app. A number that cannot
                # be read is a gap in the report, not a failed board.
                try:
                    b["resources"] = bench.measure_resources(b["client"].ser)
                    r = b["resources"]
                    log(
                        f"    RAM in use {r['mem_alloc']} of {r['mem_alloc'] + r['mem_free']} bytes, largest free block {r['max_free']}, flash {r['flash_blocks'] - r['flash_free_blocks']} of {r['flash_blocks']} blocks"
                    )
                except Exception as exc:  # noqa: BLE001
                    log(f"::warning::could not measure RAM and flash on {b['port']} ({b['target']}): {exc}")
            if b["target"] == "em":
                em_checks.play_game(b["client"].ser)
        except Exception as exc:
            log(f"::error::{exc if isinstance(exc, CheckFailure) else f'unexpected error: {exc}'}")
            _dump_boot_log(b)
            raise
        finally:
            client = b.get("client")
            if client:
                try:
                    client.close()
                except Exception:
                    pass
            endgroup()

    errors = each_board_at_once([b for b in boards if not b.get("skip")], health_check)

    if args.resources:
        commit = os.environ.get("HIL_COMMIT") or os.environ.get("GITHUB_SHA", "")
        # Keyed by the Pico too: System 11 runs on both, with very different RAM.
        measured = {f"{b['target']}:{b['resources']['pico']}": {**b["resources"], "commit": commit} for b in boards if b.get("resources")}
        Path(args.resources).write_text(json.dumps(measured, indent=1))
        log(f"wrote RAM and flash use of {len(measured)} board(s) to {args.resources}")
    for b in boards:
        if b["port"] in errors:
            failures.append(f"{b['port']} ({b['target']}): {errors[b['port']]}")

    if recovered_crashes:
        log("")
        log(f"::warning::{len(recovered_crashes)} boot crash(es) recovered by a retry - the firmware raised on the way up:")
        for crash in recovered_crashes:
            log(f"  {crash}")

    log("")
    log("stage timings (boards are checked at the same time, so their rows overlap):")
    for title, elapsed in _TIMINGS:
        log(f"  {elapsed:7.1f}s  {title}")

    log("")
    log("=" * 60)
    for b in boards:
        state = "FAIL" if any(b["port"] in f for f in failures) else "ok"
        log(f"  {state:5} {b['port']:16} {b['target']:12} {b.get('ip') or ''}")
    for target in missing:
        log(f"  {'ABSENT':5} {'-':16} {target}")
    log("=" * 60)

    write_step_summary(boards, failures, missing)

    if failures:
        log(f"\n{len(failures)} failure(s):")
        for failure in failures:
            log(f"  - {failure}")
        return 1

    log(f"\nall {len(boards)} board(s) {'healthy' if args.skip_flash else 'flashed and healthy'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CheckFailure as exc:
        log(f"::error::{exc}")
        sys.exit(1)
