# This file is part of the Warped Pinball Vector Project.
# https://creativecommons.org/licenses/by-nc/4.0/
# This work is licensed under CC BY-NC 4.0
"""
Classics DataMapper

Translation layer between Classics machine data formats (shadow RAM, JSON configs)
and the MicroPython application. Handles all data format conversions including
BCD scores, ASCII/Type3 initials, and other Classics-specific encodings.

This module provides functions to read and write data from/to shadow RAM,
converting between machine formats and usable Python data structures.
"""

import time

from logger import logger_instance
log = logger_instance
import SharedState as S
from Shadow_Ram_Definitions import shadowRam


def on_game_reboot():
    """Reboot-time hook called by backend.app_reboot_game (/api/game/reboot).

    Runs while the main board is held in reset. Zeroes the 5101 battery-backed
    NV window (0x200-0x2FF) so the game powers back up with a blank NV area;
    copy_to_fram then mirrors the zeros into FRAM. The 0x000-0x1FF scratch
    region is left alone - the game re-initializes it on boot anyway.
    """
    for i in range(0x200, 0x300):
        shadowRam[i] = 0x00
    log.log("DATAMAPPER: shadow RAM NV window 0x200-0x2FF wiped on game reboot")


def _bcd_to_int(score_bytes):
    """
    Convert BCD (Binary Coded Decimal) bytes from Classics machine format to integer.

    Classics uses standard BCD encoding where each byte contains two decimal digits
    (high nibble and low nibble). Invalid digits (>9) are treated as 0.
    Typically handles 4 BCD bytes for 8-digit scores.
    
    Args:
        score_bytes: bytearray or list of BCD-encoded bytes
        
    Returns:
        int: Decoded integer value
    """
    score = 0
    for byte in score_bytes:
        high_digit = byte >> 4
        low_digit = byte & 0x0F
        
        # Sanitize invalid BCD digits
        if low_digit > 9:
            low_digit = 0
        if high_digit > 9:
            high_digit = 0
            
        score = score * 100 + high_digit * 10 + low_digit
    return score



def _reversed_digit_score(base_adr, num_digits):
    """
    Decode a score stored as one decimal digit per byte (upper nibble),
    least-significant digit first (byte at base_adr is the ones digit,
    base_adr+1 is the tens digit, etc). Invalid digits, including the
    0xF blanking code used to suppress a leading zero, are treated as 0
    (which is a no-op on the leading digit).

    Args:
        base_adr: Address of the least-significant digit byte
        num_digits: Number of digit bytes to read

    Returns:
        int: Decoded integer value
    """
    score = 0
    for i in range(num_digits - 1, -1, -1):
        digit = shadowRam[base_adr + i] >> 4
        if digit > 9:
            digit = 0
        score = score * 10 + digit
    return score


def _read_score(base_adr, in_play):
    """
    Decode a score at base_adr according to InPlay.Type:
    - Type 30, 33, 35, 36 or 37: one decimal digit per byte, upper nibble, least-significant
      digit first (see _reversed_digit_score).
    - Type 31 or 32: packed BCD, 7 decimal digits across 4 bytes (upper and
      lower nibbles of each byte), most-significant byte first (see
      _bcd_to_int).
    - Type 34: packed BCD, 6 decimal digits across 3 bytes (early MPU-200 OS:
      Meteor, Galaxy, Ali), most-significant byte first.
    """
    if in_play["Type"] in (31, 32, 34):
        return _bcd_to_int(shadowRam[base_adr : base_adr + (3 if in_play["Type"] == 34 else 4)])
    return _reversed_digit_score(base_adr, in_play["ScoreBytes"])


