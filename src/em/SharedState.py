# Common firmware version shared by all builds
VectorVersion = "2.1.0"
# TODO this should not be duplicated from common/origin.py if we forget to update both places EMs will always think they are out of date


# counts game start cycles
gameCounter = 0

# result of update operation
update_load_result = None

# install fault flag
faults = []

# game data  (specific title data)
gdata = {"numberOfPlayers": 2, "digitsPerPlayer": 4, "dummy_reels": 0}

# game status
game_status = {}

# latest.json's signed release record ({"payload", "signature"}, about 2 KB) and when it was
# last asked for.  Kept here, not in update.py, so update.py can be unloaded between checks.
release = None
release_tried = 0

# Timestamp (ticks_ms) of the most recent sensor channel activation.
# Written by ScoreTrack.processAndRun(); read by the sensor-activity poll endpoint.
sensor_last_hit_ms = 0

# Sensor activity level for admin sensitivity indicator.
# 0 = off (no channels), 1 = green (one channel), 2 = red (more than one channel).
sensor_activity_level = 0
