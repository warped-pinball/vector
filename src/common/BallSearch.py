# This file is part of the Warped Pinball Vector Project.
# https://creativecommons.org/licenses/by-nc/4.0/
# This work is licensed under CC BY-NC 4.0
"""
Ball searches and tilt warnings, read from a few bytes of the game's RAM.

Config sections (addresses found from the game ROM, see ConfigTools):
    "BallSearch": {"Type": 1, "Signature": [bytes]}
        System 11. The search is a thread of the game script with no fixed
        address; these bytes of its state are in RAM only while it fires.
    "BallSearch": {"Type": 2, "Signature": [bytes]}
        System 11, searches too short to catch. The bytes sit in front of a
        countdown and leave RAM as the search fires, right after it read 1.
    "BallSearch": {"Type": 10, "Address": a}
        WPC. Search round: 0 = no search, one step up per round.
    "BallSearch": {"Type": 20, "Address": a}
        Whitestar and Data East. The same, but after the last round the game
        starts again from 2, so any change to a value other than 0 is a round.
    "Tilt": {"Type": 10, "Address": a}
        WPC. Tilt warnings left this ball, 0 = tilted.
    "Tilt": {"Type": 1, "Address": a, "LimitAdr": b}
        System 11 and 9. Plumb bob hits this ball, tilted when it reaches the
        adjustment at LimitAdr. Read here as warnings left = limit - hits.
    "Tilt": {"Type": 20, "Address": a, "LimitAdr": b, "FlagAdr": c}
        Whitestar and Data East. Warnings given this ball; a hit with the
        count at the limit tilts and sets bit 1 of FlagAdr.
    "Tilt": {"Type": 21, "FlagAdr": c}
        Data East, Back to the Future to Hook. The tilted flag alone: tilts
        are reported, warnings cannot be read or set.

Every search round is counted (the admin can reset the count) and sent to
Origin as "ball_search". Tilt warnings, tilts and slam tilts go to Origin as
"tilt_warning", "tilt" and "slam_tilt". The warnings left can be written, now
or at the start of every ball, for more leniency or sudden death.
"""
import SharedState as S
from micropython import const
from origin import send_origin_message
from SPI_DataStore import read_record, write_record

_POLL_MS = const(250)
# top byte of the extras record's spare field once it holds our two values
_SAVED = const(0xB5)

searches = None  # search rounds since the admin last reset the count, None = not available on this title
tilt_left = None  # hits the ball in play can take before it tilts, 0 = tilted, None = not available
tilt_warnings = None  # warnings given at the start of every ball, 0 = the game's own setting, None = not available

_search_adr = 0
_signature = None  # System 11: bytes to look for anywhere in RAM
_one = None  # the signature with the countdown at 1 behind it
_was_one = False
_tilt_adr = 0
_limit_adr = 0  # not on WPC
_flag_adr = 0  # Whitestar and Data East only
_last_round = 0
_last_left = 0
_last_ball = 0
_banked = 0  # warnings owed beyond what the game's limit can hold (not on WPC)


def initialize():
    global searches, tilt_warnings, _search_adr, _signature, _one, _tilt_adr, _limit_adr, _flag_adr, shadowRam, DataMapper
    search = S.gdata.get("BallSearch", {})
    tilt = S.gdata.get("Tilt", {})
    if search.get("Type") not in (1, 2, 10, 20) and tilt.get("Type") not in (1, 10, 20, 21):
        return
    import DataMapper
    import Switches
    from phew.server import schedule
    from Shadow_Ram_Definitions import shadowRam

    other = read_record("extras", 0)["other"]
    if other >> 24 != _SAVED:
        other = 0
    if search.get("Type") in (1, 2, 10, 20):
        _search_adr = search.get("Address", 0)
        if "Signature" in search:
            _signature = bytes(search["Signature"])
            if search["Type"] == 2:
                _one = _signature + b"\x01"
        searches = other & 0xFFFF
    if tilt.get("Type") in (1, 10, 20):
        _tilt_adr = tilt["Address"]
        _limit_adr = tilt.get("LimitAdr", 0)
        tilt_warnings = (other >> 16) & 0xFF
    _flag_adr = tilt.get("FlagAdr", 0)
    # no switch names outside WPC: slam tilt is always switch 7 (Whitestar raises no switch events)
    Switches.subscribe(6 if _limit_adr else "Slam Tilt", slam_tilt)
    schedule(poll, 20000, _POLL_MS)


def slam_tilt(switch_index):
    send_origin_message("slam_tilt", {"ball": _last_ball >> 3, "player": _last_ball & 7})


def save():
    record = read_record("extras", 0)
    record["other"] = (_SAVED << 24) | ((tilt_warnings or 0) << 16) | (searches or 0)
    write_record("extras", record, 0)


def poll():
    global searches, tilt_left, _last_round, _last_left, _last_ball, _banked, _was_one
    if _search_adr or _signature:
        if _search_adr:
            search_round = shadowRam[_search_adr]
        else:
            search_round = int(_signature in shadowRam)
            if _one:
                search_round = int(_was_one and not search_round)
                _was_one = _one in shadowRam
        if search_round and search_round != _last_round:
            searches = min(searches + 1, 0xFFFF)
            save()
            send_origin_message("ball_search", {"round": search_round, "count": searches})
        _last_round = search_round

    if _tilt_adr or _flag_adr:
        ball = DataMapper.get_ball_in_play()
        if ball == 0:
            _last_ball = 0
            return
        ball = (ball << 3) | DataMapper.get_player_up()
        if ball != _last_ball:
            _banked = 0
        left = shadowRam[_tilt_adr] if _tilt_adr else 0
        if _limit_adr:
            left = max(shadowRam[_limit_adr] - left, 0)
        if _flag_adr:
            left = 0 if shadowRam[_flag_adr] & 2 else left + 1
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
    _banked = 0
    if _limit_adr:
        # most hits the game's own count can hold before it tilts
        limit = shadowRam[_limit_adr] + (1 if _flag_adr else 0)
        _banked = max(warnings - limit, 0)
        shadowRam[_tilt_adr] = limit - (warnings - _banked)
    else:
        shadowRam[_tilt_adr] = warnings
    _last_left = warnings - _banked


def set_tilt_warnings(warnings, every_ball):
    """Give the ball in play this many tilt warnings. every_ball keeps doing it for each new ball; 0 goes back to the game's setting."""
    global tilt_warnings
    if every_ball:
        tilt_warnings = warnings
        save()
    if warnings and _last_ball:
        give_tilt_warnings(warnings)