def read_high_scores():
    """
    Read and decode the high score from shadow RAM.

    Classics Type 30 high score:
    - Only 1 high score available, no initials
    - Same format as InPlay Type 30 scores: one decimal digit per byte in
      the upper nibble, least-significant digit first (ones digit at
      ScoreAdr, tens at ScoreAdr+1, ...), 0xF blank = 0
    - Digit count from HighScores.ScoreBytes, else InPlay.ScoreBytes, else 6

    Classics Type 32 high score:
    - Only 1 high score available, no initials
    - 7 decimal digits, packed BCD (both nibbles of each byte used), same
      4-byte big-endian format as InPlay Type 31 player scores (see
      _bcd_to_int)
    - Bytes read from ScoreAdr through ScoreAdr+3

    Classics Type 31 high score (early MPU-200 OS: Meteor, Galaxy, Ali):
    - Same as Type 32, but 6 digits packed BCD in 3 bytes (ScoreAdr..ScoreAdr+2)

    Returns:
        list: List of [initials, score] pairs
            Index 0-3: High scores 1-4 (only index 0 is populated)
            [[initials, score], ...] where initials is string, score is int
    """
    high_scores = [["", 0], ["", 0], ["", 0], ["", 0]]

    # Validate HighScores configuration exists
    if "HighScores" not in S.gdata:
        log.log("HighScores configuration missing")
        return high_scores

    try:
        high_score_type = S.gdata["HighScores"]["Type"]
        score_adr = S.gdata["HighScores"]["ScoreAdr"]

        if high_score_type == 30:
            # Same layout as InPlay Type 30 scores: one digit per byte (upper
            # nibble), ones digit at ScoreAdr, 0xF blank = 0.
            num_digits = S.gdata["HighScores"].get(
                "ScoreBytes", S.gdata.get("InPlay", {}).get("ScoreBytes", 6))
            high_scores[0][1] = _reversed_digit_score(score_adr, num_digits)

        elif high_score_type in (31, 32):
            # Packed BCD, most-significant byte first: Type 32 = 7 digits in
            # 4 bytes, Type 31 = 6 digits in 3 bytes.
            high_scores[0][1] = _bcd_to_int(shadowRam[score_adr : score_adr + (3 if high_score_type == 31 else 4)])

        else:
            log.log(f"DataMapper: Unsupported HighScores Type {high_score_type}")

    except (IndexError, KeyError) as e:
        log.log(f"High score read error: {e}")

    return high_scores


def write_high_scores(high_scores):
    """
    No-op: Classics do not support writing high scores back to shadow RAM.

    Args:
        high_scores: List of [initials, score] pairs (unused)

    Returns:
        bool: True, as if the write succeeded
    """
    return True


def read_in_play_scores():
    """
    Read the current in-play scores for all 4 players (Classics).

    InPlay.Type 30/33/35/36: one decimal digit per byte, upper nibble,
    least-significant digit first; Type 31/32: packed BCD, 7 digits in
    4 bytes; Type 34: packed BCD, 6 digits in 3 bytes. ScoreSpacing bytes between each player's block.

    Returns:
        list: List of [initials, score] pairs for 4 players
            [[initials, score], [initials, score], ...  ]
            Initials are always empty strings (not available in in-play data)
    """
    scores = get_live_scores(False)
    return [["", scores[0]], ["", scores[1]], ["", scores[2]], ["", scores[3]]]



_last_live_scores = [0, 0, 0, 0]


