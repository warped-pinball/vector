"""The checks only an EM board can answer.

An EM board does not read a ROM's memory. Its settings live in their own FRAM
record (EMData), its scores come from sensors on the score reel coils, and a
game starts and ends with the Game Over lamp. flash_and_check.py runs these on
the em target after the health check every board gets.

  save_settings, check_saved_settings - every setting saves, is held to its limits, and is still
                    there after a restart
  check_calibration - the sensor calibration finds both thresholds
  play_game - a whole game: lamp off, score pulses, lamp on, and the
                    score lands on the leaderboard

Nothing is wired to the bench board, so play_game stands in for the machine
from the board itself: it pulls the Game Over input the way the lamp would,
and moves the sensor thresholds past the idle level, which reads as a pulse
on every coil. Everything after those two points is the real thing: the
comparators, the shift registers, PIO, DMA, the filter and the score code.
"""

from bench import CheckFailure, Repl, get, log

FACTORY_NAME = "EM Game"

SETTINGS = {"name": "HIL Reels", "reels_per_player": 5, "dummy_reels": 1, "startpause": 7, "endpause": 4}
SENSITIVITY = -150
TIMING = {f"p{player}_{kind}": [player, 2, 3, 4, 5] for player in range(1, 5) for kind in ("score", "reset")}


def max_players(client):
    """How many players this board has inputs for, from the version it detected."""
    version = get(client, "/api/em/get_config").get("hardware_version")
    if version not in ("2player", "4player"):
        raise CheckFailure(f"/api/em/get_config reports hardware_version {version!r}, expected 2player or 4player")
    return int(version[0])


def expect(what, got, wanted):
    """Every key of `wanted` must be in `got` with that value."""
    wrong = {key: got.get(key) for key, value in wanted.items() if got.get(key) != value}
    if wrong:
        raise CheckFailure(f"EM {what}: got {wrong}, expected {({key: wanted[key] for key in wrong})}")


def save_settings(client):
    """Send values past the limits first, then the ones the restart has to keep."""
    players = max_players(client)
    get(client, "/api/em/set_config", payload={"name": "x", "players": 9, "reels_per_player": 9, "dummy_reels": 9, "startpause": 99, "endpause": 1})
    expect("limits", get(client, "/api/em/get_config"), {"players": players, "reels_per_player": 5, "dummy_reels": 4, "startpause": 30, "endpause": 2})
    expect("sensitivity limit", get(client, "/api/em/set_sensitivity", payload={"sensitivity": -999}), {"sensitivity": -200})

    get(client, "/api/em/set_config", payload=dict(SETTINGS, players=players))
    get(client, "/api/em/set_sensitivity", payload={"sensitivity": SENSITIVITY})
    get(client, "/api/em/set_timing_sensitivity", payload=TIMING)
    check_saved_settings(client, "before the restart")


def check_saved_settings(client, when):
    expect(f"game settings {when}", get(client, "/api/em/get_config"), dict(SETTINGS, players=max_players(client)))
    expect(f"sensitivity {when}", get(client, "/api/em/get_sensitivity"), {"sensitivity": SENSITIVITY})
    expect(f"timing {when}", get(client, "/api/em/get_timing_sensitivity"), TIMING)
    name = get(client, "/api/game/name")
    if name != SETTINGS["name"]:
        raise CheckFailure(f"EM game name {when} is {name!r}, expected {SETTINGS['name']!r}")
    log(f"    EM settings OK {when}")


# The calibration sweeps both thresholds through 20000 to 45535 and stores the
# point halfway between where each one starts to read as a pulse. A sweep that
# finds nothing counts as 0, which drags the halfway point out of this range.
CALIBRATION_RANGE = (24000, 42000)
CALIBRATION_TIMEOUT = 90


def check_calibration(client):
    response = client.send_and_receive(route="/api/em/recalibrate_sensors", payload=None, timeout=CALIBRATION_TIMEOUT)
    result = response.get("body")
    if response.get("status") != 200 or not isinstance(result, dict) or result.get("status") != "ok":
        raise CheckFailure(f"/api/em/recalibrate_sensors answered {response.get('status')}: {result!r}")
    midpoint = (result["low"] + result["high"]) // 2
    if not CALIBRATION_RANGE[0] <= midpoint <= CALIBRATION_RANGE[1]:
        raise CheckFailure(f"the sensor calibration did not find both thresholds: {result}")
    log(f"    EM sensor calibration OK: low {result['low']}, high {result['high']}")


PULSES = 4

# Runs with the app stopped, so it calls the two scheduled score tasks itself,
# as often as the scheduler does.
GAME_SNIPPET = """
import time
from machine import Pin
import ScoreTrack, sensorRead
import SharedState as S
import SPI_DataStore as ds

ds.blankStruct('leaders')
ScoreTrack.reset_live_scores_on_boot()
started = time.ticks_ms()
ticks = [0, 0]

def run(ms):
    end = time.ticks_add(time.ticks_ms(), ms)
    while time.ticks_diff(end, time.ticks_ms()) > 0:
        now = time.ticks_diff(time.ticks_ms(), started)
        if now // 800 != ticks[0]:
            ticks[0] = now // 800
            ScoreTrack.processSensorData()
        if now // 5000 != ticks[1]:
            ticks[1] = now // 5000
            ScoreTrack.CheckForNewScores()
        time.sleep_ms(5)

Pin(21, Pin.IN, Pin.PULL_DOWN)
run(2000)
print('EM lamp_on', sensorRead.gameActive())
Pin(21, Pin.IN, Pin.PULL_UP)
run(12000)
print('EM lamp_off', sensorRead.gameActive())
print('EM active', S.game_status['game_active'])
idle = sensorRead.lowPwm.duty_u16()
for _ in range(%d):
    sensorRead.lowPwm.duty_u16(50000)
    run(200)
    sensorRead.lowPwm.duty_u16(idle)
    run(300)
run(1000)
print('EM scores', [ScoreTrack.getPlayerScore(p) for p in range(4)])
Pin(21, Pin.IN, Pin.PULL_DOWN)
run(12000)
print('EM over', S.game_status['game_active'])
print('EM leaders', [ds.read_record('leaders', i)['score'] for i in range(4)])
Pin(21, Pin.IN)
ds.blankStruct('leaders')
ds.blankStruct('EMData')
"""


def play_game(connection):
    """Play one game on the board, with the settings save_settings left on it.

    Stops the app, and leaves the board at the REPL with its settings and
    leaderboard back to factory.
    """
    repl = Repl(connection).enter()
    players = int(repl.exec("import SharedState; print(SharedState.gdata['players'])").strip())
    output = repl.exec(GAME_SNIPPET % PULSES, timeout=60)
    said = dict(line[3:].split(" ", 1) for line in output.splitlines() if line.startswith("EM "))

    # One pulse on every coil is one point on every reel.
    score = PULSES * int("1" * SETTINGS["reels_per_player"]) * 10 ** SETTINGS["dummy_reels"]
    wanted = {
        "lamp_on": "0",
        "lamp_off": "1",
        "active": "True",
        "scores": str([score] * players + [0] * (4 - players)),
        "over": "False",
        "leaders": str([score, 0, 0, 0]),
    }
    expect("game", said, wanted)
    log(f"    EM game OK: {players} players scored {score}, and it reached the leaderboard")
