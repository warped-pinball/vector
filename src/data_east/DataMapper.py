# This file is part of the Warped Pinball Vector (DataEast) Project.
# https://creativecommons.org/licenses/by-nc/4.0/
# This work is licensed under CC BY-NC 4.0
"""
Data East DataMapper

Translation layer between machine data formats (shadow RAM, JSON configs)
and the MicroPython application. Handles all data format conversions including
BCD scores, packed initials, and other machine-specific encodings.
"""

from logger import logger_instance
log = logger_instance

import SharedState as S
from Shadow_Ram_Definitions import shadowRam
import faults
    


def _bcd_to_int(bcd_bytes):
    """
    Convert BCD (Binary Coded Decimal) bytes from machine format to integer.
    """
    result = 0
    for byte in bcd_bytes:
        high_digit = (byte >> 4) & 0x0F
        low_digit = byte & 0x0F
        
        # Sanitize invalid BCD digits
        if high_digit > 9:
            high_digit = 0
        if low_digit > 9:
            low_digit = 0
            
        result = result * 100 + high_digit * 10 + low_digit
    return result


def _int_to_bcd(value, num_bytes):
    """
    Convert integer to BCD (Binary Coded Decimal) bytes for machine format.
        zero padded output 
    """
    result = bytearray(num_bytes)
    for i in range(num_bytes - 1, -1, -1):
        low_digit = value % 10
        value //= 10
        high_digit = value % 10
        value //= 10
        result[i] = (high_digit << 4) | low_digit
    return result


def _digits_to_int(digit_bytes):
    """
    Convert one-digit-per-byte data (lower nibble, most significant first) to integer.
    Used by Type 27 (RoboCop): 0 6 2 5 1 0 0 = 625100
    """
    result = 0
    for byte in digit_bytes:
        digit = byte & 0x0F
        if digit > 9:
            digit = 0
        result = result * 10 + digit
    return result


def _initials_validate(initials):
    """
       ASCII encoded with limited character set
       @ = ' ' in many cases...
       Single 'A' = no initials entered at game end
    """
     # Ensure initials is a string
    if not isinstance(initials, str):
        initials = str(initials) if initials else ""
    
    if not initials:
        return "   "
        
    initials = initials.replace('@', ' ')  # Replace '@' with space
    # Allow any character from ASCII 0x40 to 0x5A, convert lowercase to uppercase

    clean_str = ""
    for c in initials:
        code = ord(c)
        # Convert lowercase to uppercase if in a-z
        if 0x61 <= code <= 0x7A:
            code = code - 0x20
        # Replace numbers (0-9) with space
        if 0x30 <= code <= 0x39:
            clean_str += ' '
        elif 0x40 <= code <= 0x5A:
            clean_str += chr(code)

    if clean_str == "A":  #single A means timeout during intiials entry - clear for claim score
        clean_str = '   '

    # Pad or truncate to 3 characters
    clean_str = clean_str + ' ' * 3
    clean_str = clean_str[:3]
   
    result_bytes = bytearray(3)
    for i in range(3):
        result_bytes[i] = ord(clean_str[i])

    return clean_str, result_bytes