def get_live_scores(use_format=True):
    """
    Get live scores for all 4 players.

    If a game is active (get_game_active()), reads the current scores - from
    Formats.player_scores if a Format is active, otherwise from Classics shadow
    RAM (InPlay.Type 30/33/35/36: one decimal digit per byte, upper nibble,
    least-significant digit first; or InPlay.Type 31/32: packed BCD, 7
    decimal digits across 4 bytes, upper and lower nibbles; or InPlay.Type 34:
    packed BCD, 6 digits across 3 bytes; ScoreSpacing
    bytes between each player's block) - and caches the result. For InPlay.Type
    32/34 with ActiveScoreAdr configured, the currently up player's score (per
    PlayerUp) is instead read from ActiveScoreAdr, since that machine keeps a
    live copy of the up player's score there separate from the ScoreAdr block.
    If BlinkSaveAdr is configured and the up player's score bytes read back as
    all 0xFF (blanked while blinking), the score is read from BlinkSaveAdr +
    ScoreSpacing * (PlayerUp - 1) instead.
    If no game is active, shadow RAM is no
    longer reliable, so the last cached reading is returned instead - unless
    a read from InPlay.LastScoreAdr (the display digits, which still hold
    the final score after the game ends) agrees with the cache on at least
    3 of 4 players, in which case that reading is accepted as the new cache.

    Returns:
        list: List of 4 integer scores [score1, score2, score3, score4]
    """
    global _last_live_scores

    if not get_game_active():
        try:
            in_play = S.gdata["InPlay"]
            if in_play["Type"] in (30, 31, 32, 33, 34, 35, 36, 37) and "LastScoreAdr" in in_play:
                last_scores = [0, 0, 0, 0]
                for idx in range(4):
                    base_adr = in_play["LastScoreAdr"] + idx * in_play["ScoreSpacing"]
                    last_scores[idx] = _read_score(base_adr, in_play)

                matches = sum(1 for i in range(4) if last_scores[i] == _last_live_scores[i])
                if matches >= 3:
                    _last_live_scores = last_scores
        except Exception as e:
            log.log(f"DATAMAPPER: error getting LastScoreAdr scores: {e}")

        return list(_last_live_scores)

    scores = [0, 0, 0, 0]

    # Check if a Format is active
    try:
        if use_format is True and S.active_format.get("Id", 0) != 0:
            # Format is active - use player_scores from Formats module
            import Formats
            scores = list(Formats.player_scores)
            _last_live_scores = scores
            return scores
    except Exception as e:
        log.log(f"DATAMAPPER: error getting format scores: {e}")

    # No active format - read from shadow RAM
    try:
        in_play = S.gdata["InPlay"]
        if in_play["Type"] not in (30, 31, 32, 33, 34, 35, 36, 37):
            return scores

        for idx in range(4):
            base_adr = in_play["ScoreAdr"] + idx * in_play["ScoreSpacing"]
            scores[idx] = _read_score(base_adr, in_play)

        player_up = get_player_up()
        if 1 <= player_up <= 4:
            # Types 32/34 keep a live copy of the up player's score at ActiveScoreAdr
            if in_play["Type"] in (32, 34) and "ActiveScoreAdr" in in_play:
                up_adr = in_play["ActiveScoreAdr"]
                scores[player_up - 1] = _read_score(up_adr, in_play)
            else:
                up_adr = in_play["ScoreAdr"] + (player_up - 1) * in_play["ScoreSpacing"]

            # Up player's score blanked (display blinking) - use the saved
            # copy at BlinkSaveAdr, same width/spacing as ScoreAdr. Packed BCD
            # (31/32/34) blanks as whole 0xFF bytes; digit-per-byte types only
            # use the upper nibble, so any 0xF? byte is a blank digit
            if in_play["Type"] in (31, 32, 34):
                score_len = 3 if in_play["Type"] == 34 else 4
                blank_mask = 0xFF
            else:
                score_len = in_play["ScoreBytes"]
                blank_mask = 0xF0
            if "BlinkSaveAdr" in in_play and all((b & blank_mask) == blank_mask for b in shadowRam[up_adr : up_adr + score_len]):
                blink_adr = in_play["BlinkSaveAdr"] + (player_up - 1) * in_play["ScoreSpacing"]
                scores[player_up - 1] = _read_score(blink_adr, in_play)
    except Exception as e:
        log.log(f"DATAMAPPER: error getting in-play scores: {e}")

    _last_live_scores = scores
    return scores



