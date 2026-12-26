from binascii import hexlify
from gc import collect as gc_collect
from gc import threshold as gc_threshold
from hashlib import sha256 as hashlib_sha256
from time import sleep, time

import Pico_Led
import SharedState as S
import Switches
import uctypes
from ls import ls
from micropython import const
from phew.server import add_route as phew_add_route
from phew.server import schedule, unschedule_by_name
from Shadow_Ram_Definitions import SRAM_DATA_BASE, SRAM_DATA_LENGTH
from SPI_DataStore import memory_map as ds_memory_map
from SPI_DataStore import read_record as ds_read_record
from SPI_DataStore import write_record as ds_write_record
from ujson import dumps as json_dumps

#
# Constants
#
_WIFI_MAX_ATTEMPTS = const(2)
_AP_NAME = const("Warped Pinball")
# Authentication variables
challenges = {}
_CHALLENGE_EXPIRATION_SECONDS = const(60)
_AUTH_MAX_FAILURES = const(5)
_AUTH_LOCKOUT_SECONDS = const(30)
_RELEASE_REFRESH_MS = const(6 * 60 * 60 * 1000)
_auth_failures = 0
_boot_id = 0
_auth_locked_until = 0


#
# Standardized Route Functions
#
def route_wrapper(func):
    def wrapped_route(request):
        gc_collect()
        try:
            response = func(request)

            default_headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
            }

            if response is None:
                response = "ok", 200

            if type(response).__name__ == "generator":
                return response

            if isinstance(response, str):
                response = response, 200

            if isinstance(response, dict) or isinstance(response, list):
                response = json_dumps(response), 200

            if isinstance(response, tuple):
                # dict/list bodies (e.g. `return {"error": ...}, 400`) must be
                # serialized; the socket writer only accepts str/bytes
                if isinstance(response[0], (dict, list)):
                    response = (json_dumps(response[0]),) + response[1:]

                if len(response) == 2:
                    response = response[0], response[1], default_headers

                if len(response) == 3:
                    body, status, headers = response
                    if isinstance(headers, str):
                        headers = {"Content-Type": headers}

                    if isinstance(headers, dict):
                        # Merge the default headers with the custom headers
                        headers = default_headers | headers
                    if status not in [200, 304]:
                        print(f"Status: {status}, Body: {body}")
                    return body, status, headers
            else:
                raise ValueError(f"Invalid response type: {type(response)}")

        except Exception as e:
            msg = f"Error in {func.__name__}: {e}"
            print(msg)
            print(request)
            return msg, 500

        finally:
            gc_collect()

    return wrapped_route


def add_route(path, auth=False, cool_down_seconds=0, single_instance=False, finish_on_disconnect=False):
    """Decorator to add a route to the server with gc_collect() and error handling

    finish_on_disconnect: the route streams progress for a job that has to run to its end even if the client stops listening
    """
    # If auth is True only allow a single instance of the route to run at a time
    if auth:
        single_instance = True

    def decorator(func):
        if cool_down_seconds > 0 or single_instance:
            func = cool_down(cool_down_seconds, single_instance)(func)

        if auth:
            func = require_auth(func)

        wrapped = route_wrapper(func)

        from phew.server import add_route as phew_add_route

        phew_add_route(path, wrapped)

        if finish_on_disconnect:
            from phew.server import finish_on_disconnect as phew_finish_on_disconnect

            phew_finish_on_disconnect(path)

        # return route

    return decorator


def get_content_type(file_path):
    if file_path.endswith(".html"):
        return "text/html"
    if file_path.endswith(".json"):
        return "application/json"
    return "application/octet-stream"


def create_file_handler(file_path):
    import os

    is_gz = file_path.endswith(".gz")
    served_path = file_path[:-3] if is_gz else file_path

    # A gzip file ends with the CRC and length of what is inside it, which
    # changes whenever the content does. Reading those 8 bytes costs nothing
    # at boot, where hashing the whole page took time and memory.
    try:
        with open(file_path, "rb") as f:
            f.seek(-8, 2)
            etag = hexlify(f.read(8)).decode()
    except Exception as e:
        print(f"Failed to read ETag for {file_path}: {e}")
        etag = random_hex(8)

    def file_stream_generator():
        gc_collect()
        with open(file_path, "rb") as f:
            buff = bytearray(1024)
            while True:
                buff[0:] = f.read(1024)
                if not buff:
                    break
                yield buff
        gc_collect()

    def file_handler(request):
        if request.headers.get("if-none-match") == etag:
            return "", 304, {"ETag": etag}

        headers = {
            "Content-Type": get_content_type(served_path),
            "Connection": "close",
            # The browser keeps the page but asks each time whether it is
            # still current (a 304 with no body), so an updated board never
            # shows the page of the version before.
            "Cache-Control": "no-cache",
            "ETag": etag,
        }
        # Always advertise Content-Length so a truncated transfer is never
        # cached as complete. For gzipped files this is the compressed size
        # sent over the socket.
        try:
            headers["Content-Length"] = os.stat(file_path)[6]
        except Exception as e:
            print(f"Failed to stat {file_path}: {e}")

        if is_gz:
            headers["Content-Encoding"] = "gzip"
        return file_stream_generator(), 200, headers

    return route_wrapper(file_handler)


def cool_down(cool_down_seconds=0, single_instance=False):
    """Decorator to prevent a route from being called more than once within a given time period and optionally ensuring the previous call has completed before another can be made"""

    def decorator(func):
        last_call = 0
        running = False

        def wrapped_route(request):
            nonlocal last_call, running
            if running and single_instance:
                return "Already running", 409

            if (time() - last_call) < cool_down_seconds:
                return json_dumps({"msg": "cooling down"}), 429

            running = True
            last_call = time()
            try:
                return func(request)
            finally:
                running = False

        return wrapped_route

    return decorator


def four_oh_four(request):
    print("--- 404 ---")
    print(request)
    print()
    return "Not found", 404


def redirect(request):
    from phew.server import redirect

    return redirect("/index.html", status=303)


#
# Authentication
#
def random_hex(n):
    from urandom import getrandbits

    output = getrandbits(8).to_bytes(1, "big")
    for i in range(n - 1):
        output += getrandbits(8).to_bytes(1, "big")
    return hexlify(output).decode()


def hmac_sha256(key, message):
    """
    Compute HMAC-SHA256 using the given key and message.
    key and message should be bytes.
    """
    BLOCK_SIZE = 64  # block size for SHA-256

    # If key longer than block size, hash it
    if len(key) > BLOCK_SIZE:
        h = hashlib_sha256()
        h.update(key)
        key = h.digest()

    # Pad the key
    if len(key) < BLOCK_SIZE:
        key = key + b"\x00" * (BLOCK_SIZE - len(key))

    # Create inner and outer pads
    o_key_pad = bytes([b ^ 0x5C for b in key])
    i_key_pad = bytes([b ^ 0x36 for b in key])

    # Inner hash
    h_inner = hashlib_sha256()
    h_inner.update(i_key_pad + message)
    inner_hash = h_inner.digest()

    # Outer hash
    h_outer = hashlib_sha256()
    h_outer.update(o_key_pad + inner_hash)
    return h_outer.digest()


def require_auth(handler):
    """Decorator to require authentication using HMAC-SHA256"""

    def auth_wrapper(request, *args, **kwargs):
        global challenges

        # USB transport is explicitly tagged by the USB bridge. Only those
        # requests bypass authentication; HTTP callers cannot skip HMAC by
        # spoofing the protocol string.
        try:
            if request.is_usb_transport and request.method == "USB" and request.protocol.startswith("USB"):
                return handler(request, *args, **kwargs)
        except Exception:
            pass

        global _auth_failures, _auth_locked_until

        def deny_access(reason):
            global _auth_failures, _auth_locked_until
            _auth_failures += 1
            if _auth_failures >= _AUTH_MAX_FAILURES:
                _auth_failures = 0
                _auth_locked_until = time() + _AUTH_LOCKOUT_SECONDS
            msg = json_dumps({"error": reason}), 401, "application/json"
            print(msg)
            print(request.headers)
            return msg

        # Global throttle across all authenticated routes
        if time() < _auth_locked_until:
            return json_dumps({"error": "Too many failed attempts"}), 429, "application/json"

        # Get the HMAC from the request headers
        client_hmac = request.headers.get("x-auth-hmac")
        if not client_hmac:
            return deny_access("Missing authentication HMAC")

        # Get the challenge from the request headers
        client_challenge = request.headers.get("x-auth-challenge")
        if not client_challenge:
            return deny_access("Missing authentication challenge")

        # confirm that the challenge is valid
        if client_challenge not in challenges:
            return deny_access("Invalid challenge")

        # confirm that the challenge has not expired
        if (time() - challenges[client_challenge]) > _CHALLENGE_EXPIRATION_SECONDS:
            del challenges[client_challenge]
            return deny_access("Challenge expired")

        # Retrieve stored password
        credentials = ds_read_record("configuration", 0)
        stored_password = credentials["Gpassword"].encode("utf-8")

        # Construct the message string
        path = request.path
        body_str = request.raw_data or ""
        message_str = client_challenge + path + body_str
        message_bytes = message_str.encode("utf-8")

        # Compute expected HMAC
        expected_digest = hmac_sha256(stored_password, message_bytes)
        expected_hmac = hexlify(expected_digest).decode()

        # If authentication is successful
        if client_hmac == expected_hmac:
            # remove the challenge from the challenges dict
            del challenges[client_challenge]
            _auth_failures = 0
            return handler(request, *args, **kwargs)
        else:
            return deny_access("Bad Credentials")

    return auth_wrapper


