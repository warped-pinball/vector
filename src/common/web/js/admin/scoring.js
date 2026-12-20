import { adminCall, get } from "../api.js";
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
  const tournament = await get("/api/settings/get_tournament_mode");
  body.append(
    setting(
      "Tournament mode",
      "Scores go to the tournament board",
      toggle("Tournament mode", tournament.tournament_mode, (on) =>
        adminCall("/api/settings/set_tournament_mode", {
          tournament_mode: on ? 1 : 0,
        }),
      ),
      "While this is on, every game is recorded on the tournament board in the order played, and the leaderboard is left alone.",
    ),
  );

  const claim = await get("/api/settings/get_claim_methods");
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

  if (!(await get("/api/time/midnight_madness_available")).available) return;
  const madness = await get("/api/time/get_midnight_madness");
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
    "Trigger now",
  );
  body.append(
    h("h2", null, "Midnight Madness"),
    h(
      "p",
      { class: "muted" },
      "A mode the game starts by itself at midnight. Vector sets the game's clock, so it can also start it whenever you like.",
    ),
    setting(
      "Enable Midnight Madness",
      "The game starts it at midnight",
      toggle(
        "Enable Midnight Madness",
        madness.enabled,
        (on) => ((madness.enabled = on), (now.disabled = !on), saveMadness()),
      ),
    ),
    setting(
      "Trigger it every game",
      "Midnight Madness starts in each game, whatever the time",
      toggle(
        "Trigger Midnight Madness every game",
        madness.always,
        (on) => ((madness.always = on), saveMadness()),
      ),
    ),
    setting("Trigger it now", "Starts Midnight Madness once, right away", now),
  );
}
