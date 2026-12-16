// Players: the people whose initials show a name on the boards and who get
// personal bests.

import { adminCall, get } from "../api.js";
import { confirmAction, h, openDialog } from "../ui.js";

export function mount(root) {
  const table = h("table", { class: "scores" });
  const empty = h(
    "p",
    { class: "muted empty hide" },
    "No players yet. Add one and their initials on a score show their name.",
  );
  let people = {};

  async function load() {
    people = await get("/api/players");
    const list = Object.entries(people)
      .map(([id, p]) => ({
        id: Number(id),
        initials: p.initials.trim(),
        name: p.name.trim(),
      }))
      .sort((a, b) =>
        (a.name || a.initials).localeCompare(b.name || b.initials),
      );
    table.replaceChildren(
      ...list.map((p) =>
        h(
          "tr",
          null,
          h("td", { class: "in" }, p.initials || "\u2014"),
          h("td", { class: "nm" }, p.name),
          h(
            "td",
            { class: "ed" },
            h(
              "button",
              {
                class: "link",
                "aria-label": `Edit ${p.name || p.initials}`,
                onclick: () => editPlayer(p, people).then(load),
              },
              "Edit",
            ),
          ),
        ),
      ),
    );
    empty.classList.toggle("hide", list.length > 0);
  }

  root.append(
    h(
      "div",
      { class: "narrow" },
      h("h1", null, "Players"),
      h(
        "p",
        { class: "muted" },
        "A score entered with a player's initials shows their name and counts toward their personal best.",
      ),
      h(
        "div",
        { class: "board" },
        h(
          "header",
          null,
          h("span", null, "Players on this machine"),
          h(
            "span",
            { class: "actions" },
            h(
              "button",
              {
                class: "link",
                onclick: () => editPlayer(null, people).then(load),
              },
              "Add player",
            ),
          ),
        ),
        table,
        empty,
      ),
    ),
  );
  load().catch(() => (empty.textContent = "The players could not be loaded."));
}

// Add or change a player. `current` is null for a new one.
function editPlayer(current, people) {
  const initials = h("input", {
    type: "text",
    maxLength: 3,
    class: "initials",
    value: current ? current.initials : "",
    "aria-label": "Initials",
    autocapitalize: "characters",
  });
  initials.oninput = () =>
    (initials.value = initials.value.toUpperCase().replace(/[^A-Z]/g, ""));
  const name = h("input", {
    type: "text",
    maxLength: 16,
    value: current ? current.name : "",
    "aria-label": "Name",
  });
  const save = (id, a, b) =>
    adminCall("/api/player/update", { id, initials: a, full_name: b }).then(
      () => true,
      () => false,
    );
  const actions = [
    {
      label: "Save",
      run: () => {
        if (!initials.value) {
          initials.focus();
          return false;
        }
        let id = current && current.id;
        if (!current) {
          // the first free slot; the board keeps a fixed number of players
          id = 0;
          while (people[id]) id++;
        }
        return save(id, initials.value, name.value);
      },
    },
  ];
  if (current) {
    actions.unshift({
      label: "Delete player",
      danger: true,
      run: async () =>
        (await confirmAction(
          `Delete ${current.name || current.initials}?`,
          "They are removed from this board.",
          "Delete",
          true,
        )) && save(current.id, "", ""),
    });
  }
  return openDialog({
    title: current ? "Edit player" : "Add a player",
    body: [
      h(
        "label",
        { class: "f" },
        "Initials",
        h(
          "small",
          null,
          "The three letters this player enters on the machine.",
        ),
      ),
      initials,
      h(
        "label",
        { class: "f" },
        "Name",
        h("small", null, "Shown next to their scores."),
      ),
      name,
    ],
    actions,
  });
}