@add_route("/api/auth/challenge")
def get_challenge(request):
    """
    @api
    summary: Request a new authentication challenge
    request:
    response:
      status_codes:
        - code: 200
          description: Challenge issued
        - code: 429
          description: Too many active challenges
      body:
        description: JSON containing a single challenge token.
        example:
            {
                "challenge": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
            }
    @end
    """
    global challenges

    # remove expired challenges
    for challenge, timestamp in list(challenges.items()):
        if (time() - timestamp) > _CHALLENGE_EXPIRATION_SECONDS:
            del challenges[challenge]

    # make sure there are no more than 10 challenges
    if len(challenges) > 10:
        return json_dumps({"error": "Too many challenges"}), 429

    # Generate a random nonce (challenge)
    new_challenge = random_hex(64)
    challenge_timestamp = time()

    # add the challenge to the challenges dict
    challenges[new_challenge] = challenge_timestamp

    # Return the nonce to the client
    return json_dumps({"challenge": new_challenge}), 200


@add_route("/api/auth/password_check", auth=True)
def check_password(request):
    """
    @api
    summary: Convenience method to verify credentials without side effects
    auth: true
    response:
      status_codes:
        - code: 200
          description: Credentials accepted
        - code: 401
          description: Credentials rejected
      body:
        description: Acknowledgement string
        example: "ok"
    @end
    """
    return "ok", 200


#
# Static File Server
#
for file_path in ls("web"):
    route = file_path[3:]
    if file_path.endswith(".gz"):
        route = route[:-3]
    handler = create_file_handler(file_path)
    phew_add_route(route, handler)
    if route == "/index.html":
        phew_add_route("/", handler)


#
# Game
#
@add_route("/api/game/reboot", auth=True)
def app_reboot_game(request):
    """
    @api
    summary: Power-cycle the pinball machine and restart the scheduled tasks
    auth: true
    response:
      status_codes:
        - code: 200
          description: Reboot triggered
      body:
        description: Empty body; returns OK on success
        example: "ok"
    @end
    """
    import reset_control
    from phew.server import restart_schedule as phew_restart_schedule

    reset_control.reset()

    # Optional per-platform hook: runs while the machine is held in reset.
    # Only defined on builds that need it (e.g. classic wipes shadow RAM here);
    # a no-op everywhere else.
    import DataMapper

    if hasattr(DataMapper, "on_game_reboot"):
        DataMapper.on_game_reboot()

    sleep(2)
    reset_control.release(True)
    phew_restart_schedule()


@add_route("/api/game/name")
def app_game_name(request):
    """
    @api
    summary: Get the human-friendly title of the active game configuration
    response:
      status_codes:
        - code: 200
          description: Active game returned
      body:
        description: Plain-text game name
        example: "Attack from Mars"
    @end
    """
    import SharedState

    return SharedState.gdata["GameInfo"]["GameName"], 200


@add_route("/api/game/active_config")
def app_game_config_filename(request):
    """
    @api
    summary: Get the filename of the active game configuration. Note that on EM systems this is the same as the game name.
    response:
      status_codes:
        - code: 200
          description: Active configuration returned
      body:
        description: JSON object identifying the configuration file in use
        example:
            {
                "active_config": "AttackMars_11"
            }
    @end
    """
    import SharedState

    if SharedState.gdata["GameInfo"]["System"] == "EM":
        return {"active_config": SharedState.gdata["GameInfo"]["GameName"]}

    return {"active_config": ds_read_record("configuration", 0)["gamename"]}
    # TODO make this use configured game name on EM


@add_route("/api/game/configs_list")
def app_game_configs_list(request):
    """
    @api
    summary: List all available game configuration files
    response:
      status_codes:
        - code: 200
          description: Configurations listed
      body:
        description: Mapping of configuration filenames to human-readable titles
        example: {"F14_L1": {"name": "F14 Tomcat", "rom": "L1"}, "Taxi_L4": {"name": "Taxi", "rom": "L4"}}
            {
                "F14_L1": {
                    "name": "F14 Tomcat",
                    "rom": "L1"
                },
                "Taxi_L4": {
                    "name": "Taxi",
                    "rom": "L4"
                }
            }
    @end
    """
    from GameDefsLoad import list_game_configs

    return list_game_configs()


@add_route("/api/game/status")
def app_game_status(request):
    """
    @api
    summary: Retrieve the current game status such as ball in play, scores, and anything else the configured game supports
    response:
      status_codes:
        - code: 200
          description: Status returned
      body:
        description: JSON object describing current play state, score, and timers
        example:
            {
                "GameActive": true,
                "BallInPlay": 2,
                "Scores": [1000, 0, 0, 0]
            }
    @end
    """
    from GameStatus import cached_report

    return cached_report()


#
# Leaderboard
#
def get_scoreboard(key, sort_by="score", reverse=False):
    rows = []
    for i in range(ds_memory_map[key]["count"]):
        row = ds_read_record(key, i)
        if row.get("score", 0) > 0:
            rows.append(row)

    # sort the rows by score
    rows.sort(key=lambda x: x[sort_by], reverse=reverse)

    from time import time

    from phew.ntp import time_ago

    now_seconds = time()

    # add the rank to each row
    for i, row in enumerate(rows):
        row["rank"] = i + 1
        if "date" in row:
            row["ago"] = time_ago(row["date"], now_seconds)

    return rows


@add_route("/api/leaders")
def app_leaderBoardRead(request):
    """
    @api
    summary: Fetch the main leaderboard
    response:
      status_codes:
        - code: 200
          description: Leaderboard returned
      body:
        description: Sorted list of leaderboard entries with rank and relative times
        example:
            [
                {
                    "initials": "ABC",
                    "score": 123456,
                    "rank": 1,
                    "ago": "2h"
                }
            ]
    @end
    """
    return get_scoreboard("leaders", reverse=True)


@add_route("/api/score/delete", auth=True)
def app_scoreDelete(request):
    """
    @api
    summary: Delete one or more score entries from a leaderboard
    auth: true
    request:
      body:
        - name: delete
          type: list
          required: true
          description: Collection of score objects containing ``score`` and ``initials``.
        - name: list
          type: string
          required: true
          description: Target list name (e.g. leaders or tournament)
    response:
      status_codes:
        - code: 200
          description: Scores removed
      body:
        description: Confirmation indicator
        example: {"success": true}
    @end
    """
    from ScoreTrackCommon import remove_score_entry

    body = request.data
    requested_to_delete = body["delete"]
    delete_from = body["list"]
    scores_to_delete = dict()
    for requested in requested_to_delete:
        scores_to_delete[requested["score"]] = requested["initials"]

    for score in scores_to_delete:
        remove_score_entry(initials=scores_to_delete[score], score=score, list=delete_from)

    # If this was the leaders list, set top_scores global var and update machine scores.
    if delete_from == "leaders":
        from ScoreTrack import initialize_leaderboard, place_machine_scores

        initialize_leaderboard()
        # Write the top 4 scores to machine memory again, so they don't re-sync to vector.
        place_machine_scores()

    return {"success": True}


@add_route("/api/tournament")
def app_tournamentRead(request):
    """
    @api
    summary: Read the tournament leaderboard
    response:
      status_codes:
        - code: 200
          description: Tournament leaderboard returned
      body:
        description: List of tournament scores sorted by game order
        example:
            [
                {
                    "initials": "ABC",
                    "score": 123456,
                    "game": 1
                }
            ]
    @end
    """
    return get_scoreboard("tournament", sort_by="game")


@add_route("/api/leaders/reset", auth=True)
def app_resetScores(request):
    """
    @api
    summary: Clear the main leaderboard
    auth: true
    response:
      status_codes:
        - code: 200
          description: Scores cleared
      body:
        example: "ok"
    @end
    """
    from ScoreTrack import reset_scores

    reset_scores()


@add_route("/api/tournament/reset", auth=True)
def app_tournamentClear(request):
    """
    @api
    summary: Clear tournament standings and resets the game counter
    auth: true
    response:
      status_codes:
        - code: 200
          description: Tournament data cleared
      body:
        example: "ok"
    @end
    """
    import SharedState
    from SPI_DataStore import blankStruct

    blankStruct("tournament")
    SharedState.gameCounter = 0


@add_route("/api/scores/claimable")
def app_getClaimableScores(request):
    """
    @api
    summary: List recent claimable plays
    response:
      status_codes:
        - code: 200
          description: Claimable scores returned
      body:
        description: Collection of unclaimed score records
        example:
            [
                {
                    "score": 12345,
                    "player_index": 0,
                    "game": 1
                }
            ]
    @end
    """
    from ScoreTrack import get_claim_score_list

    return get_claim_score_list()


