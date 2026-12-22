# This file is part of the Warped Pinball Vector Project.
# https://creativecommons.org/licenses/by-nc/4.0/
# This work is licensed under CC BY-NC 4.0
"""
Live game events read from a few bytes of the game's RAM: ball searches,
tilt warnings, extra balls, balls in play (multiball) and the end of ball
bonus. add_to_report() puts them in the live game state; ball searches and
tilts are also polled here and sent to Origin as they happen.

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
    "Tilt": {"Type": 30, "Address": a, "Mask": m}
        Bally and Stern MPU-100 classics, which tilt on the first hit: the
        TILT lamp (0 = lit). Tilts are reported, there are no warnings.
    "ExtraBall": {"Type": 1, "Address": a}
        Extra balls the player up has waiting, a plain count. The game counts
        one down as it goes into play, with the ball number unchanged.
    "ExtraBall": {"Type": 2, "Address": a, "Mask": m}
        The Shoot Again lamp (Bally, 0 = lit): 1 while lit, 0 when out.
    "ExtraBall": {"Type": 3, "Address": a, "Mask": m}
        A shoot again flag (Stern, 1 = set).
    "Multiball": {"Type": 1, "Installed", "Max", "Trough", "Held"}
        WPC's own count: min(installed, max) - trough - held in locks.
    "Multiball": {"Type": 2, "Address", "Out": [switch numbers], "Opto": [switch numbers]}
        Balls installed - balls home (closed outhole, trough and lock
        switches); switch n is bit (n-1)%8 of Address+(n-1)//8. Opto
        (optional) lists switches whose bit is 0 while a ball is there.
        On WPC, n is the matrix position (column-1)*8 + row.
    "Bonus": {"Type", "Address", "Unit", "Multiplier": rules}
        End of ball bonus so far, before the multiplier. Type 1: the byte at
        Address + "Offset" (default 0), times Unit. Type 2: "Length" BCD
        bytes from Address, most significant first, times Unit. rules is a
        list of [address, mask, value, multiplier]: the first rule where
        (byte & mask) == value gives the multiplier, 1 when none matches.

Every search round is sent to Origin as "ball_search". What is kept is one
number, the searches per game as a running average over about the last 100
games (the admin can reset it). Tilt warnings, tilts and slam tilts go to
Origin as "tilt_warning", "tilt" and "slam_tilt". The warnings left can be
written, now or at the start of every ball until the board restarts, for more
leniency or sudden death.
"""
import DataMapper
import SharedState as S
from micropython import const
from origin import send_origin_message
from Shadow_Ram_Definitions import shadowRam
from SPI_DataStore import read_record, write_record

_POLL_MS = const(250)
# top byte of the extras record's spare field once it holds the average: marker, games, average
_SAVED = const(0xB6)
_GAMES = const(100)  # games the average runs over

searches = None  # search rounds since the board started, None = not available on this title
average = 0  # searches per game in 256ths, over the last games (up to _GAMES)
games = 0
tilt_left = None  # hits the ball in play can take before it tilts, 0 = tilted, None = not available
tilt_warnings = None  # warnings given at the start of every ball until restart, 0 = the game's own setting, None = not available

_search_adr = 0
_signature = None  # System 11: bytes to look for anywhere in RAM
_one = None  # the signature with the countdown at 1 behind it
_was_one = False
_tilt_adr = 0
_limit_adr = 0  # not on WPC
_flag_adr = 0  # Whitestar and Data East only
_tilt_mask = 0  # classics only: the TILT lamp bit
_last_round = 0
_game_start = None  # the searches count when the game in play began
_last_left = 0
_last_ball = 0
_banked = 0  # warnings owed beyond what the game's limit can hold (not on WPC)
_installed = 0  # most balls seen home at once: every ball installed, once a game has ended


def initialize():
    global searches, average, games, tilt_warnings, _search_adr, _signature, _one, _tilt_adr, _limit_adr, _flag_adr, _tilt_mask
    search = S.gdata.get("BallSearch", {})
    tilt = S.gdata.get("Tilt", {})
    if search.get("Type") not in (1, 2, 10, 20) and tilt.get("Type") not in (1, 10, 20, 21, 30):
        return
    import Switches
    from phew.server import schedule

    if search.get("Type") in (1, 2, 10, 20):
        _search_adr = search.get("Address", 0)
        if "Signature" in search:
            _signature = bytes(search["Signature"])
            if search["Type"] == 2:
                _one = _signature + b"\x01"
        searches = 0
        other = read_record("extras", 0)["other"]
        if other >> 24 == _SAVED:
            games = (other >> 16) & 0xFF
            average = other & 0xFFFF
    if tilt.get("Type") in (1, 10, 20):
        _tilt_adr = tilt["Address"]
        _limit_adr = tilt.get("LimitAdr", 0)
        tilt_warnings = 0
    _flag_adr = tilt.get("FlagAdr", 0)
    if tilt.get("Type") == 30:
        _tilt_adr = tilt["Address"]
        _tilt_mask = tilt["Mask"]
    else:
        # no switch names outside WPC: slam tilt is always switch 7 (Whitestar raises no switch events)
        Switches.subscribe(6 if _limit_adr else "Slam Tilt", slam_tilt)
    schedule(poll, 20000, _POLL_MS)


