import { adminCall } from "../api.js";
import { features } from "../system.js";
import { confirmAction, h, setting, toast } from "../ui.js";

export default {
  id: "machine",
  title: "Machine",
  blurb: "Restart the game, or reset Vector to factory settings",
  render(pane) {
    const ask = (title, detail, url, label) => async () => {
      if (await confirmAction(title, detail, label, true))
        adminCall(url).then(
          () => toast("Done."),
          () => {},
        );
    };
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
        h(
          "button",
          { onclick: () => (localStorage.clear(), location.reload()) },
          "Clear",
        ),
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