@add_route("/api/scores/claim")
def app_claimScore(request):
    """
    @api
    summary: Apply initials to an unclaimed score
    request:
      body:
        - name: initials
          type: string
          required: true
          description: Player initials to record
        - name: player_index
          type: int
          required: true
          description: Player slot or position associated with the score
        - name: score
          type: int
          required: true
          description: Score value to claim
    response:
      status_codes:
        - code: 200
          description: Score claimed
      body:
        example: "ok"
    @end
    """
    from ScoreTrack import claim_score

    data = request.data
    if ds_read_record("extras", 0)["claim_scores"] is not True:
        return json_dumps({"error": "Score claiming is disabled"}), 403
    try:
        claim_score(initials=data["initials"], player_index=data["player_index"], score=data["score"])
    except (ValueError, TypeError, KeyError) as e:
        return json_dumps({"error": str(e)}), 400


#
# Players
#
@add_route("/api/players")
def app_getPlayers(request):
    """
    @api
    summary: List registered players
    response:
      status_codes:
        - code: 200
          description: Player list returned
      body:
        description: Mapping of player IDs to initials and names
        example:
            {
                "0": {
                    "initials": "ABC",
                    "name": "Alice"
                }
            }
    @end
    """
    players = {}
    count = ds_memory_map["names"]["count"]
    # Iterate through the player records
    for i in range(count):
        record = ds_read_record("names", i)
        initials = record["initials"].replace("\x00", " ").strip("\0")
        full_name = record["full_name"].replace("\x00", " ").strip("\0")
        if initials or full_name:  # ensure that at least one field is not empty
            players[str(i)] = {"initials": initials, "name": full_name}
    return players


@add_route("/api/player/update", auth=True)
def app_updatePlayer(request):
    """
    @api
    summary: Update a stored player record
    auth: true
    request:
      body:
        - name: id
          type: int
          required: true
          description: Player ID to update
        - name: initials
          type: string
          required: true
          description: Up to three alphabetic characters
        - name: full_name
          type: string
          required: false
          description: Player display name (truncated to 16 characters)
    response:
      status_codes:
        - code: 200
          description: Record updated
      body:
        example: "ok"
    @end
    """
    body = request.data

    index = int(body["id"])
    if index < 0 or index >= ds_memory_map["names"]["count"]:
        raise ValueError(f"Invalid index: {index}")

    initials = body["initials"].upper()  # very particular intials conditioning
    i_intials = ""
    for c in initials:
        if "A" <= c <= "Z":
            i_intials += c
    initials = (i_intials + "   ")[:3]

    name = body["full_name"][:16]

    # if name and initials are empty, delete the record
    if len(initials) == 0 and len(name) == 0:
        print("Deleting record")
        from SPI_DataStore import blankIndPlayerScores

        blankIndPlayerScores(int(body["id"]))

    print(f"Updating record {index} with {initials} and {name}")

    ds_write_record("names", {"initials": initials, "full_name": name}, index)


@add_route("/api/player/scores")
def app_getScores(request):
    """
    @api
    summary: Fetch all scores for a specific player
    request:
      body:
        - name: id
          type: int
          required: true
          description: Player index to inspect
    response:
      status_codes:
        - code: 200
          description: Player scores returned
      body:
        description: Sorted list of score entries with rank, initials, and timestamps
        example:
            [
                {
                    "score": 10000,
                    "rank": 1,
                    "initials": "ABC",
                    "date": "2024-01-01",
                    "ago": "1d"
                }
            ]
    @end
    """
    from time import time

    from phew.ntp import time_ago

    now_seconds = time()
    data = request.data
    player_id = int(data["id"])
    if player_id < 0 or player_id >= ds_memory_map["names"]["count"]:
        return json_dumps({"error": "Invalid player id"}), 400
    player_record = ds_read_record("names", player_id)

    scores = []
    numberOfScores = ds_memory_map["individual"]["count"]
    for i in range(numberOfScores):
        record = ds_read_record("individual", i, player_id)
        score = record["score"]
        date = record["date"].strip().replace("\x00", " ")
        if score > 0:
            scores.append({"score": score, "date": date})

    # sort the scores by score and add the rank, initials, and name
    scores.sort(key=lambda x: x["score"], reverse=True)
    for i, score in enumerate(scores):
        score["rank"] = i + 1
        score["initials"] = player_record["initials"]
        score["full_name"] = player_record["full_name"]
        score["ago"] = time_ago(score["date"], now_seconds)

    return json_dumps(scores), 200


@add_route("/api/mode/champs")
def app_getModeChamps(request):
    """
    @api
    summary: Fetch mode champions data from the game
    response:
      status_codes:
        - code: 200
          description: Mode champions data returned
      body:
        description: Dictionary of mode champions with initials and scores
        example:
            {
                "Biggest Liar": {
                    "initials": "ABC",
                    "scores": [25, 8]
                },
                "Top Boat Rocker": {
                    "initials": "XYZ",
                    "scores": [42]
                }
            }
    @end
    """
    import DataMapper

    mode_champs = DataMapper.get_mode_champs()
    return json_dumps(mode_champs), 200


@add_route("/api/personal/bests")
def app_personal_bests(request):
    """
    @api
    summary: Return the best score for each registered player
    response:
      status_codes:
        - code: 200
          description: Personal bests returned
      body:
        description: Leaderboard of each player's highest score
        example:
            [
                {
                    "player_id": 0,
                    "initials": "ABC",
                    "score": 12345,
                    "rank": 1
                }
            ]
    @end
    """
    from time import time

    from phew.ntp import time_ago

    now_seconds = time()

    bests = {}
    # total players and individual scores
    total_players = ds_memory_map["names"]["count"]
    total_scores = ds_memory_map["individual"]["count"]

    for player_id in range(total_players):
        player = ds_read_record("names", player_id)
        if not player["initials"].strip():
            continue

        for score_idx in range(total_scores):
            record = ds_read_record("individual", score_idx, player_id)
            if record["score"] > 0:
                if player_id not in bests or record["score"] > bests[player_id]["score"]:
                    bests[player_id] = {
                        "initials": player["initials"],
                        "full_name": player["full_name"],
                        "score": record["score"],
                        "date": record["date"].strip().replace("\x00", " "),
                        "ago": time_ago(record["date"].strip().replace("\x00", " "), now_seconds),
                    }

    records = sorted(
        ({"player_id": pid, "initials": d["initials"], "full_name": d["full_name"], "score": d["score"], "date": d["date"], "ago": d["ago"]} for pid, d in bests.items()),
        key=lambda x: x["score"],
        reverse=True,
    )
    for idx, rec in enumerate(records, start=1):
        rec["rank"] = idx
    return records


@add_route("/api/player/scores/reset", auth=True)
def app_resetIndScores(request):
    """
    @api
    summary: Clear all scores for a single player
    auth: true
    request:
      body:
        - name: id
          type: int
          required: true
          description: Player index whose scores should be erased
    response:
      status_codes:
        - code: 200
          description: Scores cleared
        - code: 400
          description: Invalid player id
      body:
        example: "ok"
    @end
    """
    from SPI_DataStore import blankIndPlayerScores

    # In the body, not the query string: the request signature covers the path and body only
    try:
        index = int(request.data["id"])
    except (KeyError, TypeError, ValueError):
        return json_dumps({"error": "Invalid player id"}), 400
    if index < 0 or index >= ds_memory_map["names"]["count"]:
        return json_dumps({"error": "Invalid player id"}), 400
    blankIndPlayerScores(index)


#
# Adjustments
#
@add_route("/api/adjustments/status")
def app_getAdjustmentStatus(request):
    """
    @api
    summary: Get the status of each adjustment bank
    response:
      status_codes:
        - code: 200
          description: Adjustment metadata returned
      body:
        description: List of adjustment profiles with [Name, Active, Exists], along with a flag indicating overall support
        example:
            {
                "profiles": [
                    ["Free Play", false, true],
                    ["Arcade", true, true],
                    ["", false, false],
                    ["", false, false]
                ],
                "adjustments_support": true
            }
    @end
    """
    from Adjustments import get_adjustments_status

    return get_adjustments_status()


@add_route("/api/adjustments/name", auth=True)
def app_setAdjustmentName(request):
    """
    @api
    summary: Set the name of an adjustment profile
    auth: true
    request:
      body:
        - name: index
          type: int
          required: true
          description: Adjustment slot to rename
        - name: name
          type: string
          required: true
          description: New name for the slot
    response:
      status_codes:
        - code: 200
          description: Name updated
      body:
        example: "ok"
    @end
    """
    from Adjustments import set_name

    data = request.data
    index = int(data["index"])
    name = data["name"]
    set_name(index, name)


@add_route("/api/adjustments/capture", auth=True)
def app_captureAdjustments(request):
    """
    @api
    summary: Capture current adjustments into a profile
    auth: true
    request:
      body:
        - name: index
          type: int
          required: true
          description: Destination profile for captured adjustments
    response:
      status_codes:
        - code: 200
          description: Adjustments stored
      body:
        example: "ok"
    @end
    """
    from Adjustments import store_adjustments

    store_adjustments(int(request.data["index"]))


@add_route("/api/adjustments/restore", auth=True, cool_down_seconds=5)
def app_restoreAdjustments(request):
    """
    @api
    summary: Restore adjustments from a saved profile
    auth: true
    request:
      body:
        - name: index
          type: int
          required: true
          description: Adjustment profile to restore
    response:
      status_codes:
        - code: 200
          description: Adjustments restored
      body:
        example: "ok"
    @end
    """
    from Adjustments import restore_adjustments

    restore_adjustments(int(request.data["index"]))