def slam_tilt(switch_index):
    send_origin_message("slam_tilt", {"ball": _last_ball >> 3, "player": _last_ball & 7})


def save():
    record = read_record("extras", 0)
    record["other"] = (_SAVED << 24) | (games << 16) | average
    write_record("extras", record, 0)


def poll():
    global searches, average, games, tilt_left, _last_round, _last_left, _last_ball, _banked, _was_one, _game_start
    ball = DataMapper.get_ball_in_play()
    if _search_adr or _signature:
        if _search_adr:
            search_round = shadowRam[_search_adr]
        else:
            search_round = int(_signature in shadowRam)
            if _one:
                search_round = int(_was_one and not search_round)
                _was_one = _one in shadowRam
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

    if _tilt_adr or _flag_adr:
        if ball == 0:
            _last_ball = 0
            return
        ball = (ball << 3) | DataMapper.get_player_up()
        if ball != _last_ball:
            _banked = 0
        left = shadowRam[_tilt_adr] if _tilt_adr else 0
        if _tilt_mask:
            left = 1 if left & _tilt_mask else 0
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
    """Give the ball in play this many tilt warnings. every_ball keeps doing it for each new ball until the board restarts; 0 goes back to the game's setting."""
    global tilt_warnings
    if every_ball:
        tilt_warnings = warnings
    if warnings and _last_ball:
        give_tilt_warnings(warnings)


def add_to_report(data, active):
    """Add this title's live game events to the live game state (only while a game is on)"""
    if active and searches is not None:
        # for the live page: a search is a rise in the count, a danger or tilt a drop in the hits left
        data["BallSearches"] = searches
    if active and tilt_left is not None:
        data["TiltLeft"] = tilt_left
    bonus = S.gdata.get("Bonus", {})
    if active and bonus.get("Type"):
        data["Bonus"], data["BonusX"] = read_bonus(bonus)
    extra = S.gdata.get("ExtraBall", {})
    if active and extra.get("Type") == 1:
        data["ExtraBalls"] = shadowRam[extra["Address"]]
    elif active and extra.get("Type") == 2:
        data["ExtraBalls"] = 0 if shadowRam[extra["Address"]] & extra["Mask"] else 1
    elif active and extra.get("Type") == 3:
        data["ExtraBalls"] = 1 if shadowRam[extra["Address"]] & extra["Mask"] else 0
    multi = S.gdata.get("Multiball", {})
    if active and multi.get("Type") == 1:
        installed = min(shadowRam[multi["Installed"]], shadowRam[multi["Max"]])
        data["BallsInPlay"] = max(0, installed - shadowRam[multi["Trough"]] - shadowRam[multi["Held"]])
    elif multi.get("Type") == 2:
        # counted between games too, to learn how many balls the machine has
        home = balls_home(multi)
        if active:
            data["BallsInPlay"] = _installed - home


def balls_home(multi):
    """Count the closed Out switches and learn how many balls the machine has from the most seen at once."""
    global _installed
    adr = multi["Address"]
    home = 0
    for n in multi["Out"]:
        n -= 1
        home += (shadowRam[adr + (n >> 3)] >> (n & 7)) & 1
    for n in multi.get("Opto", ()):
        n -= 1
        home += 1 - ((shadowRam[adr + (n >> 3)] >> (n & 7)) & 1)
    if home > _installed:
        _installed = home
    return home


def read_bonus(cfg):
    """End of ball bonus as (points before the multiplier, multiplier)"""
    adr = cfg["Address"]
    if cfg["Type"] == 2:
        value = 0
        for b in shadowRam[adr : adr + cfg.get("Length", 1)]:
            value = value * 100 + (b >> 4) * 10 + (b & 0x0F)
    else:
        value = shadowRam[adr] + cfg.get("Offset", 0)
    multiplier = 1
    for rule in cfg.get("Multiplier", ()):
        if shadowRam[rule[0]] & rule[1] == rule[2]:
            multiplier = rule[3]
            break
    return value * cfg.get("Unit", 1), multiplier
