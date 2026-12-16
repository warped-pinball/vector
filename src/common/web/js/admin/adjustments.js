import { adminCall, get } from "../api.js";
import { confirmAction, filled, h, icon, toast } from "../ui.js";

export default {
  id: "adjustments",
  title: "Adjustments",
  render(pane) {
    const body = h("div");
    pane.append(
      h(
        "p",
        { class: "muted" },
        "Set the adjustments on the machine as usual, then capture them here as a profile, for example “Free play” and “Tournament”. Picking a profile restarts the game with those adjustments.",
      ),
      body,
    );
    filled(body, load);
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
  const list = h("div", { class: "profiles", role: "radiogroup" });
  status.profiles.forEach(([name, active, exists], index) => {
    const label = name || `Profile ${index + 1}`;
    const capture = async () => {
      if (
        !(await confirmAction(
          `Capture the current adjustments as “${label}”?`,
          exists ? "This replaces what the profile holds now." : "",
          "Capture",
        ))
      )
        return;
      adminCall("/api/adjustments/capture", { index }).then(again, again);
    };
    // Picking a profile restarts the game, so the choice is asked about
    // first and the mark only moves once the board has done it.
    const radio = h("input", {
      type: "radio",
      name: "profile",
      checked: !!active,
      disabled: !exists,
      "aria-label": exists ? label : `Profile ${index + 1}, empty`,
    });
    radio.onchange = async () => {
      radio.checked = false;
      if (
        !(await confirmAction(
          `Use “${label}”?`,
          "The game restarts with these adjustments.",
          "Use and restart",
        ))
      )
        return again();
      if ((await get("/api/game/status")).GameActive) {
        toast("A game is in progress. Try again when it has ended.", true);
        return again();
      }
      adminCall("/api/adjustments/restore", { index }).then(again, again);
    };
    const shown = h(
      "span",
      { class: exists || name ? "nm" : "nm empty" },
      name || (exists ? label : "Empty"),
    );
    const row = h("label", { class: active ? "row on" : "row" }, radio, shown);
    // The name is changed in place, like the network name
    const rename = (event) => {
      event.preventDefault();
      const input = h("input", {
        type: "text",
        value: name,
        placeholder: `Name profile ${index + 1}`,
        maxLength: 16,
        "aria-label": `Name of profile ${index + 1}`,
      });
      const save = () =>
        input.value === name
          ? again()
          : adminCall("/api/adjustments/name", {
              index,
              name: input.value,
            }).then(again, again);
      input.onkeydown = (press) => {
        if (press.key === "Enter") input.blur();
        if (press.key === "Escape") again();
      };
      input.onblur = save;
      input.onclick = (click) => click.preventDefault();
      row.replaceChildren(radio, input);
      input.focus();
    };
    // an empty profile can be named too, before anything is captured into it
    row.append(
      h(
        "button",
        {
          class: "pen",
          "aria-label": `Rename ${label}`,
          title: "Rename",
          onclick: rename,
        },
        icon(
          "M3 17.25V21h3.750L17.810 9.940l-3.750-3.750zM20.710 7.040a1 1 0 0 0 0-1.410l-2.340-2.340a1 1 0 0 0-1.410 0l-1.830 1.830 3.750 3.750z",
        ),
      ),
    );
    if (active) row.append(h("span", { class: "inuse" }, "In use"));
    else if (name && !exists)
      row.append(h("small", { class: "muted" }, "Empty"));
    row.append(
      h("span", { class: "spacer" }),
      h(
        "button",
        {
          class: "link",
          "aria-label": `Capture the current adjustments as ${label}`,
          onclick: (event) => (event.preventDefault(), capture()),
        },
        "Capture",
      ),
    );
    list.append(row);
  });
  body.replaceChildren(list);
}