#
# Settings
#
@add_route("/api/settings/get_claim_methods")
def app_getScoreCap(request):
    """
    @api
    summary: Read score entry methods
    response:
      status_codes:
        - code: 200
          description: Claim methods returned
      body:
        description: All keys are available methods for entering initials, only enabled methods are true
        example:
            {
                "on-machine": true,
                "web-ui": false
            }
    @end
    """
    record = ds_read_record("extras", 0)
    return {
        "on-machine": record["enter_initials_on_game"],
        "web-ui": record["claim_scores"],
    }


@add_route("/api/settings/set_claim_methods", auth=True)
def app_setScoreCap(request):
    """
    @api
    summary: Configure which score claim methods are enabled
    auth: true
    request:
      body:
        - name: on-machine
          type: bool
          required: false
          description: Allow initials entry on the physical game
        - name: web-ui
          type: bool
          required: false
          description: Allow initials entry via the web interface
    response:
      status_codes:
        - code: 200
          description: Preferences updated
      body:
        example: "ok"
    @end
    """
    from webhook_gate import call_webhook

    json_data = request.data
    record = ds_read_record("extras", 0)
    if "on-machine" in json_data:
        call_webhook("setting_changed", "enter_initials_on_game", record.get("enter_initials_on_game"), bool(json_data["on-machine"]))
        record["enter_initials_on_game"] = bool(json_data["on-machine"])
    if "web-ui" in json_data:
        call_webhook("setting_changed", "claim_scores", record.get("claim_scores"), bool(json_data["web-ui"]))
        record["claim_scores"] = bool(json_data["web-ui"])
    ds_write_record("extras", record, 0)


@add_route("/api/settings/get_tournament_mode")
def app_getTournamentMode(request):
    """
    @api
    summary: Get whether tournament mode is enabled
    response:
      status_codes:
        - code: 200
          description: Tournament mode returned
      body:
        description: Flag indicating tournament mode state
        example: {"tournament_mode": true}
    @end
    """
    tournament_mode = ds_read_record("extras", 0)["tournament_mode"]
    return {"tournament_mode": tournament_mode}


@add_route("/api/settings/set_tournament_mode", auth=True)
def app_setTournamentMode(request):
    """
    @api
    summary: Enable or disable tournament mode
    auth: true
    request:
      body:
        - name: tournament_mode
          type: bool
          required: true
          description: New tournament mode setting
    response:
      status_codes:
        - code: 200
          description: Setting saved
      body:
        example: "ok"
    @end
    """
    from webhook_gate import call_webhook

    json_data = request.data
    if "tournament_mode" in json_data:
        info = ds_read_record("extras", 0)
        call_webhook("setting_changed", "tournament_mode", info.get("tournament_mode"), bool(json_data["tournament_mode"]))
        info["tournament_mode"] = bool(json_data["tournament_mode"])
        ds_write_record("extras", info, 0)


@add_route("/api/settings/get_show_ip")
def app_getShowIP(request):
    """
    @api
    summary: Check whether the IP address is shown on the display
    response:
      status_codes:
        - code: 200
          description: Preference returned
      body:
        description: Flag indicating whether the IP is displayed
        example: {"show_ip": true}
    @end
    """
    return {"show_ip": ds_read_record("extras", 0)["show_ip_address"]}


@add_route("/api/settings/set_show_ip", auth=True)
def app_setShowIP(request):
    """
    @api
    summary: Set whether the IP address should be shown on the display
    auth: true
    request:
      body:
        - name: show_ip
          type: bool
          required: true
          description: Whether to show the IP address on screen
    response:
      status_codes:
        - code: 200
          description: Preference updated
      body:
        example: "ok"
    @end
    """
    from webhook_gate import call_webhook

    data = request.data
    info = ds_read_record("extras", 0)
    call_webhook("setting_changed", "show_ip_address", info.get("show_ip_address"), bool(data["show_ip"]))
    info["show_ip_address"] = bool(data["show_ip"])
    ds_write_record("extras", info, 0)
    import displayMessage

    displayMessage.refresh()


@add_route("/api/settings/get_network_name")
def app_getNetworkName(request):
    """
    @api
    summary: Get the name this board gives the router
    response:
      status_codes:
        - code: 200
          description: Names returned
      body:
        description: The name set by hand (blank when automatic), the automatic name, and the name in use since boot
        example:
            {
                "name": "",
                "default": "WP-TNG",
                "current": "WP-TNG"
            }
    @end
    """
    import network
    from phew import default_hostname, hostname_override

    return {"name": hostname_override(), "default": default_hostname(), "current": network.hostname()}


@add_route("/api/settings/set_network_name", auth=True)
def app_setNetworkName(request):
    """
    @api
    summary: Set the name this board gives the router, used from the next boot
    auth: true
    request:
      body:
        - name: name
          type: str
          required: true
          description: Letters, digits and hyphens, up to 18. Blank goes back to the automatic name.
    response:
      status_codes:
        - code: 200
          description: Name saved
        - code: 400
          description: Name has nothing usable in it
      body:
        example: {"name": "BACKROOM-TNG"}
    @end
    """
    from phew import set_hostname_override

    raw = str(request.data.get("name", "")).strip()
    name = set_hostname_override(raw)
    if raw and not name:
        return {"error": "Use letters, digits and hyphens"}, 400
    return {"name": name}


@add_route("/api/time/midnight_madness_available")
def app_midnightMadnessAvailable(request):
    """
    @api
    summary: Report if Midnight Madness mode is supported
    response:
      status_codes:
        - code: 200
          description: Availability returned
      body:
        description: Flag indicating if the game supports Midnight Madness
        example: {"available": true}
    @end
    """
    if S.gdata["GameInfo"].get("Clock") == "MM":
        return {"available": True}
    else:
        return {"available": False}


@add_route("/api/time/get_midnight_madness")
def app_getMidnightMadness(request):
    """
    @api
    summary: Read Midnight Madness configuration
    response:
      status_codes:
        - code: 200
          description: Configuration returned
      body:
        description: Flags describing whether Midnight Madness is enabled and always on
        example:
            {
                "enabled": true,
                "always": false
            }
    @end
    """
    record = ds_read_record("extras", 0)
    return {
        "enabled": record.get("WPCTimeOn", False),
        "always": record.get("MM_Always", False),
    }


@add_route("/api/time/set_midnight_madness", auth=True)
def app_setMidnightMadness(request):
    """
    @api
    summary: Set Midnight Madness configuration
    auth: true
    request:
      body:
        - name: always
          type: bool
          required: true
          description: Keep Midnight Madness enabled for all games
        - name: enabled
          type: bool
          required: true
          description: Enable timed Midnight Madness events
    response:
      status_codes:
        - code: 200
          description: Configuration saved
      body:
        example: "ok"
    @end
    """
    from webhook_gate import call_webhook

    data = request.data
    info = ds_read_record("extras", 0)
    call_webhook("setting_changed", "midnight_madness_always", info.get("MM_Always"), bool(data["always"]))
    call_webhook("setting_changed", "midnight_madness_enabled", info.get("WPCTimeOn"), bool(data["enabled"]))
    info["MM_Always"] = bool(data["always"])
    info["WPCTimeOn"] = bool(data["enabled"])
    ds_write_record("extras", info, 0)


@add_route("/api/settings/factory_reset", auth=True)
def app_factoryReset(request):
    """
    @api
    summary: Perform a full factory reset of Vector and the pinball machine
    auth: true
    response:
      status_codes:
        - code: 200
          description: Reset initiated
      body:
        example: "ok"
    @end
    """
    import reset_control
    from Adjustments import blank_all as A_blank
    from logger import logger_instance
    from machine import reset
    from SPI_DataStore import blankAll as D_blank
    from SPI_Store import write_16_fram
    from webhook_gate import webhook_registered

    Log = logger_instance

    reset_control.reset()  # turn off pinbal machine
    ram_access = uctypes.bytearray_at(SRAM_DATA_BASE, SRAM_DATA_LENGTH)
    Log.delete_log()
    D_blank()
    A_blank()
    if webhook_registered():
        from webhook import clear_target as webhook_clear

        webhook_clear()
    Log.log("BKD: Factory Reset")

    # corrupt adjustments to force game factory reset on next boot
    for i in range(1930, 1970):
        ram_access[i] = 0
    write_16_fram(SRAM_DATA_BASE + 1930, 1930)
    write_16_fram(SRAM_DATA_BASE + 1950, 1950)

    reset()  # reset PICO


@add_route("/api/settings/reboot", auth=True)
def app_reboot(request):
    """
    @api
    summary: Reboot the Pinball machine
    auth: true
    response:
      status_codes:
        - code: 200
          description: Reboot initiated
      body:
        example: "ok"
    @end
    """
    import reset_control
    from machine import reset

    reset_control.reset()
    sleep(2)
    reset()


#
# Networking
#
@add_route("/api/last_ip")
def app_getLastIP(request):
    """
    @api
    summary: Get the last known IP address
    response:
      status_codes:
        - code: 200
          description: IP returned
      body:
        description: Last recorded IP address, and why the board last failed to join WiFi (null after a successful join; 1 network found but join refused, usually the password; 2 network not found; 3 joined but no IP address; 4 other)
        example: {"ip": "192.168.0.10", "wifi_error": null}
    @end
    """
    import wifi_health

    ip_address, wifi_error = wifi_health.last_ip()
    return {"ip": ip_address, "wifi_error": wifi_error}


