#! /usr/bin/env python3
"""Work on the web UI without a board.

Bundles the page for one system the way dev/build.py does and serves it with
a stand-in for the board's API, with made-up scores and a game in progress:

    python dev/web_dev.py                 # http://localhost:8080, Sys11
    python dev/web_dev.py --system em
    python dev/web_dev.py --ap            # setup, as in AP mode

The page is rebuilt on every load, so edit a file under src/*/web and refresh.
The admin password is "pinball". Nothing here runs on a board.
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import random
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import Builder  # noqa: E402

PASSWORD = "pinball"
# The page only shows release information signed with the key it was built
# with. Nobody here has Warped Pinball's, so the stand-in makes one per run.
RELEASE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def signed_release(record):
    """`record` the way /api/update/check hands it over: with the signed copy the page checks."""
    payload = json.dumps(dict(record, product="fake"))
    signature = RELEASE_KEY.sign(payload.encode(), padding.PKCS1v15(), hashes.SHA256())
    return dict(record, signed={"payload": payload, "signature": base64.b64encode(signature).decode()})


def bundle(system):
    """The page for `system`, bundled but not gzipped."""
    with tempfile.TemporaryDirectory() as tmp:
        builder = Builder(os.path.join(tmp, "build"), "src", system)
        builder.release_key = RELEASE_KEY.public_key().public_numbers().n
        builder.copy_files_to_build.__wrapped__(builder)
        builder.bundle_web.__wrapped__(builder)
        with open(os.path.join(tmp, "build", "web", "index.html"), "rb") as f:
            return f.read()


class Board:
    """Made-up state, changed by the same requests a board takes."""

    def __init__(self, system, ap_mode):
        self.em = system == "em"
        self.ap_mode = ap_mode
        # setup: a board that was set up before and is back in AP mode
        self.setup_ssid = "Arcade-5G"
        self.setup_saved = True
        self.wifi_error = None
        self.setup = None  # what the setup page last saved
        self.started = time.time()
        self.game_clock = 0
        self.game_scores = [0, 0, 0, 0]
        self.boot_id = random.getrandbits(30) + 1
        self.challenges = set()
        self.name = "Sky Jump" if self.em else "Attack from Mars"
        self.players = {
            "0": {"initials": "MAX", "name": "Maxwell Mullin"},
            "1": {"initials": "PSB", "name": "Paul"},
            "2": {"initials": "ERN", "name": "Erin"},
            "3": {"initials": "ROB", "name": "Rob W"},
            "4": {"initials": "CRG", "name": "Craig"},
        }
        self.leaders = [
            self.score("MAX", 9214880, "12/02/2026", "10d"),
            self.score("PSB", 7650310, "11/28/2026", "14d"),
            self.score("ERN", 6902440, "11/21/2026", "21d"),
            self.score("MAX", 5118900, "11/19/2026", "23d"),
            self.score("ROB", 4873020, "11/14/2026", "28d"),
            self.score("CRG", 3906120, "11/02/2026", "40d"),
            self.score("AAA", 2455700, "10/30/2026", "43d"),
            self.score("PSB", 2190460, "10/24/2026", "49d"),
        ]
        self.tournament = [{"initials": i, "score": s, "game": g, "index": n} for n, (g, i, s) in enumerate([(1, "MAX", 3120400), (1, "PSB", 2877010), (2, "ERN", 5410220), (2, "ROB", 1200340)])]
        self.claimable = [[["", 3906120], ["", 1220480], ["PSB", 2874300]], [["", 987650]]]
        self.ball_searches, self.searches_per_game = 4, 0.31
        self.settings = {"tournament_mode": False, "show_ip": True, "on-machine": True, "web-ui": True, "enabled": True, "always": False, "network_name": ""}
        self.profiles = [["Free play", True, True], ["Tournament", False, True], ["", False, False], ["", False, False]]
        # what a WPC board with every kind of format option answers
        initials = {"Name": "Collect Player Initials", "Type": "fixed", "Value": True}
        self.formats = {
            "Standard": {"Id": 0, "Description": "Classic pinball scoring - highest score wins"},
            "Limbo": {"Id": 1, "Sort": "Reverse", "Description": "Score as low as possible", "Options": {"GetPlayerID": initials}},
            "LowBall": {"Id": 2, "Sort": "Normal", "Description": "Only the lowest scoring ball counts", "Options": {"GetPlayerID": initials}},
            "Golf": {
                "Id": 3,
                "Sort": "Reverse",
                "Description": "Hit a specific target in the least number of balls",
                "Options": {"GetPlayerID": initials, "Target": {"Name": "Target Switch", "Type": "ListSelect", "List": ["Left Loop High", "Center Ramp Enter"], "Value": "Left Loop High"}},
            },
            "Practice": {
                "Id": 4,
                "Description": "Practice mode with unlimited balls and no score tracking",
                "Options": {"MaxScore": {"Name": "Score Cap", "Type": "NumberRange", "Range": {"Low": 10000, "High": 400000}, "Value": 30000}, "GetPlayerID": {"Type": "fixed", "Value": False}},
            },
            "Decay": {
                "Id": 5,
                "Description": "Score decreases over time",
                "Options": {"ScoreDecay": {"Name": "Decay percent per 2 seconds", "type": "NumberRange", "Range": {"Low": 1, "High": 20}, "Value": 4}, "GetPlayerID": {"Value": True}},
            },
            "LongestBall": {"Id": 6, "Sort": "Normal", "Description": "Longest single ball play time wins", "Options": {"GetPlayerID": initials}},
            "OneBall": {"Id": 7, "Sort": "Normal", "Description": "Only one ball to play", "Options": {"GetPlayerID": initials}},
        }
        self.format = self.next_format = dict(self.formats["Standard"], Name="Standard")
        self.em_config = {"name": self.name, "players": 4, "reels_per_player": 4, "dummy_reels": 1, "startpause": 9, "endpause": 5, "hardware_version": "4player"}
        self.sensitivity = -12
        self.timing = {f"p{p}_{kind}": [1 if kind == "score" else 6] * 5 for p in range(1, 5) for kind in ("score", "reset")}

    def score(self, initials, score, date, ago):
        name = next((p["name"] for p in self.players.values() if p["initials"] == initials), "")
        return {"initials": initials, "full_name": name, "score": score, "date": date, "ago": ago}

    def ranked(self, rows):
        return [dict(row, rank=i + 1) for i, row in enumerate(rows)]

    def game_status(self):
        # A four player, three ball game played one second at a time: mostly
        # small scores, a pause now and then, a steady run in the middle of
        # every other turn, the odd big score and a rare huge one. Player 2
        # gets a tilt danger, player 3 two and then tilts, and player 4's ball
        # goes missing for a while, so the game searches for it twice.
        now = int(time.time() - self.started)
        while self.game_clock < now:
            self.game_clock += 1
            t = self.game_clock % 290
            if t == 0:
                self.game_scores = [0, 0, 0, 0]
            if t >= 264:
                continue
            turn, second = divmod(t, 22)
            roll = random.random()
            steady = turn % 2 == 0 and 6 <= second < 20
            rise = 0 if roll < (0.02 if steady else 0.3) else (4000 if steady else 500) + random.randrange(600) * 10
            if roll > 0.93:
                rise = 30000 + random.randrange(6000) * 10
            if roll > 0.985:
                rise = 300000 + random.randrange(30000) * 10
            if (turn % 4 == 2 and second >= 17) or (turn % 4 == 3 and 4 <= second < 19):
                rise = 0
            if turn % 4 == 3 and second in (10, 16):
                self.ball_searches += 1
            self.game_scores[turn % 4] += rise
        t = self.game_clock % 290
        if t >= 264:
            return {"GameActive": False, "Scores": [0, 0, 0, 0], "BallInPlay": 0, "PlayerUp": 0, "PlayersInGame": 0}
        turn, second = divmod(t, 22)
        hits = {1: (7,), 2: (6, 12, 17)}.get(turn % 4, ())
        # player 2 earns an extra ball on ball 2 and plays it from second 14
        extra = 1 if turn == 5 and 6 <= second < 14 else 0
        # player 1 has a multiball on ball 2 from second 6 to 16
        balls = 2 if turn == 4 and 6 <= second < 16 else 1
        return {
            "GameActive": True,
            "Scores": list(self.game_scores),
            "BallInPlay": 1 + turn // 4,
            "PlayerUp": 1 + turn % 4,
            "PlayersInGame": 4,
            "BallSearches": self.ball_searches,
            "TiltLeft": 3 - sum(second >= at for at in hits),
            "game_num": self.game_clock // 290 % 100,
            # end of ball bonus: builds through the turn, multiplier from the second half
            "Bonus": 1000 * (1 + second),
            "BonusX": 2 if second >= 11 else 1,
            "ExtraBalls": extra,
            "BallsInPlay": balls,
        }

    def bests(self):
        rows = []
        for pid, player in self.players.items():
            own = [row for row in self.leaders if row["initials"] == player["initials"]]
            if own:
                rows.append(dict(max(own, key=lambda row: row["score"]), player_id=int(pid)))
        return self.ranked(sorted(rows, key=lambda row: -row["score"]))

    def handle(self, path, data):
        """Returns (status, body). A dict or list body is sent as JSON."""
        s = self.settings
        if path == "/api/in_ap_mode":
            if not self.ap_mode:
                return 200, {"in_ap_mode": False}
            return 200, {"in_ap_mode": True, "wifi_password_set": self.setup_saved, "vector_password_set": self.setup_saved}
        if path == "/api/auth/challenge":
            challenge = "%064x" % random.getrandbits(256)
            self.challenges.add(challenge)
            return 200, {"challenge": challenge}
        if path == "/api/version":
            return 200, {"version": "2.1.0", "boot_id": self.boot_id}
        if path == "/api/game/name":
            return 200, self.name
        if path == "/api/game/status":
            return 200, self.game_status()
        if path == "/api/fault":
            return 200, []
        if path == "/api/network/peers":
            return 200, {
                "192.168.16.113": {"name": self.name, "self": True},
                "192.168.16.114": {"name": "Medieval Madness", "self": False},
                "192.168.16.120": {"name": "Twilight Zone", "self": False},
                "192.168.16.131": {"name": "High Speed", "self": False},
            }
        if path == "/api/leaders":
            return 200, self.ranked(self.leaders)
        if path == "/api/tournament":
            return 200, self.ranked(self.tournament)
        if path == "/api/personal/bests":
            return 200, self.bests()
        if path == "/api/players":
            return 200, self.players
        if path == "/api/player/scores":
            initials = self.players[str(data["id"])]["initials"]
            return 200, self.ranked([row for row in self.leaders if row["initials"] == initials])
        if path == "/api/player/update":
            if data["initials"].strip() or data["full_name"].strip():
                self.players[str(data["id"])] = {"initials": data["initials"], "name": data["full_name"]}
            else:
                self.players.pop(str(data["id"]), None)
            return 200, "ok"
        if path == "/api/score/delete":
            gone = {(d["initials"], d["score"]) for d in data["delete"]}
            self.leaders = [row for row in self.leaders if (row["initials"], row["score"]) not in gone]
            return 200, {"success": True}
        if path == "/api/scores/claimable":
            return 200, [game for game in self.claimable if any(i == "" for i, _ in game)] if s["web-ui"] else []
        if path == "/api/scores/claim":
            for game in self.claimable:
                for entry in game:
                    if entry == ["", data["score"]]:
                        entry[0] = data["initials"]
                        self.leaders.append(self.score(data["initials"], data["score"], "12/12/2026", "now"))
                        self.leaders.sort(key=lambda row: -row["score"])
                        return 200, "ok"
            return 400, {"error": "no such score"}
        if path == "/api/leaders/reset":
            self.leaders = []
            return 200, "ok"
        if path == "/api/tournament/reset":
            self.tournament = []
            return 200, "ok"
        if path == "/api/settings/get_tournament_mode":
            return 200, {"tournament_mode": s["tournament_mode"]}
        if path == "/api/settings/get_claim_methods":
            return 200, {"on-machine": s["on-machine"], "web-ui": s["web-ui"]}
        if path == "/api/settings/get_show_ip":
            return 200, {"show_ip": s["show_ip"]}
        if path in ("/api/settings/set_tournament_mode", "/api/settings/set_claim_methods", "/api/settings/set_show_ip", "/api/time/set_midnight_madness"):
            s.update({key: bool(value) for key, value in data.items()})
            return 200, "ok"
        if path == "/api/time/midnight_madness_available":
            return 200, {"available": not self.em}
        if path == "/api/time/get_midnight_madness":
            return 200, {"enabled": s["enabled"], "always": s["always"]}
        if path == "/api/settings/get_network_name":
            return 200, {"name": s["network_name"], "default": "WP-AFM", "current": "WP-AFM"}
        if path == "/api/settings/set_network_name":
            s["network_name"] = data["name"].upper()[:18]
            return 200, {"name": s["network_name"]}
        if path == "/api/wifi/status":
            return 200, {"ssid": "Arcade-5G", "rssi": -58, "connected": True, "hostname": s["network_name"] or "WP-AFM"}
        if path == "/api/adjustments/status":
            return 200, {"profiles": self.profiles, "adjustments_support": True}
        if path == "/api/adjustments/name":
            self.profiles[data["index"]][0] = data["name"]
            return 200, "ok"
        if path == "/api/adjustments/capture":
            self.profiles[data["index"]][2] = True
            return 200, "ok"
        if path == "/api/adjustments/restore":
            for i, profile in enumerate(self.profiles):
                profile[1] = i == data["index"]
            return 200, "ok"
        if path == "/api/formats/available":
            return 200, self.formats
        if path == "/api/formats/active":
            if not self.game_status()["GameActive"]:
                self.format = self.next_format
            return 200, self.format if self.next_format == self.format else dict(self.format, Next=self.next_format)
        if path == "/api/formats/set":
            name = next((name for name, f in self.formats.items() if f["Id"] == data.get("format_id")), None)
            if name is None:
                return 400, {"error": "Invalid format"}
            self.next_format = dict(json.loads(json.dumps(self.formats[name])), Name=name)
            for key, option in data.get("Options", {}).items():
                self.next_format["Options"][key].update(option)
            return 200, "ok"
        if path == "/api/update/check":
            return 200, signed_release(
                {
                    "version": "2.2.0",
                    "url": "http://example.invalid/update.json",
                    "sha256": "00",
                    "release_page": "https://github.com/warped-pinball/vector/releases",
                    "notes": "<ul><li>A redesigned web page</li><li>Fewer, larger requests</li></ul>",
                }
            )
        if path == "/api/export/scores":
            return 200, {"scores": {"leaders": self.leaders, "tournament": self.tournament}, "version": 1}
        if path == "/api/import/scores":
            return 200, {"success": True}
        if path == "/api/diagnostics/switches":
            return 200, [{"row": r, "col": c, "val": (r * 37 + c * 53) % 101 if (r + c) % 7 else 0, "label": f"Switch {c}{r}"} for r in range(1, 9) for c in range(1, 9)]
        if path == "/api/ball_search":
            return 200, {"per_game": self.searches_per_game, "games": 100, "tilt_warnings": 0}
        if path == "/api/ball_search/reset":
            self.searches_per_game = 0
            return 200, "ok"
        if path == "/api/tilt/warnings":
            return 200, "ok"
        if path in ("/api/logs", "/api/memory-snapshot"):
            return 200, "made-up content\n"
        if path in ("/api/game/reboot", "/api/settings/factory_reset", "/api/time/trigger_midnight_madness"):
            return 200, "ok"
        # setup (AP mode)
        if path == "/api/available_ssids":
            time.sleep(1)
            seen = [{"ssid": name, "rssi": rssi, "configured": name == self.setup_ssid} for name, rssi in (("Arcade-5G", -52), ("Arcade-Guest", -67), ("Workshop", -81))]
            if self.setup_ssid and not any(net["configured"] for net in seen):
                seen.append({"ssid": self.setup_ssid, "rssi": None, "configured": True, "hidden": True})
            return 200, seen
        if path == "/api/game/configs_list":
            return 200, {
                "AttackMars_11": {"name": "Attack from Mars", "rom": "1.1"},
                "AttackMars_113": {"name": "Attack from Mars", "rom": "1.13"},
                "MM_10": {"name": "Medieval Madness", "rom": "1.0"},
                "GenericEM": {"name": "EM", "rom": ""},
            }
        if path == "/api/game/active_config":
            return 200, {"active_config": "AttackMars_113"}
        if path == "/api/last_ip":
            return 200, {"ip": "192.168.16.113", "wifi_error": self.wifi_error}
        if path == "/api/settings/set_vector_config":
            # the sizes and the kept passwords of the real route
            for key, most in (("ssid", 32), ("wifi_password", 32), ("vector_password", 16)):
                if not isinstance(data.get(key), str) or len(data[key].encode()) > most:
                    return 400, {"error": "Invalid " + key}
            if not data["ssid"] or not (data["vector_password"] or self.setup_saved):
                return 400, {"error": "Invalid " + ("vector_password" if data["ssid"] else "ssid")}
            if data.get("game_config_filename") not in ("AttackMars_11", "AttackMars_113", "MM_10", "GenericEM"):
                return 400, {"error": "Invalid game config filename"}
            self.setup = dict(data)
            print("setup saved:", {key: value for key, value in data.items() if "password" not in key})
            return 200, "ok"
        # EM
        if path == "/api/em/get_config":
            return 200, self.em_config
        if path == "/api/em/set_config":
            self.em_config.update(data)
            self.name = data["name"]
            return 200, "ok"
        if path == "/api/em/get_sensitivity":
            return 200, {"sensitivity": self.sensitivity}
        if path == "/api/em/set_sensitivity":
            self.sensitivity = data["sensitivity"]
            return 200, {"status": "ok", "sensitivity": self.sensitivity}
        if path == "/api/em/recalibrate_sensors":
            self.sensitivity = 0
            return 200, {"status": "ok", "sensitivity": 0}
        if path == "/api/em/get_timing_sensitivity":
            return 200, self.timing
        if path == "/api/em/set_timing_sensitivity":
            self.timing.update(data)
            return 200, dict(self.timing, status="ok")
        return 404, "Not found"


# Routes the board only runs for a request signed with the admin password.
AUTH = {
    "/api/player/update", "/api/score/delete", "/api/leaders/reset", "/api/tournament/reset", "/api/settings/set_tournament_mode",
    "/api/settings/set_claim_methods", "/api/settings/set_show_ip", "/api/time/set_midnight_madness", "/api/settings/set_network_name",
    "/api/adjustments/name", "/api/adjustments/capture", "/api/adjustments/restore", "/api/formats/set", "/api/update/apply", "/api/import/scores", "/api/logs",
    "/api/game/reboot", "/api/settings/factory_reset", "/api/time/trigger_midnight_madness", "/api/em/set_config", "/api/em/set_sensitivity",
    "/api/em/recalibrate_sensors", "/api/em/set_timing_sensitivity",
}  # fmt: skip


def make_handler(board, system):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body, content_type="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body)
            if isinstance(body, str):
                body = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if path in ("/", "/index.html"):
                return self.reply(200, bundle(system), "text/html")
            if path == "/manifest.json":
                return self.reply(200, "{}")
            if path in AUTH:
                challenge = self.headers.get("X-Auth-challenge", "")
                expected = hmac.new(PASSWORD.encode(), (challenge + path + raw).encode(), hashlib.sha256).hexdigest()
                if challenge not in board.challenges or self.headers.get("X-Auth-HMAC") != expected:
                    return self.reply(401, {"error": "Bad Credentials"})
                board.challenges.discard(challenge)
            print(self.command, path, raw[:80])
            if path == "/api/update/apply":
                # progress arrives over a few seconds, as it does from a board
                self.send_response(200)
                self.end_headers()
                for n in range(1, 11):
                    self.wfile.write(json.dumps({"log": f"Writing file {n}", "percent": n * 10}).encode())
                    self.wfile.flush()
                    time.sleep(0.4)
                return
            self.reply(*board.handle(path, json.loads(raw) if raw else {}))

        do_POST = do_GET

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--system", default="sys11", help="sys11, wpc, em, ... (default sys11)")
    parser.add_argument("--ap", action="store_true", help="act like a board in AP mode (setup)")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    bundle(args.system)  # fail now if the page does not build
    print(f"http://localhost:{args.port}  ({args.system}, admin password: {PASSWORD})")
    ThreadingHTTPServer(("", args.port), make_handler(Board(args.system, args.ap), args.system)).serve_forever()


if __name__ == "__main__":
    main()