def get_ball_in_play():
    """
    Get the current ball number in play (Classics).

    Reads the ball number from shadow RAM at BallInPlay.Address:
    - Type 30: low nibble of the byte
    - Type 31: high nibble of the byte (Bally -35 7-digit OS; the low
      nibble holds the number of players, see InPlay Type 33)
    - Type 32: Stern MPU-200 ball display byte, written by the game as
      $F0 | ball in play. Self test leaves its step counter (01, 02, ...)
      there, so the ball only counts when the upper nibble is F

    Returns:
        int: Ball number in play, or 0 if unavailable
    """
    try:
        ball_type = S.gdata["BallInPlay"]["Type"]
        if ball_type == 30:
            return shadowRam[S.gdata["BallInPlay"]["Address"]] & 0x0F
        if ball_type == 31:
            return shadowRam[S.gdata["BallInPlay"]["Address"]] >> 4
        if ball_type == 32:
            ball = shadowRam[S.gdata["BallInPlay"]["Address"]]
            return ball & 0x0F if (ball & 0xF0) == 0xF0 else 0
        return 0
    except Exception as e:
        log.log(f"DATAMAPPER: error in get_ball_in_play: {e}")
        return 0


def write_ball_in_play(ball_number):

    """
    Write the current ball number in play to shadow RAM.

    Type 30 writes the whole byte. Type 31 writes the high nibble and
    keeps the low nibble (number of players). Type 32 (MPU-200) writes the
    game's real ball counter at BallAdr ($37, or $31 on the early OS) and
    $F0 | ball to the ball display byte at Address; without BallAdr only the
    display changes and the game keeps its own ball count.

    Args:
        ball_number: int - Ball number to write (0-5)
        
    Returns:
        bool: True if successful, False otherwise
    """
    try:
        ball_config = S.gdata.get("BallInPlay", {})
        ball_type = ball_config.get("Type")
        if ball_type == 30:
            shadowRam[ball_config["Address"]] = ball_number
            return True
        if ball_type == 31:
            adr = ball_config["Address"]
            shadowRam[adr] = ((ball_number & 0x0F) << 4) | (shadowRam[adr] & 0x0F)
            return True
        if ball_type == 32:
            if "BallAdr" in ball_config:
                shadowRam[ball_config["BallAdr"]] = ball_number
            shadowRam[ball_config["Address"]] = 0xF0 | (ball_number & 0x0F)
            return True
        return False
    except Exception as e:
        log.log(f"DATAMAPPER: error in write_ball_in_play: {e}")

    return False


def get_player_up():
    """
    Get the current player number (whose turn it is).

    Classics store player-up as the 1-4 player number directly at the
    configured address (not 0-based). Vector tracks 4 players, so a player
    number above 4 (Six Million Dollar Man allows 6 players) is reported as
    0 - no tracked player is up while players 5 / 6 play.

    Returns:
        int: Player number (1-4) or 0 if not available
    """
    try:
        if "InPlay" in S.gdata and S.gdata["InPlay"].get("Type") in (30, 32, 33, 34, 35, 36, 37) and "PlayerUp" in S.gdata["InPlay"]:
            adr = S.gdata["InPlay"]["PlayerUp"]
            player_up = shadowRam[adr]
            return player_up if player_up <= 4 else 0
    except Exception as e:
        log.log(f"DATAMAPPER: error in get_player_up: {e}")

    return 0


def get_players_in_game():
    """
    Get the number of players in the current game.
    
    Classics store the player count at InPlay.Players - the whole byte,
    except Types 33 / 36 / 37 (Bally -35 7-digit OS) where it is the low nibble
    (the high nibble is the ball in play, BallInPlay Type 31). Capped at 4,
    the number of players Vector tracks (Six Million Dollar Man allows 6;
    only the first 4 scores are used).

    Returns:
        int: Number of players (1-4) or 0 if not available
    """
    try:
        in_play_type = S.gdata.get("InPlay", {}).get("Type")
        if in_play_type in (30, 32, 33, 34, 35, 36, 37) and "Players" in S.gdata["InPlay"]:
            players = shadowRam[S.gdata["InPlay"]["Players"]]
            if in_play_type in (33, 36, 37):
                players &= 0x0F
            return min(players, 4)
    except Exception as e:
        log.log(f"DATAMAPPER: error in get_players_in_game: {e}")

    return 0