def read_high_scores():
    """
    Read and decode the high scores
        Returns with 6 or 4 numeric high scores
        and intitals intials
    """
    highScores = [["", 0], ["", 0], ["", 0], ["", 0], ["", 0], ["", 0] ]
    #print("HIGH SCORES: DataMapper ")  #,highScores)

    # Validate HighScores configuration exists
    if "HighScores" not in S.gdata:
        log.log("HighScores configuration missing")
        return highScores
        
    try:
        if S.gdata["HighScores"]["Type"] < 20:  
            log.log("Data Mapper: HS return less than 20")
            return highScores

        NumberOfScores=S.gdata["HighScores"]["NumberOfScores"]
    except KeyError as e:
        log.log(f"HighScores config missing field: {e}")
        return highScores
    
    try:
        if S.gdata["HighScores"]["Type"] == 20:  
            for idx in range(NumberOfScores):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]           
                scoreBytes = ( shadowRam[scoreAddress : scoreAddress + 4] ) 
                highScores[idx][1] = _bcd_to_int(scoreBytes)
                highScores[idx][1] = highScores[idx][1] * S.gdata["HighScores"].get("Multiplier", 1)

        elif S.gdata["HighScores"]["Type"] == 24:          
            for idx in range(NumberOfScores):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]            
                scoreAddressMSB = S.gdata["HighScores"]["ScoreAdr"] + 24 + idx   # one MSByte         
        
                scoreBytes = [shadowRam[scoreAddressMSB]]   #One MSbyte
                scoreBytes.extend( shadowRam[scoreAddress : scoreAddress + 4] ) 

                highScores[idx][1] = _bcd_to_int(scoreBytes)
                if highScores[idx][1] < 1000:
                    highScores[idx][1] = 0      

        elif S.gdata["HighScores"]["Type"] == 25:
            for idx in range(NumberOfScores):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                scoreBytes = ( shadowRam[scoreAddress : scoreAddress + 5] )
                highScores[idx][1] = _bcd_to_int(scoreBytes) * S.gdata["HighScores"].get("Multiplier", 1)
                
        elif S.gdata["HighScores"]["Type"] == 27:  
            for idx in range(NumberOfScores):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                # Each byte contains only one digit (0-9) in lower nibble
                highScores[idx][1] = _digits_to_int(shadowRam[scoreAddress : scoreAddress + 7])
        else:
            log.log(f"Unknown HighScores Type: {S.gdata['HighScores']['Type']}")
        
        #scores done now add intiials
        if "InitialAdr" in S.gdata["HighScores"] and S.gdata["HighScores"]["InitialAdr"] != 0:
            for idx in range(NumberOfScores):
                initial_start = S.gdata["HighScores"]["InitialAdr"] + idx * S.gdata["HighScores"]["InitialSpacing"]
                initials_bytes = shadowRam[initial_start : initial_start + 3]               
                try:
                    initials_str = ''.join(chr(b) for b in initials_bytes)
                    highScores[idx][0], bytes_val = _initials_validate(initials_str)
                except Exception as e:
                    log.log(f"Invalid initials data at index {idx}: {e}")
                    highScores[idx][0] = ""
                    
                if highScores[idx][0] in ["???", "", None, "   "]:  # no player, allow claim
                    highScores[idx][0] = ""

    except (IndexError, KeyError, ValueError) as e:        
        log.log(f"High score read error: {e}")

    return highScores


def remove_machine_scores():
    """
    Remove/reset machine high scores to prepare for forced initial entry.

    Writes descending placeholder scores with blank initials (via
    write_high_scores) so any score a player earns during the game
    will beat a placeholder and trigger initials entry on the machine.
    """
    if "HighScores" not in S.gdata:
        return

    log.log(f"DATAMAPPER: Remove machine scores type {S.gdata['HighScores'].get('Type')}")

    number_of_scores = S.gdata["HighScores"].get("NumberOfScores", 4)
    placeholder_scores = [["", 600 - idx * 100] for idx in range(number_of_scores)]
    write_high_scores(placeholder_scores)



