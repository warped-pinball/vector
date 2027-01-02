# This file is part of the Warped Pinball Vector Project.
# https://creativecommons.org/licenses/by-nc/4.0/
# This work is licensed under CC BY-NC 4.0
"""
Live game events: ball searches and tilts are polled here, counted and sent
to Origin as they happen, and added to the live game state.

How each is read from the game's RAM is the board's own business: see
get_ball_search(), get_tilt_left(), write_tilt_left() and add_game_events()
(extra balls, balls in play, bonus) in its DataMapper, which also describe
the config sections. A rise in the balls in play is held back for a few
seconds here, so a ball on its way to a lock is not taken for a multiball.

Every search round is sent to Origin as "ball_search". What is kept is one
number, the searches per game as a running average over about the last 100
games (the admin can reset it). Tilt warnings, tilts and slam tilts go to
Origin as "tilt_warning", "tilt" and "slam_tilt". The warnings left can be
written, now or at the start of every ball until the board restarts, for more
leniency or sudden death.

What only one game has (the clock on Safe Cracker) is read by a few lines of
Python in that game's config: see load_live().
"""
import time

import DataMapper
import SharedState as S
from logger import logger_instance as log
from micropython import const
from origin import send_origin_message
from SPI_DataStore import read_record, write_record

_POLL_MS = const(250)
# top byte of the extras record's spare field once it holds the average: marker, games, average
_SAVED = const(0xB6)
_GAMES = const(100)  # games the average runs over
# a ball still rolling to its lock as the next one is served looks like one
# more in play: a rise past one ball only counts once it has lasted this long
_MULTIBALL_MS = const(3000)

searches = None  # search rounds since the board started, None = not available on this title
average = 0  # searches per game in 256ths, over the last games (up to _GAMES)
games = 0
tilt_left = None  # hits the ball in play can take before it tilts, 0 = tilted, None = not available
tilt_warnings = None  # warnings given at the start of every ball until restart, 0 = the game's own setting, None = not available

_tilts = False  # this title has a tilt to read
_last_round = 0
_game_start = None  # the searches count when the game in play began
_last_left = 0
_last_ball = 0
_banked = 0  # warnings owed beyond what the game's own count can hold
_balls = 0  # balls in play as last reported
_rose = None  # when a rise past that was first seen
_live = None  # this title's own live(up, show), None = it has none
live = None  # what it showed on the last poll, for /api/game/live


def load_live():
    """Build live(up, show), the few lines of Python a config can have for what only that game has.

    "Live": ["if ram[1540]: show['Time left'] = ram[1540], 200"]

    It runs on every poll while a game is on. ram is the game's RAM, up the
    player whose turn it is (0 = the first), and what it puts in show goes out
    as "Live" from /api/game/live. The live page draws each value by its
    shape: a number or text as it is, (value, full) as a bar, True as the name
    alone. See docs/live-fields.md
    """
    global _live
    lines = S.gdata.pop("Live", None)
    if lines:
        from Shadow_Ram_Definitions import shadowRam  # EM boards have none

        made = {"ram": shadowRam}
        try:
            exec("def live(up, show):\n " + "\n ".join(lines), made)
            _live = made["live"]
        except Exception as e:
            log.log(f"LIVE: config error {e}")


def read_live(data):
    """Keep what this title's config shows of its own, for the game state in data"""
    global _live, live
    live = None
    up = data.get("PlayerUp", 0)
    if _live and up and data.get("GameActive"):
        show = {}
        try:
            _live(up - 1, show)
        except Exception as e:
            log.log(f"LIVE: off, {e}")
            _live = None
        live = show or None


def initialize():
    global searches, average, games, tilt_warnings, _tilts
    load_live()
    if DataMapper.get_ball_search() is not None:
        searches = 0
        other = read_record("extras", 0)["other"]
        if other >> 24 == _SAVED:
            games = (other >> 16) & 0xFF
            average = other & 0xFFFF
    _tilts = DataMapper.get_tilt_left() is not None
    if DataMapper.can_write_tilt():
        # a count the board can write, not just a lamp or a flag
        tilt_warnings = 0
    if searches is None and not _tilts:
        return
    from phew.server import schedule

    if DataMapper.SLAM_TILT is not None:
        import Switches

        Switches.subscribe(DataMapper.SLAM_TILT, slam_tilt)
    schedule(poll, 20000, _POLL_MS)


def slam_tilt(switch_index):
    send_origin_message("slam_tilt", {"ball": _last_ball >> 3, "player": _last_ball & 7})


def save():
    record = read_record("extras", 0)
    record["other"] = (_SAVED << 24) | (games << 16) | average
    write_record("extras", record, 0)


def poll():
    global searches, average, games, tilt_left, _last_round, _last_left, _last_ball, _banked, _game_start
    ball = DataMapper.get_ball_in_play()
    if searches is not None:
        search_round = DataMapper.get_ball_search()
        if search_round and search_round != _last_round:
            searches += 1
            send_origin_message("ball_search", {"round": search_round, "count": searches})
        _last_round = search_round
        if ball and _game_start is None:
            _game_start = searches
        elif not ball and _game_start is not None:
            # a game ended: new average = (old * games + this game) / (games + 1)
            average = min((average * games + ((searches - _game_start) << 8)) // (games + 1), 0xFFFF)
            games = min(games + 1, _GAMES)
            _game_start = None
            save()

    if _tilts:
        if ball == 0:
            _last_ball = 0
            return
        ball = (ball << 3) | DataMapper.get_player_up()
        if ball != _last_ball:
            _banked = 0
        left = DataMapper.get_tilt_left()
        if ball == _last_ball and left == _last_left - 1:
            _last_left = left
            left += _banked
            send_origin_message("tilt_warning" if left else "tilt", {"left": left, "ball": ball >> 3, "player": ball & 7})
            if _banked:
                give_tilt_warnings(left)
        elif tilt_warnings and (ball != _last_ball or left != _last_left):
            # a new ball, or the game loaded its own count again (extra ball)
            give_tilt_warnings(tilt_warnings)
        else:
            _last_left = left
        _last_ball = ball
        tilt_left = _last_left + _banked


def give_tilt_warnings(warnings):
    """Write the warnings left for the ball in play"""
    global _last_left, _banked
    _banked = DataMapper.write_tilt_left(warnings)
    _last_left = warnings - _banked


def set_tilt_warnings(warnings, every_ball):
    """Give the ball in play this many tilt warnings. every_ball keeps doing it for each new ball until the board restarts; 0 goes back to the game's setting."""
    global tilt_warnings
    if every_ball:
        tilt_warnings = warnings
    if warnings and _last_ball:
        give_tilt_warnings(warnings)


def add_to_report(data, active):
    """Add this title's live game events to the live game state"""
    if active and searches is not None:
        # for the live page: a search is a rise in the count, a danger or tilt a drop in the hits left
        data["BallSearches"] = searches
    if active and tilt_left is not None:
        data["TiltLeft"] = tilt_left
    DataMapper.add_game_events(data)
    global _balls, _rose
    balls = data.get("BallsInPlay", 0)
    if balls > 1 and balls > _balls:
        now = time.ticks_ms()
        if _rose is None:
            _rose = now
        if time.ticks_diff(now, _rose) < _MULTIBALL_MS:
            data["BallsInPlay"] = max(_balls, 1)
            return
    _balls = balls
    _rose = None
