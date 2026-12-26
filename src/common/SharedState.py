VectorVersion = "2.1.11"

# counts game start cycles
gameCounter = 0

# result of update operation
update_load_result = None

# install fault flag
faults = []

# game data  (speicifc title data)
gdata = {}

# game status
game_status = {}

# latest-v2.json's signed release record ({"payload", "signature"}, about 2 KB) and when it was
# last asked for.  Kept here, not in update.py, so update.py can be unloaded between checks.
release = None
release_tried = 0