def write_high_scores(highScores):
    """
        Write high scores and initials to shadow RAM.
        
        Args:
            highScores: List of [initials, score] pairs, e.g. [["AAA", 10000], ["BBB", 5000], ...]
                    Can contain 4 or 6 entries (only writes as many as config allows)
        
        Returns:
            bool: True if successful, False otherwise
    """
    
    # Validate HighScores configuration exists
    if "HighScores" not in S.gdata:    
        log.log("HighScores configuration missing")
        return False

    try:
        if S.gdata["HighScores"]["Type"] < 20:  
            log.log("Data Mapper: HS Type < 20, write not supported")
            return False

        NumberOfScores = S.gdata["HighScores"]["NumberOfScores"]
    except KeyError as e:
        log.log(f"HighScores config missing field: {e}")
        return False
    
    # Filter out entries with zero score and empty initials
    filtered_scores = []
    for entry in highScores:
        initials = entry[0] if entry[0] else ""
        score = entry[1] if len(entry) > 1 else 0
        # Keep entry if it has either non-empty initials or non-zero score
        if initials.strip() or score > 0:
            filtered_scores.append(entry)
    
    # Limit to the number of scores the config supports
    entries_to_write = min(len(filtered_scores), NumberOfScores)
    
    # Use filtered list for writing
    highScores = filtered_scores
    
    try:
        if S.gdata["HighScores"]["Type"] == 20:
            # Type 20: 4-byte BCD scores with multiplier
            for idx in range(entries_to_write):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                
                # Apply reverse multiplier if present
                score = highScores[idx][1]
                multiplier = S.gdata["HighScores"].get("Multiplier", 1)
                if multiplier > 1:
                    score = score // multiplier
                
                # Convert to 4-byte BCD
                scoreBytes = _int_to_bcd(score, 4)
                shadowRam[scoreAddress : scoreAddress + 4] = scoreBytes

                #backup high score adjustments (same layout, inside the adjustment checksum)
                #  game resets the table to these at game over if live #1 is lower - keep them equal
                if S.gdata["HighScores"].get("ScoreAdrNV",0) != 0:
                    scoreAddress = S.gdata["HighScores"]["ScoreAdrNV"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                    shadowRam[scoreAddress : scoreAddress + 4] = scoreBytes

        elif S.gdata["HighScores"]["Type"] == 24:
            # Type 24: 5-byte BCD (1 MSB + 4 bytes)
            for idx in range(entries_to_write):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                scoreAddressMSB = S.gdata["HighScores"]["ScoreAdr"] + 24 + idx
                
                score = highScores[idx][1]
                scoreBytes = _int_to_bcd(score, 5)
                
                # Write MSB separately
                shadowRam[scoreAddressMSB] = scoreBytes[0]
                shadowRam[scoreAddress : scoreAddress + 4] = scoreBytes[1:5]

                #backup high score adjustments (game resets the table to these at game over if live #1 is lower)
                if S.gdata["HighScores"].get("ScoreAdrNV",0) != 0:
                    scoreAddress = S.gdata["HighScores"]["ScoreAdrNV"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                    scoreAddressMSB = S.gdata["HighScores"]["ScoreAdrNV"] + 24 + idx
                    shadowRam[scoreAddressMSB] = scoreBytes[0]
                    shadowRam[scoreAddress : scoreAddress + 4] = scoreBytes[1:5]


        elif S.gdata["HighScores"]["Type"] == 25:
            # Type 25: 5-byte BCD scores with multiplier
            for idx in range(entries_to_write):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]

                score = highScores[idx][1]

                # Apply reverse multiplier if present
                multiplier = S.gdata["HighScores"].get("Multiplier", 1)
                if multiplier > 1:
                    score = score // multiplier

                # Convert to 5-byte BCD
                scoreBytes = _int_to_bcd(score, 5)
                shadowRam[scoreAddress : scoreAddress + 5] = scoreBytes

                #backup high score adjustments (same layout, inside the adjustment checksum)
                if S.gdata["HighScores"].get("ScoreAdrNV",0) != 0:
                    scoreAddress = S.gdata["HighScores"]["ScoreAdrNV"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                    shadowRam[scoreAddress : scoreAddress + 5] = scoreBytes

        elif S.gdata["HighScores"]["Type"] == 27:
            # Type 27: 7 bytes, one digit per byte in lower nibble
            for idx in range(entries_to_write):
                scoreAddress = S.gdata["HighScores"]["ScoreAdr"] + idx * S.gdata["HighScores"]["ScoreSpacing"]
                
                score = highScores[idx][1]
                
                # Convert to BCD first (4 bytes = 8 digits, but we need 7)
                scoreBytes = _int_to_bcd(score, 4)
                
                # Unpack BCD bytes into individual digit bytes
                digitBytes = bytearray(7)
                digit_idx = 6  # Start from rightmost position
                for bcd_byte in reversed(scoreBytes):
                    low_digit = bcd_byte & 0x0F
                    high_digit = (bcd_byte >> 4) & 0x0F
                    
                    if digit_idx >= 0:
                        digitBytes[digit_idx] = low_digit
                        digit_idx -= 1
                    if digit_idx >= 0:
                        digitBytes[digit_idx] = high_digit
                        digit_idx -= 1
                
                shadowRam[scoreAddress : scoreAddress + 7] = digitBytes
        else:
            faults.raise_fault(faults.CONF01, f"Unknown HighScores Type: {S.gdata['HighScores']['Type']}")
            log.log(f"Unknown HighScores Type: {S.gdata['HighScores']['Type']}")
            return False
        
        # Write initials if configured
        if "InitialAdr" in S.gdata["HighScores"] and S.gdata["HighScores"]["InitialAdr"] != 0:
            for idx in range(entries_to_write):
                initial_start = S.gdata["HighScores"]["InitialAdr"] + idx * S.gdata["HighScores"]["InitialSpacing"]
                
                # Get initials (ensure it's a string, default to spaces if empty)
                initials = highScores[idx][0]
                if not isinstance(initials, str) or not initials:
                    initials = "   "
                                
                # Convert to bytes
                _,initials_bytes = _initials_validate(initials)                
                shadowRam[initial_start : initial_start + 3] = initials_bytes
        
        log.log(f"Successfully wrote {NumberOfScores} high scores to shadow RAM")
        _set_adjustment_checksum()
        return True

    except (IndexError, KeyError, ValueError) as e:
        faults.raise_fault(faults.SFWR00, f"Error writing high scores: {e}")
        log.log(f"High score write error: {e}")
        return False


def get_ball_in_play():
    """
        Get the ball in play number (1-5). 0 if game over or no config
        only accept Data East TYPE 20 / 21
    """
    try:
        ball_in_play = S.gdata["BallInPlay"]
        if ball_in_play["Type"] in (20, 21):
            # Type 21 (RoboCop): ball is left at balls per game + 1 after game over, game over flag is non-zero
            if ball_in_play["Type"] == 21 and shadowRam[ball_in_play["GameOverAdr"]] != 0:
                return 0
            ret_value = shadowRam[ball_in_play["Address"]]
            return ret_value

    except Exception as e:
        log.log(f"DATAMAP: error in get_ball_in_play: {e}")
    return 0


def get_game_active():
    """
    Check if a game is currently active.
    
    For Data East, uses ball in play to determine if game is active.
    A game is active if ball_in_play is non-zero.
    
    Returns:
        bool: True if game is active, False otherwise
    """
    return get_ball_in_play() != 0


def write_ball_in_play(ball_number):
    """
    Write the ball in play number to shadow RAM.
    
    Data East Type 20 ball tracking:
    - Direct byte value at configured address
    - 1-5 for balls in play, 0 for game over
    
    Args:
        ball_number: int - Ball number to write (0-5)
        
    Returns:
        bool: True if successful, False otherwise
    """
    try:
        if S.gdata.get("BallInPlay", {}).get("Type") in (20, 21):
            ball_adr = S.gdata["BallInPlay"]["Address"]
            # 5 = "last ball": use the game's balls per game setting (alpha games end only at ball == balls per game + 1)
            if ball_number == 5 and S.gdata["BallInPlay"].get("BallsPerGameAdr", 0) != 0:
                ball_number = shadowRam[S.gdata["BallInPlay"]["BallsPerGameAdr"]]
            shadowRam[ball_adr] = ball_number
            return True
    except Exception as e:
        log.log(f"DATAMAPPER: error in write_ball_in_play: {e}")
    
    return False


def get_player_up():
    """
    Get the current player number (whose turn it is).
    
    Data East stores player-up at configured address.
    
    Returns:
        int: Player number (1-4) or 0 if not available
    """
    try:
        if S.gdata.get("InPlay", {}).get("PlayerUp", 0) != 0:
            adr = S.gdata["InPlay"]["PlayerUp"]
            return shadowRam[adr]
    except Exception as e:
        log.log(f"DATAMAPPER: error in get_player_up: {e}")
    
    return 0


def get_players_in_game():
    """
    Get the number of players in the current game.
    
    Data East stores player count at configured address.
    
    Returns:
        int: Number of players (1-4) or 0 if not available
    """
    try:
        if "Players" in S.gdata.get("InPlay", {}):
            adr = S.gdata["InPlay"]["Players"]
            return shadowRam[adr] & 0x7F   # alpha games set bit 7 at game over
    except Exception as e:
        log.log(f"DATAMAPPER: error in get_players_in_game: {e}")
    
    return 0


def write_live_scores(scores):
    """
    Write live scores to shadow RAM.
    
    Supports Data East Type 20, 24, 25, and 27 score formats.
    
    Args:
        scores: List of 4 integer scores [p1_score, p2_score, p3_score, p4_score]
        
    Returns:
        bool: True if write was successful, False otherwise
    """
    try:
        if not isinstance(scores, (list, tuple)) or len(scores) != 4:
            log.log(f"DATAMAPPER: invalid scores format, expected list of 4 integers")
            return False
        
        in_play_type = S.gdata["InPlay"]["Type"]
        
        if in_play_type == 20:
            # Type 20: Data East all in a row with multiplier
            multiplier = S.gdata["InPlay"].get("Multiplier", 1)
            for idx in range(4):
                score_start = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                score = scores[idx] // multiplier if multiplier > 1 else scores[idx]
                score_bcd = _int_to_bcd(score, S.gdata["InPlay"]["BytesInScore"])
                shadowRam[score_start : score_start + S.gdata["InPlay"]["BytesInScore"]] = score_bcd

        elif in_play_type == 24:
            # Type 24: Data East break after fourth byte, assume 5 bytes total
            for idx in range(4):
                score_bcd = _int_to_bcd(scores[idx], 5)
                score_start = S.gdata["InPlay"]["ScoreAdr"] + idx * 4
                score_fifth_byte_adr = S.gdata["InPlay"]["ScoreAdr"] + 16 + idx

                shadowRam[score_fifth_byte_adr] = score_bcd[0]
                shadowRam[score_start : score_start + 4] = score_bcd[1:5]

        elif in_play_type == 25:
            # Type 25: 5-byte BCD scores with multiplier
            multiplier = S.gdata["InPlay"].get("Multiplier", 1)
            for idx in range(4):
                scoreAddress = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                score = scores[idx] // multiplier if multiplier > 1 else scores[idx]
                score_bcd = _int_to_bcd(score, 5)
                shadowRam[scoreAddress : scoreAddress + 5] = score_bcd
                
        elif in_play_type == 27:
            # Type 27: Each byte contains only one digit in lower nibble
            for idx in range(4):
                scoreAddress = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                score_str = f"{scores[idx]:07d}"  # 7 digits
                for digit_idx in range(7):
                    shadowRam[scoreAddress + digit_idx] = int(score_str[digit_idx])
        else:
            log.log(f"DATAMAPPER: unsupported InPlay Type {in_play_type} for write_live_scores")
            return False
            
        return True
    except Exception as e:
        log.log(f"DATAMAPPER: error writing in-play scores: {e}")
        return False


def get_flipper_state():
    """
    Get the flipper state (stub for Data East).
    
    Data East does not currently support flipper state detection,
    so this always returns both flippers as down/inactive.
    
    Returns:
        tuple: (left, right) - Both False indicating flippers are down
    """
    return False, False


def get_switch_counts():
    """
    Read the game's own switch-health tables (Switches Type 20, read-only)
    and return a count per switch in the form Switches.get_diagnostics() expects.

    Tables at Address, 8 bytes each, one byte per column, bit = row:
      +0 not closed yet, +8 not opened yet (current period)
      +16 never closed, +24 stuck closed (previous 50 game period)
      +96 games played in current period (BCD)

    Returns:
        list: per switch, 50 if flagged in the previous period, games in the
              current period if flagged in the current period, else 0
    """
    switches_cfg = S.gdata.get("Switches")
    if not switches_cfg or switches_cfg.get("Type") != 20:
        return []

    address = switches_cfg.get("Address", 0)
    length = switches_cfg.get("Length", 0)
    try:
        games = _bcd_to_int([shadowRam[address + 96]])
        counts = [0] * length
        for idx in range(length):
            col, bit = divmod(idx, 8)
            mask = 1 << bit
            if (shadowRam[address + 16 + col] | shadowRam[address + 24 + col]) & mask:
                counts[idx] = 50
            elif (shadowRam[address + col] | shadowRam[address + 8 + col]) & mask:
                counts[idx] = games
        return counts
    except Exception as e:
        log.log(f"DATAMAPPER: Error reading switches: {e}")
        return []


def read_in_play_scores():
    """
    Read the current in-play scores for all 4 players.
    
    Data East Type 20+ in-play scores:
    - Reads directly from shadow RAM (not through formats)
    - Supports Types 20, 24, 25, 27
    
    Returns:
        list: List of [initials, score] pairs for 4 players
            [[initials, score], [initials, score], ...]
            Initials will be empty strings (not available in in-play data)
    """
    in_play_scores = [["", 0], ["", 0], ["", 0], ["", 0]]
    
    try:
        in_play_type = S.gdata.get("InPlay", {}).get("Type", 0)
        
        if in_play_type == 20:
            # Type 20: Data East all in a row with multiplier
            for idx in range(4):
                score_start = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                score_bytes = shadowRam[score_start : score_start + S.gdata["InPlay"]["BytesInScore"]]
                in_play_scores[idx][1] = _bcd_to_int(score_bytes) * S.gdata["InPlay"].get("Multiplier", 1)
        
        elif in_play_type == 24:
            # Type 24: Data East break after fourth byte, assume 5 bytes total
            for idx in range(4):
                score_start = S.gdata["InPlay"]["ScoreAdr"] + idx * 4
                score_fifth_byte_adr = S.gdata["InPlay"]["ScoreAdr"] + 16 + idx
                
                score_bytes = [shadowRam[score_fifth_byte_adr]]
                score_bytes.extend(shadowRam[score_start : score_start + 4])
                in_play_scores[idx][1] = _bcd_to_int(score_bytes)

        elif in_play_type == 25:
            # Type 25: 5-byte BCD scores with multiplier
            for idx in range(4):
                scoreAddress = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                scoreBytes = shadowRam[scoreAddress : scoreAddress + 5]
                in_play_scores[idx][1] = _bcd_to_int(scoreBytes) * S.gdata["InPlay"].get("Multiplier", 1)

        elif in_play_type == 27:
            # Type 27: Each byte contains only one digit (0-9) in lower nibble
            for idx in range(4):
                scoreAddress = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                in_play_scores[idx][1] = _digits_to_int(shadowRam[scoreAddress : scoreAddress + 7])
                
    except Exception as e:
        log.log(f"In-play scores read error: {e}")
    
    return in_play_scores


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
    used_high_score_indices = []

    for in_play_score in in_play_scores:
        for high_score_idx, high_score in enumerate(high_scores):
            if high_score_idx not in used_high_score_indices and in_play_score[1] == high_score[1] and in_play_score[1] != 0:
                in_play_score[0] = high_score[0]
                used_high_score_indices.append(high_score_idx)
                break

    return in_play_scores


def get_live_scores(use_format=True):
    """
    Get live scores for all 4 players.
    
    If a Format is active (active_format != 0), pulls scores from Formats.player_scores.
    Otherwise reads from Data East shadow RAM.
    
    Returns:
        list: List of 4 integer scores [score1, score2, score3, score4]
    """
    scores = [0, 0, 0, 0]
    
    # Check if a Format is active
    try:
        if use_format is True and S.active_format.get("Id", 0) != 0:
            # Format is active - use player_scores from Formats module
            import Formats
            scores = list(Formats.player_scores)
            return scores
    except Exception as e:
        log.log(f"DATAMAPPER: error getting format scores: {e}")
    
    # No active format - read from shadow RAM
    try:
        if S.gdata["InPlay"]["Type"] == 20:
            # Type 20: Data East all in a row with multiplier
            for idx in range(4):
                score_start = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                score_bytes = shadowRam[score_start : score_start + S.gdata["InPlay"]["BytesInScore"]]
                scores[idx] = _bcd_to_int(score_bytes) * S.gdata["InPlay"].get("Multiplier", 1)
        
        elif S.gdata["InPlay"]["Type"] == 24:
            # Type 24: Data East break after fourth byte, assume 5 bytes total
            for idx in range(4):
                score_start = S.gdata["InPlay"]["ScoreAdr"] + idx * 4
                score_fifth_byte_adr = S.gdata["InPlay"]["ScoreAdr"] + 16 + idx
                
                score_bytes = [shadowRam[score_fifth_byte_adr]]
                score_bytes.extend(shadowRam[score_start : score_start + 4])
                scores[idx] = _bcd_to_int(score_bytes)

        elif S.gdata["InPlay"]["Type"] == 25:
            # Type 25: 5-byte BCD scores with multiplier
            for idx in range(4):
                scoreAddress = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                scoreBytes = ( shadowRam[scoreAddress : scoreAddress + 5] )
                scores[idx] = _bcd_to_int(scoreBytes) * S.gdata["InPlay"].get("Multiplier", 1)

        elif S.gdata["InPlay"]["Type"] == 27:
            for idx in range(4):
                scoreAddress = S.gdata["InPlay"]["ScoreAdr"] + idx * S.gdata["InPlay"]["ScoreSpacing"]
                # Each byte contains only one digit (0-9) in lower nibble
                scores[idx] = _digits_to_int(shadowRam[scoreAddress : scoreAddress + 7])
    except Exception as e:
        log.log(f"DATAMAPPER: error getting in-play scores: {e}")

    return scores


def get_modes():
    """Mode reporting is not supported on Data East.

    Stub so the shared GameStatus.game_report() can call get_modes()
    uniformly across systems. Returns an empty dict (no active modes),
    matching the "no modes configured" return of systems that do support it.
    """
    return {}


def get_in_play_data():
    """
    Return dict with whatever we can gather up:
        players in game
        player up
        live scores
        game active (boolean)
    If game not active - fill with mostly zeroes    
    """
    data = {
        "GameActive": False,
        "BallInPlay": 0,
        "PlayerUp": 0,
        "PlayersInGame": 0,
        "Scores": [0, 0, 0, 0]
    }
    
    # Check if InPlay configuration exists and is valid
    if "InPlay" not in S.gdata or S.gdata["InPlay"].get("Type", 0) not in range(20, 30):
        return data

    data["BallInPlay"] = get_ball_in_play()        
    if data["BallInPlay"] != 0:
        data["GameActive"] = True
    
    # Get player up
    try:
        if S.gdata.get("InPlay", {}).get("PlayerUp", 0) != 0:
            adr = S.gdata["InPlay"]["PlayerUp"]
            data["PlayerUp"] = shadowRam[adr]
    except Exception:
        pass
    
    # Get players in game count
    try:
        if "Players" in S.gdata.get("InPlay", {}):
            adr = S.gdata["InPlay"]["Players"]
            data["PlayersInGame"] = shadowRam[adr] & 0x7F   # alpha games set bit 7 at game over
    except Exception as e:
        log.log(f"DATAMAP: error getting players in game: {e}")
    

    # Get live scores for all 4 players    
    data["Scores"] = get_live_scores()
          
    
    return data


def _set_adjustment_checksum():
    """
        calculate and write checksum into shadowram
    """
    if S.gdata["Adjustments"].get("Type", 0) == 20:
        startAdr = S.gdata["Adjustments"]["ChecksumStartAdr"]
        endAdr = S.gdata["Adjustments"]["ChecksumEndAdr"]
        resultAdr = S.gdata["Adjustments"]["ChecksumResultAdr"]
        checksum=0
        for i in range(startAdr,endAdr+1):
            checksum = checksum + shadowRam[i]
        shadowRam[resultAdr]=checksum & 0xFF


def set_message(message):
    """
        sets the custom message on the game display (fit to space avialable)
        turns on custom message
        and fixes checksum
    """  
    if S.gdata["DisplayMessage"].get("Type", 0) > 19:
        if S.gdata["DisplayMessage"]["Type"]==20:
            # 12 x 3 lines
            s=format_text_lines(message,12,3)

        elif S.gdata["DisplayMessage"]["Type"]==21:
            # 38 x 1 line
            s=format_text_lines(message,38,1)

        elif S.gdata["DisplayMessage"]["Type"]==22:
            # 14 x 3 lines
            s=format_text_lines(message,14,3)

        elif S.gdata["DisplayMessage"]["Type"]==23:
            # 16 x 3 lines
            s=format_text_lines(message,16,3)

        elif S.gdata["DisplayMessage"]["Type"]==24:
            # 21(24) x 2 lines.  21 visible, 24 in line
            s=format_text_lines(message,21,2)

        #copy string to shadow ram
        adr = S.gdata["DisplayMessage"]["Address"]
        
        # Write all lines contiguously to shadowRam
        offset = 0
        for line in s:
            for char in line:
                shadowRam[adr + offset] = ord(char)
                offset += 1
            if S.gdata["DisplayMessage"]["Type"]==24:
                offset += 3

        enable_message(True)
       



def enable_message(enable):
    """
        turn on/off display of the custom message
        fix checksum after messng with adjustment data
    """
    adr = S.gdata["Adjustments"].get("CustomMessageOn")
    if not adr:
        return
    shadowRam[adr] = 1 if enable else 0
    _set_adjustment_checksum()



def format_text_lines(text, line_length, num_lines):
    """
        Break a text string into multiple lines of fixed length.
        Tries to break on spaces first, then periods near center if needed.
        If text is too long, drops whole words from the end (keeping all numbers/periods).
    """
    
    #First check if text will fit in available space
    max_chars = line_length * num_lines
    text = text.strip()
    
    # Split into tokens (words and number groups)
    tokens = text.split()
    
    # Identify which tokens contain numbers or are just periods
    def has_number_or_period(token):
        return any(c.isdigit() or c == '.' for c in token)
    
    # Check if total text is too long - if so, drop words (but keep numbers)
    needs_word_dropping = len(text) > max_chars
    # Don't drop words just because a number is longer than one line - we can split numbers at periods
    
    # If we need to drop words, remove them (but keep numbers and periods)
    if needs_word_dropping:
        # Separate tokens into keepers (with numbers/periods) and droppable (pure words)
        keepers = []
        droppable = []
        for i, token in enumerate(tokens):
            if has_number_or_period(token):
                keepers.append((i, token))
            else:
                droppable.append((i, token))
        
        # Start with all keeper tokens
        result_tokens = dict(keepers)
        
        # Add droppable tokens from the beginning until we would exceed max_chars
        for idx, token in droppable:
            test_tokens = dict(result_tokens)
            test_tokens[idx] = token
            # Reconstruct in order
            test_text = ' '.join(test_tokens[i] for i in sorted(test_tokens.keys()))
            if len(test_text) <= max_chars:
                result_tokens[idx] = token
            else:
                break
        
        # Reconstruct text in original order
        text = ' '.join(result_tokens[i] for i in sorted(result_tokens.keys()))
    
    lines = []
    remaining = text
    
    for i in range(num_lines):
        if not remaining:
            # No more text, duplicate the previous line if available
            if lines:
                lines.append(lines[-1])
            else:
                lines.append(' ' * line_length)
            continue
        
        if len(remaining) <= line_length:
            # Remaining text fits in this line, center it with spaces on both sides
            padding = line_length - len(remaining)
            left_pad = padding // 2
            right_pad = padding - left_pad
            lines.append(' ' * left_pad + remaining + ' ' * right_pad)
            remaining = ""
            continue
        
        # Need to break the line
        break_pos = -1
        
        # First try to break on space within line_length
        for j in range(line_length - 1, -1, -1):
            if j < len(remaining) and remaining[j] == ' ':
                # Check if this break would leave content that won't fit
                lines_left = num_lines - i - 1
                if lines_left > 0:
                    remaining_after_break = remaining[j:].strip()
                    if len(remaining_after_break) > lines_left * line_length:
                        # This break would leave too much content, skip it
                        continue
                break_pos = j
                break
        
        if break_pos == -1:
            # No space found, try to break on period near center
            # Check if this looks like a number string (contains digits)
            has_digits = any(c.isdigit() for c in remaining[:min(line_length+5, len(remaining))])
            
            if has_digits:
                # For number strings, look for period near center to split at
                center = line_length // 2
                
                # Look for period near center (expanding search from center)
                # Search a bit beyond line_length for number strings
                search_range = min(line_length + 5, len(remaining))
                for offset in range(search_range):
                    # Check positions around center
                    pos_right = center + offset
                    pos_left = center - offset
                    
                    if pos_right < search_range and pos_right < len(remaining) and remaining[pos_right] == '.':
                        break_pos = pos_right + 1  # Include the period
                        break
                    if pos_left >= 0 and pos_left < len(remaining) and remaining[pos_left] == '.':
                        break_pos = pos_right + 1  # Include the period
                        break
            else:
                # For non-number strings, only search within line_length
                center = line_length // 2
                for offset in range(center):
                    pos_right = center + offset
                    pos_left = center - offset
                    
                    if pos_right < line_length and pos_right < len(remaining) and remaining[pos_right] == '.':
                        break_pos = pos_right + 1
                        break
                    if pos_left >= 0 and pos_left < len(remaining) and remaining[pos_left] == '.':
                        break_pos = pos_left + 1
                        break
        
        if break_pos == -1 or break_pos > line_length:
            # No good break point, just cut at line_length
            break_pos = line_length
        
        # Extract this line and pad with spaces on both sides
        line = remaining[:break_pos].strip()
        padding = line_length - len(line)
        left_pad = padding // 2
        right_pad = padding - left_pad
        lines.append(' ' * left_pad + line + ' ' * right_pad)
        
        # Move to next part
        remaining = remaining[break_pos:].strip()
    
    return lines


# ---------------------------------------------------------------------------
# Live game events: ball search, tilt, extra balls, balls in play, bonus.
# GameEvents.py polls the first two and sends them to Origin; GameStatus adds
# the rest to the live game state. Addresses come from the game ROM (ConfigTools).
# ---------------------------------------------------------------------------
SLAM_TILT = 6  # switch GameEvents reports as a slam tilt (always switch 7)
_balls = 0  # most balls seen home at once


def get_ball_search():
    """Ball search round under way, 0 = none. None = no address for this title.

    "BallSearch": {"Type": 20, "Address": a}
        One step up per round; after the last round the game starts again
        from 2, so any change to a value other than 0 is a round.
    """
    adr = S.gdata.get("BallSearch", {}).get("Address")
    return shadowRam[adr] if adr else None


def get_tilt_left():
    """Plumb bob hits the ball in play can take before it tilts, 0 = tilted. None = no address for this title.

    "Tilt": {"Type": 20, "Address": warnings given this ball, "LimitAdr": the adjustment, "FlagAdr": c}
        A hit with the count at the limit tilts and sets bit 1 of FlagAdr.
    "Tilt": {"Type": 21, "FlagAdr": c}
        Back to the Future to Hook: the tilted flag alone. Tilts are
        reported, warnings cannot be read or set.
    """
    tilt = S.gdata.get("Tilt", {})
    if "FlagAdr" not in tilt:
        return None
    if shadowRam[tilt["FlagAdr"]] & 2:
        return 0
    if "Address" not in tilt:
        return 1
    return max(shadowRam[tilt["LimitAdr"]] - shadowRam[tilt["Address"]], 0) + 1


def can_write_tilt():
    """True when this title's tilt count can be written (write_tilt_left)."""
    return "Address" in S.gdata.get("Tilt", {})


def write_tilt_left(warnings):
    """Set the hits left for the ball in play. Returns how many did not fit under the game's limit."""
    tilt = S.gdata["Tilt"]
    limit = shadowRam[tilt["LimitAdr"]] + 1
    over = max(warnings - limit, 0)
    shadowRam[tilt["Address"]] = limit - (warnings - over)
    return over


def add_game_events(data):
    """Add extra balls waiting and balls in play to the live game state.

    "ExtraBall": {"Type": 1, "Address": a}
        Extra balls the player up has waiting.
    "Multiball": {"Type": 2, "Address", "Out": [switches]}
        Balls installed - balls home (closed outhole, trough and lock
        switches). Switch n is bit (n-1)%8 of Address + (n-1)//8.
    """
    global _balls
    active = data.get("GameActive")
    adr = S.gdata.get("ExtraBall", {}).get("Address")
    if active and adr:
        data["ExtraBalls"] = shadowRam[adr]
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