@add_route("/api/wifi/status")
def app_getWifiStatus(request):
    """
    @api
    summary: Get the configured Wi-Fi SSID and signal strength
    response:
      status_codes:
        - code: 200
          description: Status returned
      body:
        description: Current Wi-Fi connection status
        example:
            {
                "ssid": "MyNetwork",
                "rssi": -40,
                "connected": true,
                "hostname": "WP-TNG",
                "failed_sends": 0,
                "radio_restarts": 0,
                "radio_restart_count": 0,
                "radio_restart_error": null
            }
    @end
    """
    import network
    from phew import is_connected_to_wifi

    ssid = ds_read_record("configuration", 0)["ssid"]
    connected = is_connected_to_wifi()
    rssi = None

    if connected:
        try:
            wlan = network.WLAN(network.STA_IF)
            rssi = wlan.status("rssi")
        except Exception:
            rssi = None

    import wifi_health

    result = {"ssid": ssid, "rssi": rssi, "connected": connected, "hostname": network.hostname()}
    result.update(wifi_health.status())
    return result


@add_route("/api/wifi/restart_radio", auth=True)
def app_restartWifiRadio(request):
    """
    @api
    summary: Power the Wi-Fi radio off and on and rejoin the network, without restarting the board (mostly for testing)
    auth: true
    response:
      status_codes:
        - code: 200
          description: Restart scheduled; the board is unreachable over Wi-Fi for a few seconds
      body:
        example: "ok"
    @end
    """
    # Mostly for the bench test, which calls this over USB to prove the radio
    # restarts without the board restarting. It has little practical use in the
    # field: when the radio is stuck, a request over Wi-Fi cannot reach this
    # route, and the firmware restarts the radio by itself (wifi_health.check).
    import wifi_health

    # a moment later, so this response gets out first
    schedule(wifi_health.restart_radio, 1500)
    return "ok"


@add_route("/api/network/peers")
def app_getPeers(request):
    """
    @api
    summary: List other vector devices discovered on the local network
    response:
      status_codes:
        - code: 200
          description: Peer map returned
      body:
        description: Mapping of peer identifiers to network information
        example:
            {
                "192.168.4.243": {
                    "name": "Pinbot",
                    "self": true
                }
            }
    @end
    """
    from discovery import get_peer_map

    return get_peer_map()


#
# Time
#
@add_route("/api/set_date", auth=True)
def app_setDateTime(request):
    """
    @api
    summary: Set Vector's date and time
    auth: true
    request:
      body:
        - name: date
          type: list
          required: true
          description: RTC tuple [year, month, day, hour, minute, second]
    response:
      status_codes:
        - code: 200
          description: Clock updated
      body:
        example: "ok"
    @end
    """
    date = [int(e) for e in request.json["date"]]
    from machine import RTC

    rtc = RTC()
    # rtc will calculate the day of the week for us
    rtc.datetime((date[0], date[1], date[2], 0, date[3], date[4], date[5], 0))


@add_route("/api/get_date")
def app_getDateTime(request):
    """
    @api
    summary: Read the current time according to Vector
    response:
      status_codes:
        - code: 200
          description: RTC timestamp returned
      body:
        description: Tuple containing RTC date/time fields
        example: {"date": [2024, 1, 1, 0, 12, 0, 0]}
    @end
    """
    from machine import RTC

    rtc = RTC()
    return {"date": list(rtc.datetime())}


#
# Miscellaneous
#
@add_route("/api/version")
def app_version(request):
    """
    @api
    summary: Get the software version. Note: this is the version for the target hardware (what the user sees) and not the release version.
    response:
      status_codes:
        - code: 200
          description: Version returned
      body:
        description: Current firmware version string
        example: {"version": "1.0.0", "boot_id": 123456789}
    @end
    """
    from systemConfig import SystemVersion

    # boot_id changes on every restart, so a page can tell the board rebooted even when the version did not change
    global _boot_id
    if not _boot_id:
        from urandom import getrandbits

        _boot_id = getrandbits(30) + 1

    return {"version": SystemVersion, "boot_id": _boot_id}


@add_route("/api/machine_id")
def app_machine_id(request):
    """
    @api
    summary: Get the unique identifier for this Vector installation (hardware + configuration)
    response:
      status_codes:
        - code: 200
          description: Machine ID returned
      body:
        description: Unique identifier derived from hardware serial and active game configuration as a hex string
        example: {"machine_id": "1a2b3c4d5e6f"}
    @end
    """
    from origin import get_machine_id

    return {"machine_id": get_machine_id()}


@add_route("/api/fault")
def app_install_fault(request):
    """
    @api
    summary: Get the list of currently active faults
    response:
      status_codes:
        - code: 200
          description: Faults returned
      body:
        description: Collection of fault flags and details
        example: {"faults": []}
    @end
    """
    import SharedState

    return SharedState.faults


#
# File IO
#
@add_route("/api/export/scores")
def app_export_leaderboard(request):
    """
    @api
    summary: Export all leaderboard data
    response:
      status_codes:
        - code: 200
        description: Leaderboard export file returned
      body:
        example: {
            "scores": {"tournament": [{"initials": "AAA", "score": 938479, "index": 2, "game": 0}],
            "leaders": [{"initials": "MSM", "date": "02/04/2025", "full_name": "Maxwell Mullin", "score": 2817420816}]},
            "version": 1
        }
    @end
    """
    from FileIO import download_scores

    return download_scores()


@add_route("/api/import/scores", auth=True)
def app_import_leaderboard(request):
    """
    @api
    summary: Import leaderboard data from an uploaded file
    auth: true
    request:
      body:
        - name: file
          type: bytes
          required: true
          description: Score export file content
    response:
      status_codes:
        - code: 200
          description: Import completed
      body:
        description: Success indicator
        example: {"success": true}
    @end
    """
    from FileIO import import_scores

    data = request.data
    return {"success": import_scores(data)}


@add_route("/api/memory-snapshot")
def app_memory_snapshot(request):
    """
    @api
    summary: Stream a snapshot of memory contents
    response:
      status_codes:
        - code: 200
          description: Snapshot streaming
      body:
        description: Text stream of byte values
    @end
    """
    # One packet per byte value floods the network stack with thousands of tiny
    # sends; group them so the whole snapshot goes out in a few dozen.
    ram_access = bytes(uctypes.bytearray_at(SRAM_DATA_BASE, SRAM_DATA_LENGTH))
    for start in range(0, len(ram_access), 128):
        yield "".join(f"{value}\n" for value in ram_access[start : start + 128]).encode("utf-8")


def _valid_ipv4(ip):
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    for part in parts:
        if not part.isdigit() or not (0 <= int(part) <= 255):
            return False
    return True


def _make_memory_snapshot_sender(ip):
    """Build the scheduled task that streams memory to one client.

    The target IP is captured only by this closure, whose sole reference
    lives in the scheduler's task list — no module-level state remembers
    the target, so unscheduling the task releases the IP and the closure
    entirely.
    """
    import discovery

    def send_memory_snapshot():
        ram_access = bytes(uctypes.bytearray_at(SRAM_DATA_BASE, SRAM_DATA_LENGTH))
        chunk_size = 256
        offset = 0

        while offset < len(ram_access):
            chunk = ram_access[offset : offset + chunk_size]
            # Prepend 4-byte offset header to each chunk
            message = offset.to_bytes(4, "big") + chunk
            if not discovery.send_bytes(message, (ip, 2040)):
                return
            offset += chunk_size

    return send_memory_snapshot


@add_route("/api/memory/toggle-broadcast", auth=True)
def app_memory_broadcast(request):
    """
    @api
    summary: Start or stop streaming memory snapshots to one client
    auth: true
    request:
      body:
        - name: enable
          type: boolean
          required: true
          description: True to start streaming, false to stop
        - name: frequency_ms
          type: integer
          required: false
          description: Milliseconds between snapshots (default 100, clamped 10-60000)
        - name: ip
          type: string
          required: false
          description: IPv4 address to stream to; defaults to the requesting client's IP
    response:
      status_codes:
        - code: 200
          description: Streaming state updated
        - code: 400
          description: No valid target IP available
    @end

    Snapshots are sent as UDP packets to port 2040 on the target IP only
    (a 4-byte big-endian offset header followed by up to 256 data bytes per
    packet) -- never broadcast to the whole network.
    """
    data = request.data
    if data.get("enable", False):
        raw_freq = data.get("frequency_ms", 100)
        try:
            freq = int(raw_freq)
        except (TypeError, ValueError):
            freq = 100

        # Clamp frequency to sane bounds to avoid overload or absurd delays
        if freq < 10:
            freq = 10
        elif freq > 60000:
            freq = 60000

        # Stream to the explicitly requested IP, or back to whoever asked.
        # (Over USB there is no client IP, so "ip" must be supplied.)
        ip = data.get("ip") or request.client_ip
        if not ip or not _valid_ipv4(str(ip)):
            return '{"error":"a valid IPv4 target ip is required"}', 400

        # Never accumulate senders: one stream target at a time.
        unschedule_by_name("send_memory_snapshot")
        schedule(_make_memory_snapshot_sender(str(ip)), phase_ms=0, frequency_ms=freq)
    else:
        # Remove the sender from the scheduler (drops its baked-in IP too)
        unschedule_by_name("send_memory_snapshot")
    return