def get_game_active():
    """
    Check if a game is currently active 

    Reads InPlay.GameActiveAdr from shadow RAM:
    - Types 30 / 32 / 33 / 34: 0 = inactive, non-zero = active.
    - Types 35 / 36: GameActiveAdr is the Game Over lamp byte (0x20C on
      Bally -17 / -35 and Stern MPU-100); bit 6 is 0 while the lamp is lit,
      so the game is active when bit 6 is 1. This works whether or not the
      match feature is enabled.
    - Type 37: as 36, but the Game Over lamp is bit 7 of GameActiveAdr
      (0x200 on Gold Ball / Grand Slam).
    If GameActiveAdr isn't configured, falls back to BallInPlay and treats
    a ball number of 1-5 as an active game.

    Returns:
        bool: True if game is active, False otherwise
    """
    try:
        in_play = S.gdata["InPlay"]
        if in_play["Type"] in (30, 32, 33, 34, 35, 36, 37):

            if "GameActiveAdr" not in in_play:
                return 1 <= get_ball_in_play() <= 5

            if in_play["Type"] in (35, 36):
                return (shadowRam[in_play["GameActiveAdr"]] & 0x40) != 0
            if in_play["Type"] == 37:
                return (shadowRam[in_play["GameActiveAdr"]] & 0x80) != 0

            return shadowRam[in_play["GameActiveAdr"]] != 0

    except Exception as e:
        log.log(f"DATAMAPPER: error get_game_active {e}")

    return False





def write_live_scores(scores):
    """
    No-op: Classics do not support writing live scores back to shadow RAM.

    Args:
        scores: List of 4 integer scores (unused)

    Returns:
        bool: True, as if the write succeeded
    """
    return True


# The web UI polls /api/game/status every 1500ms (scores.js) and only
# latches a "final" score snapshot from a poll where GameActive is still
# True. The hardware active flag can drop in the same instant the final
# score digit lands, so report GameActive True for a bit longer than one
# client poll interval after it actually goes false - this guarantees at
# least one poll sees the final score while still "active", regardless of
# how the two poll cycles happen to line up in time.
_GAME_ACTIVE_HOLD_MS = 3000
_game_inactive_since = None


def get_in_play_data():
    """
    Get comprehensive in-play game data.

    Returns a dictionary with:
        - GameActive: bool - Is a game currently running
        - BallInPlay: int - Current ball number (1-5, or 0)
        - PlayerUp: int - Current player (1-4, or 0)
        - PlayersInGame: int - Total players (1-4, or 0)
        - Scores: list - Current scores for all 4 players [int, int, int, int]

    If game is not active, most values will be 0/False.

    Returns:
        dict: Game state data
    """
    global _game_inactive_since

    data = {
        "GameActive": False,
        "BallInPlay": 0,
        "PlayerUp": 0,
        "PlayersInGame": 0,
        "Scores": [0, 0, 0, 0],
    }

    raw_active = get_game_active()
    if raw_active:
        _game_inactive_since = None
        reported_active = True
    else:
        if _game_inactive_since is None:
            _game_inactive_since = time.ticks_ms()
        reported_active = time.ticks_diff(time.ticks_ms(), _game_inactive_since) < _GAME_ACTIVE_HOLD_MS

    data["GameActive"] = reported_active

    # Get ball in play
    data["BallInPlay"] = get_ball_in_play()

    # Get player up
    data["PlayerUp"] = get_player_up()

    # Get players in game
    data["PlayersInGame"] = get_players_in_game()

    # Get live scores for all 4 players
    data["Scores"] = get_live_scores()

    #print("DATAMAPPER: get_in_play_data:", data)
    return data


def remove_machine_scores():
    """
    No-op: Classics do not support resetting machine high scores.
    """
    return



