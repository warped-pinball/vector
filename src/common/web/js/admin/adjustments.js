import { adminCall, get } from "../api.js";
import { confirmAction, h, toast } from "../ui.js";

export default {
  id: "adjustments",
  title: "Adjustments",
  blurb: "Save the game's adjustments as profiles and switch between them",
  render(pane) {
    const body = h("div");
    pane.append(
      h(
        "p",
        { class: "muted" },
        "Set the adjustments on the machine as usual, then save them here as a profile, for example “Free play” and “Tournament”. Using a profile restarts the game with those adjustments.",
      ),
      body,
    );
    load(body).catch(console.warn);
  },
};

async function load(body) {
  const status = await get("/api/adjustments/status");
  if (status.adjustments_support === false) {
    body.replaceChildren(
      h(
        "p",
        { class: "note" },
        "Adjustment profiles are not supported for this game or ROM yet. ",
        h(
          "a",
          {
            href: "https://github.com/warped-pinball/vector/issues/new/choose",
            target: "_blank",
            rel: "noopener",
          },
          "Ask for it on GitHub",
        ),
        " and we will prioritize it.",
      ),
    );
    return;
  }
  const again = () => load(body).catch(console.warn);
  body.replaceChildren(
    ...status.profiles.map(([name, active, exists], index) => {
      const label = name || `Profile ${index + 1}`;
      const input = h("input", {
        type: "text",
        value: name,
        placeholder: `Name profile ${index + 1}`,
        maxLength: 16,
        "aria-label": `Name of profile ${index + 1}`,
      });
      input.onchange = () =>
        adminCall("/api/adjustments/name", { index, name: input.value }).then(
          again,
          again,
        );
      const capture = async () => {
        if (
          !(await confirmAction(
            `Save the current adjustments as “${label}”?`,
            exists ? "This replaces what the profile holds now." : "",
            "Save",
          ))
        )
          return;
        adminCall("/api/adjustments/capture", { index }).then(again, again);
      };
      const restore = async () => {
        if (
          !(await confirmAction(
            `Use “${label}”?`,
            "The game restarts with these adjustments.",
            "Use and restart",
          ))
        )
          return;
        if ((await get("/api/game/status")).GameActive) {
          toast("A game is in progress. Try again when it has ended.", true);
          return;
        }
        adminCall("/api/adjustments/restore", { index }).then(again, again);
      };
      return h(
        "div",
        { class: "set profile" },
        h(
          "div",
          null,
          input,
          active && h("small", { class: "inuse" }, "In use"),
        ),
        h(
          "div",
          { class: "inline" },
          h("button", { onclick: capture }, "Save current"),
          h("button", { disabled: !exists, onclick: restore }, "Use"),
        ),
      );
    }),
  );
}