@add_route("/api/origin/target", auth=True)
def app_origin_target(request):
    """
    @api
    summary: Register where this board sends its Origin game events
    auth: true
    request:
      body:
        - name: enable
          type: boolean
          required: false
          description: True to register a listener (default), false to stop sending
        - name: secret
          type: string
          required: false
          description: Shared secret every datagram is signed with; required when enabling
        - name: ip
          type: string
          required: false
          description: IPv4 address to send to; defaults to the requesting client's IP
    response:
      status_codes:
        - code: 200
          description: Target updated
        - code: 400
          description: No valid target IP, or a missing/oversized secret
    @end

    Game events (game state, end of game, reset) are sent as UDP datagrams to
    port 6809 on the registered IP only -- never broadcast to the whole
    network -- and each one is prefixed with 16 hex characters of
    HMAC-SHA256(secret, body). With nobody registered the board sends nothing.
    """
    import origin

    data = request.data
    if not data.get("enable", True):
        origin.clear_target()
        return

    # Send to the explicitly requested IP, or back to whoever asked.  A
    # listener behind NAT cannot name its own translated address, so letting
    # the board fill it in is the case that matters.
    # (Over USB there is no client IP, so "ip" must be supplied.)
    ip = data.get("ip") or request.client_ip
    if not ip or not _valid_ipv4(str(ip)):
        return '{"error":"a valid IPv4 target ip is required"}', 400

    secret = data.get("secret")
    if not secret or not isinstance(secret, str):
        return '{"error":"a secret of 1-%d characters is required"}' % origin.MAX_SECRET_LENGTH, 400
    try:
        secret.encode("ascii")
    except Exception:
        return '{"error":"secret must be ASCII"}', 400
    if len(secret) > origin.MAX_SECRET_LENGTH:
        return '{"error":"a secret of 1-%d characters is required"}' % origin.MAX_SECRET_LENGTH, 400

    origin.set_target(str(ip), secret)
    return


@add_route("/api/webhook/target", auth=True)
def app_webhook_target(request):
    """
    @api
    summary: Register a URL this board POSTs its rare events to
    auth: true
    request:
      body:
        - name: enable
          type: boolean
          required: false
          description: True to register a webhook (default), false to stop sending and forget it
        - name: url
          type: string
          required: false
          description: https:// or http:// URL to POST events to; required when enabling
        - name: secret
          type: string
          required: false
          description: Shared secret every request body is signed with; required when enabling
    response:
      status_codes:
        - code: 200
          description: Webhook updated
        - code: 400
          description: Missing or invalid url, or a missing/oversized secret
    @end

    Off unless registered.  Sends a reset after boot, a fault raised or
    cleared, the end of a game, a change to the adjustments or settings, the
    switch health after a game, software updates and a daily heartbeat.
    Each request carries X-Vector-Signature: hex HMAC-SHA256(secret, body).  The
    registration is saved in FRAM, so it survives reboots and updates.
    """
    import webhook

    data = request.data
    if not data.get("enable", True):
        webhook.clear_target()
        return

    max_url = '{"error":"an https:// or http:// url is required, with at most %d characters after the //"}' % webhook.MAX_URL_LENGTH

    url = data.get("url")
    if not url or not isinstance(url, str) or len(url) > webhook.MAX_URL_LENGTH + 8:
        return max_url, 400
    try:
        url.encode("ascii")
        webhook.parse_url(url)
    except Exception:
        return max_url, 400

    secret = data.get("secret")
    if not secret or not isinstance(secret, str) or len(secret) > webhook.MAX_SECRET_LENGTH:
        return '{"error":"a secret of 1-%d characters is required"}' % webhook.MAX_SECRET_LENGTH, 400
    try:
        secret.encode("ascii")
    except Exception:
        return '{"error":"secret must be ASCII"}', 400

    try:
        webhook.set_target(url, secret)
    except ValueError:
        return max_url, 400
    return


@add_route("/api/webhook/status", auth=True)
def app_webhook_status(request):
    """
    @api
    summary: Show the registered webhook URL and how delivery is going
    auth: true
    response:
      status_codes:
        - code: 200
          description: Webhook status returned
      body:
        description: The registered URL (null when none), events waiting, the last attempt's HTTP status or error, and whether this board always has the memory for https:// (false on an original Pico W)
        example: {"url": "https://example.com/hook", "queued": 0, "last_status": 200, "last_error": null, "https": true}
    @end
    """
    import os

    from webhook_gate import webhook_registered

    # webhook.py stays unloaded on a board that has no webhook
    if webhook_registered():
        import webhook

        status = webhook.get_status()
    else:
        status = {"url": None, "queued": 0, "last_status": None, "last_error": None}

    status["https"] = "RP2040" not in os.uname().machine
    return status


#
# Address Read / Write API
#
# A lightweight way to read and write arbitrary SRAM addresses.
#


@add_route("/api/address/read", auth=True)
def app_address_read(request):
    """
    @api
    summary: Read one or more bytes from SRAM at the given offset
    auth: true
    request:
      body:
        - name: offset
          type: integer
          required: true
          description: Byte offset relative to SRAM_DATA_BASE
        - name: count
          type: integer
          required: false
          description: Number of bytes to read (default 1, max 256)
    response:
      status_codes:
        - code: 200
          description: Values returned
      body:
        example: {"offset": 100, "values": [0, 255, 128]}
    @end
    """
    data = request.data
    offset = data.get("offset")
    if offset is None:
        return '{"error":"offset required"}', 400
    count = data.get("count", 1)
    if count < 1:
        count = 1
    if count > 256:
        count = 256
    if offset < 0 or (offset + count) > SRAM_DATA_LENGTH:
        return '{"error":"offset out of range"}', 400
    ram = uctypes.bytearray_at(SRAM_DATA_BASE + offset, count)
    return {"offset": offset, "values": list(ram)}


@add_route("/api/address/write", auth=True)
def app_address_write(request):
    """
    @api
    summary: Write one or more bytes to SRAM at the given offset
    auth: true
    request:
      body:
        - name: offset
          type: integer
          required: true
          description: Byte offset relative to SRAM_DATA_BASE
        - name: values
          type: array
          required: true
          description: List of byte values (0-255) to write
    response:
      status_codes:
        - code: 200
          description: Write completed
      body:
        example: {"offset": 100, "count": 3}
    @end
    """
    data = request.data
    offset = data.get("offset")
    values = data.get("values")
    if offset is None or values is None:
        return '{"error":"offset and values required"}', 400
    if not isinstance(values, list) or len(values) == 0:
        return '{"error":"values must be a non-empty list"}', 400
    if len(values) > 256:
        return '{"error":"max 256 bytes per write"}', 400
    if offset < 0 or (offset + len(values)) > SRAM_DATA_LENGTH:
        return '{"error":"offset out of range"}', 400
    ram = uctypes.bytearray_at(SRAM_DATA_BASE + offset, len(values))
    for i, v in enumerate(values):
        ram[i] = v & 0xFF
    return {"offset": offset, "count": len(values)}


@add_route("/api/logs", cool_down_seconds=10, single_instance=True, auth=True)
def app_getLogs(request):
    """
    @api
    summary: Download the system log, with a report on the board's state
    auth: true
    response:
      status_codes:
        - code: 200
          description: Log download streaming
      body:
        description: Plain text. The FRAM log oldest first, then board and version, raised faults, WiFi state (link status, RSSI, last join failure), every file with its size and CRC16 (the checksum update files carry), and last heap usage with micropython.mem_info(1) and its block by block map
    @end
    """
    from diagnostics import report_stream

    headers = {
        "Content-Type": "text/plain",
        "Content-Disposition": "attachment; filename=log.txt",
        "Connection": "close",
    }
    return report_stream(), 200, headers


#
# Special Formats
#


# 0 will always be default
@add_route("/api/formats/available")
def app_list_available_formats(request):
    """
    @api
    summary: Get the list of available game formats
    response:
      status_codes:
        - code: 200
          description: Formats returned
      body:
        description: Collection of available game formats with metadata and configuration options
        example:
            {
               "LowBall": {
                    "Id": 2,
                    "Description": "Only the lowest scoring ball counts",
                    "Options": {
                        "GetPlayerID": {
                            "Value": true,
                            "Name": "Collect Player Initials",
                            "Type": "fixed"
                        }
                    },
                    "Sort": "Normal"
                },
                "Standard": {
                    "Id": 0,
                    "Description": "Classic pinball scoring - highest score wins"
                }
            }
    @end
    """
    from Formats import get_available_formats

    return get_available_formats()


# set current format
@add_route("/api/formats/set", auth=True)
def app_set_current_format(request):
    """
    @api
    summary: Set the active game format
    auth: true
    request:
        body:
            - name: format_id
              type: int
              required: false
              description: Format identifier to activate
            - name: format_name
              type: string
              required: false
              description: Format name to activate
            - name: options
              type: dict
              required: false
              description: Configuration options for the selected format
    response:
      status_codes:
        - code: 200
          description: Format set successfully
        - code: 400
          description: Missing or invalid format identifier
    @end
    """
    from Formats import set_active_format

    data = request.data

    # Extract Options section if it exists
    format_id = data.get("format_id", data.get("format_name", None))
    if format_id is None:
        return {"error": "Missing format_id"}, 400

    # Set the active format with validation
    if not set_active_format(format_id, data.get("Options", {})):
        return {"error": f"Invalid format: {format_id}"}, 400

    from webhook_gate import call_webhook

    call_webhook("setting_changed", "score_format", None, format_id)
    return


