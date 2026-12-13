import { adminCall, get } from "../api.js";
import { board } from "../board.js";
import { features } from "../system.js";
import { confirmAction, h, saveFile, setting, toast } from "../ui.js";

const today = () => new Date().toISOString().split("T")[0];

export default {
  id: "data",
  title: "Score data",
  blurb: "Export, import and reset the score boards",
  render(pane) {
    const exportScores = async () => {
      try {
        saveFile(
          `${board.name}_scores_${today()}.json`,
          JSON.stringify(await get("/api/export/scores")),
          "application/json",
        );
      } catch (error) {
        toast("The scores could not be exported.", true);
      }
    };
    pane.append(
      setting(
        "Export scores",
        "Download the leaderboard and tournament board as a file",
        h("button", { onclick: exportScores }, "Export"),
      ),
    );

    if (features.importScores) {
      const file = h("input", {
        type: "file",
        accept: "application/json,.json",
        class: "hide",
      });
      const button = h("button", { onclick: () => file.click() }, "Import");
      file.onchange = async () => {
        if (!file.files[0]) return;
        button.disabled = true;
        button.textContent = "Importing…";
        try {
          const data = JSON.parse(await file.files[0].text());
          const result = await (
            await adminCall(
              "/api/import/scores",
              data,
              "Those scores could not be imported.",
            )
          ).json();
          toast(
            result.success
              ? "Scores imported."
              : "Those scores could not be imported.",
            !result.success,
          );
        } catch (error) {
          if (error instanceof SyntaxError)
            toast("That is not a score export file.", true);
        }
        file.value = "";
        button.disabled = false;
        button.textContent = "Import";
      };
      pane.append(
        setting(
          "Import scores",
          "Add leaderboard scores from an export file",
          [file, button],
          "Adds the leaderboard scores from a file made with Export. Tournament scores are not imported. A score whose initials match a player here also goes on that player's personal list.",
        ),
      );
    }

    const reset = (title, detail, url, label) => async () => {
      if (await confirmAction(title, detail, label, true))
        adminCall(url).then(
          () => toast("Done."),
          () => {},
        );
    };
    pane.append(
      h("h2", null, "Reset"),
      setting(
        "Reset the leaderboard",
        "Tournament scores are kept",
        h(
          "button",
          {
            class: "danger",
            onclick: reset(
              "Reset the leaderboard?",
              "Every leaderboard score is erased. This cannot be undone.",
              "/api/leaders/reset",
              "Reset",
            ),
          },
          "Reset",
        ),
      ),
      setting(
        "Reset the tournament board",
        "Leaderboard scores are kept",
        h(
          "button",
          {
            class: "danger",
            onclick: reset(
              "Reset the tournament board?",
              "Every tournament score is erased. This cannot be undone.",
              "/api/tournament/reset",
              "Reset",
            ),
          },
          "Reset",
        ),
      ),
    );
  },
};