def match_in_play_with_high_score_initials(in_play_scores, high_scores):
    """
    Match in-play scores with high score initials.
    
    When a player achieves a high score, their in-play score will match
    one of the high scores. This function copies the initials from the
    high score list to the in-play score list for matching scores.
    
    Each high score initial is used only once to prevent duplicate assignments
    when players have identical scores.
    
    Args:
        in_play_scores: List of [initials, score] pairs from in-play data
        high_scores: List of [initials, score] pairs from high score data
    
    Returns:
        list: Updated in_play_scores with initials filled in where matches found
    """
    
    return in_play_scores



def get_flipper_state():
    """
    Read the flipper state from Classics shadow RAM.
    
    Returns the flipper state (left, right) at the configured flipper address.
    Type 1: Normal (left=bit1, right=bit0)
    Type 2: Reversed (left=bit0, right=bit1)
    
    Returns:
        tuple: (left, right) boolean values, or (0, 0) if not configured
    """
   
    
    return 0, 0






def get_modes():
    """
    Read game mode data from shadow RAM.
    
    Reads mode-specific data (like mission progress, fish caught, etc.)
    based on configuration in S.gdata["Modes"]. Each mode can have:
    - Address: Memory address (hex string "0x515" or integer)
    - Length: Number of bytes to read
    - Format: Data format ("u8", "BCD", etc.)
    - OffValue: Value threshold - mode excluded if value <= OffValue (optional)
    - Multiplier: Multiply result by this value (optional)
    
    Returns:
        dict: Dictionary with mode names as keys and their values
              Only includes modes where value > OffValue
              Returns empty dict if no modes configured
              Example: {"Fish Caught": 5, "Monster Fish": 1234}
    """
    modes_data = {}
    
    # Check if Modes configuration exists
    if "Modes" not in S.gdata:
        return modes_data
    
    try:
        for mode_name, mode_config in S.gdata["Modes"].items():
            # Parse address (could be hex string like "0x515" or integer)
            address = mode_config.get("Address", 0)
            if isinstance(address, str):
                # Convert hex string to integer
                address = int(address, 16) if address.startswith("0x") else int(address)
            
            # Get configuration parameters
            length = mode_config.get("Length", 1)
            data_format = mode_config.get("Format", "u8")
            multiplier = mode_config.get("Multiplier", 1)
            off_value = mode_config.get("OffValue", None)
            
            # Read bytes from shadow RAM
            mode_bytes = shadowRam[address : address + length]
            
            # Convert based on format
            if data_format == "u8":
                # Unsigned 8-bit integer
                value = mode_bytes[0] if len(mode_bytes) > 0 else 0
            elif data_format == "BCD":
                # BCD encoded
                value = _bcd_to_int(mode_bytes)
            elif data_format == "u16":
                # Unsigned 16-bit integer (little-endian)
                if len(mode_bytes) >= 2:
                    value = mode_bytes[0] | (mode_bytes[1] << 8)
                elif len(mode_bytes) == 1:
                    value = mode_bytes[0]
                else:
                    value = 0
            elif data_format == "u16be":
                # Unsigned 16-bit integer (big-endian)
                if len(mode_bytes) >= 2:
                    value = (mode_bytes[0] << 8) | mode_bytes[1]
                elif len(mode_bytes) == 1:
                    value = mode_bytes[0]
                else:
                    value = 0
            else:
                # Unknown format, treat as raw byte value
                log.log(f"DATAMAPPER: Unknown format '{data_format}' for mode '{mode_name}'")
                value = mode_bytes[0] if len(mode_bytes) > 0 else 0
            
            # Only include mode if value > OffValue (if OffValue is specified)
            if off_value is not None:
                if value > off_value:
                    modes_data[mode_name] = value * multiplier
            else:
                # No OffValue specified, always include
                modes_data[mode_name] = value * multiplier
    
    except Exception as e:
        log.log(f"DATAMAPPER: Error reading modes: {e}")

    return modes_data


def get_mode_champs():
    """
    No-op: Classics do not track mode champions.

    Returns:
        dict: Always empty (matches the /api/game/mode_champs contract).
    """
    return {}





