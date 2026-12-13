// EM only: what the machine is. An EM has no ROM to read this from.

import { adminCall, get } from "../api.js";
import { h, segmented, setting, stepper, toast } from "../ui.js";

export default {
  id: "game",
  title: "Game setup",
  blurb: "The game's name, players and score reels",
  render(pane) {
    const body = h("div");
    pane.append(body);
    load(body).catch(console.warn);
  },
};

async function load(body) {
  const config = await get("/api/em/get_config");
  // a two player board only reads the sensors of players 1 and 2
  const maxPlayers = config.hardware_version === "2player" ? 2 : 4;
  const name = h("input", {
    type: "text",
    value: config.name || "",
    placeholder: "Game name",
    "aria-label": "Game name",
  });
  const save = h(
    "button",
    { class: "primary", disabled: true },
    "Save game setup",
  );
  const changed = (key) => (value) => {
    config[key] = value;
    save.disabled = false;
  };
  name.oninput = () => changed("name")(name.value);
  save.onclick = async () => {
    save.disabled = true;
    try {
      const {
        name,
        players,
        reels_per_player,
        dummy_reels,
        startpause,
        endpause,
      } = config;
      await adminCall(
        "/api/em/set_config",
        { name, players, reels_per_player, dummy_reels, startpause, endpause },
        "The game setup could not be saved.",
      );
      toast("Game setup saved.");
    } catch (error) {
      save.disabled = false;
    }
  };
  const players = [1, 2, 3, 4].slice(0, maxPlayers).map((n) => [n, String(n)]);
  body.append(
    h(
      "label",
      { class: "f" },
      "Game name",
      h("small", null, "Shown at the top of every page"),
    ),
    name,
    setting(
      "Players",
      "How many players the machine has",
      segmented(
        players,
        Math.min(config.players, maxPlayers),
        changed("players"),
        "compact",
      ),
    ),
    setting(
      "Score reels per player",
      "The reels that turn",
      stepper(
        "score reels",
        config.reels_per_player,
        { min: 1, max: 5 },
        changed("reels_per_player"),
      ),
      "Count the reels that move for one player. Leave out zeros that are printed on the backglass.",
    ),
    setting(
      "Dummy reels",
      "Zeros printed on the backglass",
      stepper(
        "dummy reels",
        config.dummy_reels,
        { min: 0, max: 4 },
        changed("dummy_reels"),
      ),
      "Some games show a painted 0 after the last reel. Count those here so scores read the way the backglass shows them: with 1 dummy reel, 4,520 on the reels is recorded as 45,200.",
    ),
    setting(
      "Start pause",
      "Seconds to ignore the reels while a game resets",
      stepper(
        "start pause",
        config.startpause,
        { min: 2, max: 30, suffix: " s" },
        changed("startpause"),
      ),
      "When a game starts the reels spin back to zero. Vector waits this long before it counts, so the reset is not taken for scoring.",
    ),
    setting(
      "End pause",
      "Seconds of quiet before a game counts as over",
      stepper(
        "end pause",
        config.endpause,
        { min: 2, max: 30, suffix: " s" },
        changed("endpause"),
      ),
      "A game is over once no reel has moved for this long. Raise it if games end too early during a long bonus count.",
    ),
    h("div", { class: "rowhead end" }, save),
  );
}