# get active format(s)
@add_route("/api/formats/active")
def app_get_active_formats(request):
    """
    @api
    summary: Get the currently active game format
    response:
        status_codes:
        - code: 200
          description: Active format returned
      body:
        description: Current game format identifier and options
        examples:
            {
                "Name": "Standard",
                "Id": 0,
                "Description": "Classic pinball scoring - highest score wins",
            }

            {
                "Name": "Limbo",
                "Id": 1,
                "Description": "Score as low as possible",
                "Options": {
                    "GetPlayerID": {
                        "Name": "Collect Player Initials",
                        "Type": "fixed",
                        "Value": True
                    }
                },
                "Sort": "Reverse"
            }

    @end
    """
    from Formats import get_active_format

    return get_active_format()


# get switch diagnostics
@add_route("/api/diagnostics/switches")
def app_get_switch_diagnostics(request):
    """
    @api
    summary: Get diagnostic information for all switches
    response:
          description: Switch diagnostics returned
        body:
        description: Collection of switch records with row, column, value, and optional label
        example:
            [
                {
                    "row": 1,
                    "col": 1,
                    "val": 100,
                    "label": "Left Flipper"
                }
            ]
    @end
    """
    return Switches.get_diagnostics()


@add_route("/api/ball_search")
def app_ball_search(request):
    """
    @api
    summary: Ball searches per game and the tilt warning setting
    response:
      status_codes:
        - code: 200
          description: Values returned; null where this title does not support one
      body:
        example:
            {
                "per_game": 0.25,
                "games": 100,
                "tilt_warnings": 0
            }
    @end
    """
    import GameEvents

    return {
        "per_game": None if GameEvents.searches is None else round(GameEvents.average / 256, 2),
        "games": GameEvents.games,
        "tilt_warnings": GameEvents.tilt_warnings,
    }


@add_route("/api/ball_search/reset", auth=True)
def app_ball_search_reset(request):
    """
    @api
    summary: Start the ball searches per game average again from nothing
    auth: true
    response:
      status_codes:
        - code: 200
          description: Average reset
      body:
        example: "ok"
    @end
    """
    import GameEvents

    if GameEvents.searches is not None:
        GameEvents.average = GameEvents.games = 0
        GameEvents.save()


@add_route("/api/tilt/warnings", auth=True)
def app_tilt_warnings(request):
    """
    @api
    summary: Set the tilt warnings left for the ball in play, once or for every ball
    auth: true
    request:
      body:
        - name: warnings
          type: int
          required: true
          description: Warnings to give, 1 to 99. 1 is sudden death (the first warning tilts). 0 with every_ball goes back to the game's own setting
        - name: every_ball
          type: bool
          required: false
          description: Also give this many at the start of every ball from now on, until the board restarts
    response:
      status_codes:
        - code: 200
          description: Applied
        - code: 400
          description: Not supported on this title, or warnings out of range
      body:
        example: "ok"
    @end
    """
    import GameEvents

    warnings = request.data.get("warnings")
    if GameEvents.tilt_warnings is None or isinstance(warnings, bool) or not isinstance(warnings, int) or not 0 <= warnings <= 99:
        return "warnings must be 0 to 99 on a title with tilt support", 400
    GameEvents.set_tilt_warnings(warnings, bool(request.data.get("every_ball")))


#
# Updates
#
@add_route("/api/update/check")
def app_updates_available(request):
    """
    @api
    summary: Get the metadata for the latest available software version. This does not download or apply the update.
        Compare the returned version to the current version to determine if an update is available.
    response:
      status_codes:
        - code: 200
          description: Update metadata returned
        - code: 502
          description: The update information could not be fetched or its signature did not check out
      body:
        description: The release record from latest-v2.json, once its Warped Pinball signature checks out. ``sha256`` goes to the apply route. ``signed`` is the record as it was signed (``payload``, a JSON string, and its ``signature``); the admin page checks that signature again and renders the signed ``notes`` as HTML.
        example:
            {
                "release_page": "https://github.com/...",
                "notes": "Another Great Release! Here's what we changed",
                "published_at": "2025-12-30T17:54:49+00:00",
                "url": "https://github.com/...",
                "version": "1.9.0",
                "sha256": "<hex digest of the update file contents>",
                "signature": "<base64 RSA signature of that digest>",
                "signed": {"payload": "<the record as a JSON string>", "signature": "<base64 RSA signature of the payload>"}
            }
    @end
    """
    from update import latest_release

    try:
        release = latest_release()
    except Exception as e:
        return json_dumps({"error": f"Could not verify update information: {e}"}), 502, "application/json"

    from webhook_gate import webhook_registered

    if webhook_registered():
        from webhook import update_available

        update_available(release.get("version"))
    return release


@add_route("/api/update/apply", auth=True, finish_on_disconnect=True)
def app_apply_update(request):
    """
    @api
    summary: Download and apply a software update from the provided URL. Once started the update runs to its end on the device, even if the client stops reading the progress stream.
    auth: true
    request:
      body:
        - name: url
          type: string
          required: true
          description: Signed update package URL
        - name: sha256
          type: string
          required: false
          description: Expected hex SHA-256 of the update file (from the update check). When omitted the device looks it up for the latest release. Optional for developer builds, checked when given
        - name: skip_signature_check
          type: bool
          required: false
          description: Bypass signature validation (for developer builds)
    response:
      status_codes:
        - code: 200
          description: Streaming progress updates
      body:
        description: Sequence of JSON log entries with ``log`` and ``percent`` fields
        example:
            {
                "log": "Starting update",
                "percent": 0
            }
    @end
    """
    from logger import logger_instance as Log
    from update import apply_update, latest_release

    yield json_dumps({"log": "Starting update", "percent": 0})
    data = request.data
    skip_signature_check = data.get("skip_signature_check", False)
    expected_sha256 = data.get("sha256")
    # Callers like Origin only send the url; take the checksum from the signed release record when it is the latest release
    if not skip_signature_check and not expected_sha256:
        try:
            latest = latest_release()
            if latest.get("url") == data["url"]:
                expected_sha256 = latest.get("sha256")
        except Exception as e:
            Log.log(f"BKD: Could not look up update checksum: {e}")
        gc_collect()
    try:
        for response in apply_update(data["url"], skip_signature_check=skip_signature_check, expected_sha256=expected_sha256):
            log = response.get("log", None)
            if log:
                Log.log(f"BKD: {log}")
            yield json_dumps(response)
            gc_collect()
    except Exception as e:
        from gc import mem_free

        gc_collect()
        # free RAM goes in the log, most update failures on the Pico are memory
        Log.log(f"BKD: Error applying update: {e} (free RAM {mem_free()})")
        yield json_dumps({"log": f"Error applying update: {e}", "percent": 100})
        yield json_dumps({"log": "Try again in a moment", "percent": 100})


#
# APP mode route of AP mode only routes
#
def add_app_mode_routes():
    """Routes only available in app mode"""

    @add_route("/api/in_ap_mode")
    def app_inAPMode(request):
        """
        @api
        summary: Indicates if Vector is running in AP or app mode
        response:
          status_codes:
            - code: 200
              description: Mode reported
          body:
            description: Flag showing AP mode status. In AP mode it also says whether a WiFi and an admin password are saved (wifi_password_set, vector_password_set)
            example: {"in_ap_mode": false}
        @end
        """
        return {"in_ap_mode": False}