def get_switches_tripped():
    """
    Read switch values from shadow RAM and return whether each switch is tripped.

    Returns:
        list: List of boolean values (True if switch value > 20, False otherwise), 
              or empty list if not configured or unsupported type.
    """
   

    return []




def write_switches_nominal():
    """
    Write a fixed value to all switch memory locations in shadow RAM.
    Uses the same address and length from the Switches section as get_switches().
    
    Args:
        value: The value to write to all switch locations (default: 20)
        
    Returns:
        bool: True if successful, False if not configured or unsupported type
    """
  
    return True
 

def print_switches():
    """
    Print the switch names and their values in two columns.
    Uses the list from get_switches_tripped() and the 'Names' list from S.gdata['Switches'].
    If a name is empty, display 'NotUsed' instead.
    """
    return


# ---------------------------------------------------------------------------
# Live game events: ball search, tilt, extra balls, balls in play, bonus.
# GameEvents.py polls the first two and sends them to Origin; GameStatus adds
# the rest to the live game state. Addresses come from the game ROM (ConfigTools).
# ---------------------------------------------------------------------------
SLAM_TILT = None  # no slam tilt switch to report
_balls = 0  # most balls seen home at once


def get_ball_search():
    """These games have no ball search."""
    return None


def get_tilt_left():
    """1 until the ball tilts, then 0: these games tilt on the first hit. None = no address for this title.

    "Tilt": {"Type": 30, "Address": a, "Mask": m}    the TILT lamp, 0 = lit
    """
    tilt = S.gdata.get("Tilt", {})
    if "Address" not in tilt:
        return None
    return 1 if shadowRam[tilt["Address"]] & tilt["Mask"] else 0


def can_write_tilt():
    """Never: the TILT lamp is read only, there are no warnings to give."""
    return False


def add_game_events(data):
    """Add extra balls waiting, balls in play and the end of ball bonus to the live game state.

    "ExtraBall": {"Type": 1, "Address": a}             a plain count
    "ExtraBall": {"Type": 2, "Address": a, "Mask": m}  the Shoot Again lamp (Bally, 0 = lit)
    "ExtraBall": {"Type": 3, "Address": a, "Mask": m}  a shoot again flag (Stern, 1 = set)
    "Multiball": {"Type": 2, "Address", "Out": [switches]}
        Balls installed - balls home (closed outhole, trough and lock
        switches). Switch n is bit (n-1)%8 of Address + (n-1)//8.
    "Bonus": {"Type": 1, "Address", "Unit", "Multiplier": rules}
        Bonus so far, before the multiplier: the count byte x Unit. rules is
        a list of [address, mask, value, multiplier] on the multiplier lamps:
        the first one where (byte & mask) == value gives the multiplier.
    """
    global _balls
    active = data.get("GameActive")
    extra = S.gdata.get("ExtraBall", {})
    if active and "Address" in extra:
        value = shadowRam[extra["Address"]]
        if extra["Type"] == 2:
            value = 0 if value & extra["Mask"] else 1
        elif extra["Type"] == 3:
            value = 1 if value & extra["Mask"] else 0
        data["ExtraBalls"] = value
    multi = S.gdata.get("Multiball", {})
    if "Out" in multi:
        # counted between games too: the most balls seen home at once is every ball installed
        adr = multi["Address"]
        home = 0
        for n in multi["Out"]:
            n -= 1
            home += (shadowRam[adr + (n >> 3)] >> (n & 7)) & 1
        if home > _balls:
            _balls = home
        if active:
            data["BallsInPlay"] = _balls - home
    bonus = S.gdata.get("Bonus", {})
    if active and "Address" in bonus:
        multiplier = 1
        for rule in bonus.get("Multiplier", ()):
            if shadowRam[rule[0]] & rule[1] == rule[2]:
                multiplier = rule[3]
                break
        data["Bonus"] = shadowRam[bonus["Address"]] * bonus["Unit"]
        data["BonusX"] = multiplier
