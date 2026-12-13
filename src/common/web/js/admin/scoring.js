import { adminCall } from "../api.js";
import { settings } from "../board.js";
import { features } from "../system.js";
import { filled, h, setting, toggle } from "../ui.js";

export default {
  id: "scoring",
  title: "Scoring",
  render(pane) {
    const body = h("div");
    pane.append(body);
    filled(body, load);
  },
};

async function load(body) {
  const {
    tournament_mode: tournament,
    claim_methods: claim,
    midnight_madness: madness,
  } = await settings();
  body.append(
    setting(
      "Tournament mode",
      "Scores go to the tournament board",
      toggle("Tournament mode", tournament, (on) =>
        adminCall("/api/settings/set_tournament_mode", {
          tournament_mode: on ? 1 : 0,
        }),
      ),
      "While this is on, every game is recorded on the tournament board in the order played, and the leaderboard is left alone.",
    ),
  );

  const saveClaim = () =>
    adminCall("/api/settings/set_claim_methods", {
      "on-machine": claim["on-machine"] ? 1 : 0,
      "web-ui": claim["web-ui"] ? 1 : 0,
    });
  const method = (key, label, line, help) =>
    setting(
      label,
      line,
      toggle(label, claim[key], (on) => ((claim[key] = on), saveClaim())),
      help,
    );
  body.append(h("h2", null, "Claiming scores"));
  if (features.onMachineClaim) {
    body.append(
      method(
        "on-machine",
        "Initials on the machine",
        "Ask for initials after every game",
        "The machine runs its high score entry after every game, so each score gets initials. Only for games where players can enter initials.",
      ),
    );
  }
  body.append(
    method(
      "web-ui",
      "Initials from this page",
      "Players claim a score on the Scores page",
      "For a short time after a game, the Scores page offers its scores to be claimed with a player's initials.",
    ),
  );

  if (!madness.available) return;
  const saveMadness = () =>
    adminCall("/api/time/set_midnight_madness", {
      enabled: madness.enabled ? 1 : 0,
      always: madness.always ? 1 : 0,
    });
  const now = h(
    "button",
    {
      disabled: !madness.enabled,
      onclick: () =>
        adminCall("/api/time/trigger_midnight_madness").catch(() => {}),
    },
    "Start now",
  );
  body.append(
    h("h2", null, "Midnight Madness"),
    setting(
      "Midnight Madness",
      "Let the game run it",
      toggle(
        "Midnight Madness",
        madness.enabled,
        (on) => ((madness.enabled = on), (now.disabled = !on), saveMadness()),
      ),
    ),
    setting(
      "Every game",
      "Start it in every game, whatever the time",
      toggle(
        "Midnight Madness every game",
        madness.always,
        (on) => ((madness.always = on), saveMadness()),
      ),
    ),
    setting("Start Midnight Madness", "Run it once, right now", now),
  );
}