#
# AP mode routes
#
def add_ap_mode_routes():
    """Routes only available in AP mode"""

    @add_route("/api/in_ap_mode")
    def app_inAPMode(request):
        # This replaces the app mode version when in AP mode. Says whether
        # passwords are saved (never what they are), so setup can tell the
        # user a blank field keeps them.
        saved = ds_read_record("configuration", 0)
        return {
            "in_ap_mode": True,
            "wifi_password_set": bool(saved["password"]),
            "vector_password_set": bool(saved["Gpassword"]),
        }

    @add_route("/api/settings/set_vector_config")
    def app_setWifi(request):
        """
        @api
        summary: [AP Mode Only] Configure Wi-Fi credentials and default game
        request:
          body:
            - name: ssid
              type: string
              required: true
              description: Wi-Fi network name
            - name: wifi_password
              type: string
              required: true
              description: Wi-Fi network password; blank keeps the saved one when the ssid is unchanged
            - name: vector_password
              type: string
              required: true
              description: Password for authenticated API access. Required; blank keeps the saved one, and is refused when none is saved
            - name: game_config_filename
              type: string
              required: true
              description: Game configuration filename to load
        response:
          status_codes:
            - code: 200
              description: Configuration saved
          body:
            example: "ok"
        @end
        """
        from GameDefsLoad import list_game_configs

        all_game_configs = list_game_configs().keys()

        data = request.data
        if data["game_config_filename"] not in all_game_configs:
            return f"Invalid game config filename {data['game_config_filename']}", 400

        # Field sizes in the configuration record: ssid 32, wifi password 32, vector password 16
        for key, max_len in (("ssid", 32), ("wifi_password", 32), ("vector_password", 16)):
            value = data.get(key)
            if not isinstance(value, str) or len(value.encode("utf-8")) > max_len:
                return json_dumps({"error": f"Invalid {key}"}), 400
        # Any SSID is accepted, including one the scan never saw: hidden networks
        # don't broadcast their name, and the board finds them by asking for it
        if not data["ssid"]:
            return json_dumps({"error": "Invalid ssid"}), 400

        # A blank password keeps the saved one. The WiFi password only carries
        # over for the same network; a blank one for a new network means open.
        saved = ds_read_record("configuration", 0)
        wifi_password = data["wifi_password"]
        if not wifi_password and data["ssid"] == saved["ssid"]:
            wifi_password = saved["password"]

        # Setup needs an admin password, typed now or saved before. A board
        # already running without one keeps working; it is only asked for one
        # the next time it is set up.
        # Spaces at either end are dropped: the login prompt trims what is typed.
        vector_password = data["vector_password"].strip() or saved["Gpassword"]
        if not vector_password:
            return json_dumps({"error": "Invalid vector_password: a password is required"}), 400

        ds_write_record(
            "configuration",
            {
                "ssid": data["ssid"],
                "password": wifi_password,
                "Gpassword": vector_password,
                "gamename": data["game_config_filename"],
            },
        )

        Pico_Led.off()

        # Reboot immediately into normal mode so no second write can land; no response is sent
        import reset_control
        from machine import reset

        reset_control.reset()
        reset()

    @add_route("/api/available_ssids")
    def app_getAvailableSSIDs(request):
        """
        @api
        summary: [AP Mode Only] Scan for nearby Wi-Fi networks
        response:
          status_codes:
            - code: 200
              description: Networks listed
          body:
            description: SSID records with signal quality and configuration flag; a saved network the scan missed (hidden, or out of range) is last, with hidden true
            example:
                [
                    {
                        "ssid": "MyNetwork",
                        "rssi": -40,
                        "configured": true
                    },
                    {
                        "ssid": "MyHiddenNetwork",
                        "rssi": null,
                        "configured": true,
                        "hidden": true
                    }
                ]
        @end
        """
        import scanwifi

        available_networks = scanwifi.scan_wifi2()
        ssid = ds_read_record("configuration", 0)["ssid"]

        for network in available_networks:
            if network["ssid"] == ssid:
                network["configured"] = True
                break
        else:
            if ssid:
                available_networks.append({"ssid": ssid, "rssi": None, "configured": True, "hidden": True})

        return available_networks


def unload_idle_code():
    """Drop modules that are only used now and then from RAM; the next import loads them again.

    Together they hold about 11 KB.  On a Pico W that is the difference
    between an https:// webhook having room for its TLS handshake and not.
    """
    import sys

    for name in list(sys.modules):
        if name.split(".")[0] in ("update", "mrequests", "rsa", "Adjustments", "GameDefsLoad"):
            del sys.modules[name]
    gc_collect()


def settle_memory():
    """Make the lasting allocations of later imports now, at boot, while they still land low in memory.

    A TLS handshake needs 17 KB in one piece.  Made later, these would land in
    the middle of the largest free block.  This is a function of its own because
    go() never returns, and would keep whatever its local slots last held.
    """
    import sys
    from io import BytesIO

    # not uasyncio.core: that would load a second copy of it
    from asyncio.core import _io_queue

    # Two tables move when they grow, so grow them past any size they will need:
    # the loaded modules, and the sockets that uasyncio waits on
    loaded = set(sys.modules)
    for table, size in ((sys.modules, 48), (_io_queue.map, 8)):
        for i in range(size):
            table[i] = None
        for i in range(size):
            del table[i]
    streams = [BytesIO() for i in range(8)]
    for stream in streams:
        _io_queue.poller.register(stream)
    for stream in streams:
        _io_queue.poller.unregister(stream)

    # Importing a module leaves its names in RAM for good, so import what is
    # otherwise first loaded while the server runs.  Only what every board uses:
    # the table of names doubles in size (about 4 KB) when it fills up.
    for name in ("update", "mrequests.mrequests", "rsa.pkcs1", "rsa.key", "phew.ntp", "Adjustments"):
        try:
            __import__(name)
        except Exception as e:
            print("Could not preload", name, e)
        for module in list(sys.modules):
            if module not in loaded and not module.startswith("phew"):
                del sys.modules[module]
        gc_collect()


def refresh_release():
    """Scheduler task: look for a newer release.  The scheduler holds this function, not update.py's, so update.py can be unloaded."""
    from update import refresh_release as refresh

    try:
        refresh()
    finally:
        refresh = None
        unload_idle_code()
    # Copy the record now that the memory below it is free again, so it does
    # not stay in the middle of the largest free block
    if S.release:
        S.release = {key: "".join((value[:1], value[1:])) for key, value in S.release.items()}
        gc_collect()


def connect_to_wifi():
    from phew import is_connected_to_wifi as phew_is_connected
    from phew import set_dhcp_hostname
    from phew.server import initialize_timedate, schedule

    set_dhcp_hostname()

    if phew_is_connected():
        # Already associated (e.g. after a soft reboot, where the wifi chip
        # keeps its connection). Still report the IP so it shows on the terminal.
        from phew import get_ip_address

        print(f"Connected to wifi with IP address: {get_ip_address()}")
        return True

    Pico_Led.start_slow_blink()

    from displayMessage import init as init_display
    from faults import (
        ALL_WIFI,
        WIFI00,
        WIFI01,
        WIFI02,
        clear_fault,
        fault_is_raised,
        raise_fault,
    )
    from phew import connect_to_wifi as phew_connect
    from SPI_DataStore import writeIP

    wifi_credentials = ds_read_record("configuration", 0)
    ssid = wifi_credentials["ssid"]
    password = wifi_credentials["password"]
    print(f"Connecting to SSID: {ssid}")

    if not ssid:
        return False

    # Try a few times before raising a fault
    for i in range(_WIFI_MAX_ATTEMPTS):
        ip_address = phew_connect(ssid, password, timeout_seconds=10)
        if phew_is_connected():
            # TODO remove ip address args and move to scheduler
            writeIP(ip_address)
            init_display(ip_address)
            print(f"Connected to wifi with IP address: {ip_address}")

            # clear any wifi related faults
            if fault_is_raised(ALL_WIFI):
                clear_fault(ALL_WIFI)

            schedule(initialize_timedate, 5000, log="Server: Initialize time & date")
            # the update check answers from what this keeps, so no page waits on the internet
            unschedule_by_name("refresh_release")
            schedule(refresh_release, 30000, _RELEASE_REFRESH_MS)
            Pico_Led.on()
            return True

    # Why it failed, read before the scan changes the radio's state. The setup
    # page message and the fault come from the same code, so they agree.
    import network
    import scanwifi
    import wifi_health

    try:
        status = network.WLAN(network.STA_IF).status()
    except Exception:
        status = None
    # A rejected password needs no scan, and a hidden network never shows in one
    seen = status == network.STAT_WRONG_PASSWORD or any(found["ssid"] == ssid for found in scanwifi.scan_wifi2())
    code = wifi_health.save_join_error(status, seen)
    if code == 1:
        raise_fault(WIFI01, f"Invalid wifi credentials for ssid: {ssid}")
    elif code == 2:
        raise_fault(WIFI02, f"No wifi signal for ssid: {ssid}")
    else:
        raise_fault(WIFI00, f"Could not join ssid: {ssid} (wifi status {status})")
    return False


# Load <vectorSystem>_routes (em_routes, wpc_routes, ...) when this system's build has one.
# Routes only one system supports live in that system's src folder, so other boards
# neither ship nor define them. Must come after add_route is defined. Runs once, and
# the names are deleted afterwards so they don't stay in memory.
from os import listdir as _listdir  # noqa: E402

from systemConfig import vectorSystem as _vector_system  # noqa: E402

_routes_module = _vector_system + "_routes"
_files = _listdir()
if _routes_module + ".mpy" in _files or _routes_module + ".py" in _files:
    try:
        __import__(_routes_module)
    except Exception as e:
        # The file is there, so a failure is a real bug: log it, but keep the rest of the server up
        from logger import logger_instance as _Log

        _Log.log(f"BKD: Error importing {_routes_module}: {e}")
        del _Log
del _listdir, _vector_system, _routes_module, _files


def go(ap_mode):
    """Start the server and run the main loop"""
    # Allocate PICO led early - this grabs DMA0&1 and PIO1_SM0 before memory interfaces setup
    # wifi uses PICO LED to indicate status (since it is on wifi chip via spi also)
    Pico_Led.off()
    gc_threshold(2048 * 6)

    settle_memory()

    # check if configuration is valid
    wifi_credentials = ds_read_record("configuration", 0)
    if not wifi_credentials["ssid"]:
        print("No wifi credentials configured")
        ap_mode = True

    if ap_mode:
        from phew import access_point, dns
        from phew.server import set_callback

        print("Starting in AP mode")
        from displayMessage import init as init_display

        init_display("000.000.000.000")
        Pico_Led.start_fast_blink()
        add_ap_mode_routes()
        # send clients to the configure page
        set_callback(redirect)
        ap = access_point(_AP_NAME)
        ip = ap.ifconfig()[0]
        dns.run_catchall(ip)
    else:
        connect_to_wifi()
        add_app_mode_routes()
        from phew.server import set_callback

        set_callback(four_oh_four)

    print("-" * 10)
    print("Starting server")
    print("-" * 10)
    from phew.server import run

    run(ap_mode)
