import { adminCall, get } from "../api.js";
import { board } from "../board.js";
import { features } from "../system.js";
import { confirmAction, forget, h, setting, toast } from "../ui.js";

export default {
  id: "machine",
  title: "Machine",
  render(pane) {
    const ask = (title, detail, url, label) => async () => {
      if (await confirmAction(title, detail, label, true))
        adminCall(url).then(
          () => toast("Done."),
          () => {},
        );
    };
    if (features.romVersion) {
      const row = setting(
        "Game",
        "Loading…",
        null,
        "The game and ROM version picked in setup. If it does not match the ROM in the machine, go back to setup (see Help) and pick the right one.",
      );
      pane.append(row);
      // The config file is <Game>_<ROM>, as in the setup page's list
      const small = row.querySelector("small");
      Promise.all([
        board.name || fetch("/api/game/name").then((r) => r.text()),
        get("/api/game/active_config"),
      ])
        .then(([name, { active_config: file }]) => {
          small.textContent = `${name} · ROM ${file.split("_").pop()}`;
        })
        .catch(() => (small.textContent = "Could not load"));
    }
    if (features.rebootGame) {
      pane.append(
        setting(
          "Restart the pinball machine",
          "Powers the game off and on",
          h(
            "button",
            {
              class: "danger",
              onclick: ask(
                "Restart the pinball machine?",
                "A game in progress is lost.",
                "/api/game/reboot",
                "Restart",
              ),
            },
            "Restart",
          ),
        ),
      );
    }
    pane.append(
      setting(
        "Clear this browser's saved data",
        "Logs you out here; nothing on the board changes",
        h("button", { onclick: () => (forget(), location.reload()) }, "Clear"),
        "Use this if a page keeps acting strangely after a reload.",
      ),
      setting(
        "Factory reset",
        "Erases every setting and score",
        h(
          "button",
          {
            class: "danger",
            onclick: ask(
              "Factory reset Vector?",
              "Every setting and score is erased, the machine restarts, and Vector goes back to setup.",
              "/api/settings/factory_reset",
              "Erase everything",
            ),
          },
          "Factory reset",
        ),
        "The machine restarts right away and Vector returns to setup. Do this before moving a Vector board into another pinball machine.",
      ),
    );
  },
};
