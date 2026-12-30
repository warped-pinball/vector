// Special formats: other ways to play and score the game. Which formats this
// game has, and which settings each one takes, all comes from the board.

import { adminCall, get } from "../api.js";
import { filled, h, setting } from "../ui.js";

const CHECK_MS = 2000; // while a format waits for its turn

export default {
  id: "formats",
  title: "Special formats",
  render(pane) {
    const body = h("div");
    const page = { timer: 0, gone: false };
    pane.append(
      h(
        "p",
        { class: "muted" },
        "Other ways to play this game. A format starts with the next game and stays until you pick another one or the board restarts.",
      ),
      h(
        "p",
        { class: "note" },
        "Special formats don’t record scores on Vector, because its storage space is limited. An ",
        h(
          "a",
          {
            href: "https://warpedpinball.com/origin.html",
            target: "_blank",
            rel: "noopener",
          },
          "Origin",
        ),
        " is required to record their scores.",
      ),
      body,
    );
    filled(body, (el) => load(el, page));
    return () => {
      page.gone = true;
      clearTimeout(page.timer);
    };
  },
};

// "LongestBall" is how the board names it
const spaced = (name) => name.replace(/([a-z])([A-Z])/g, "$1 $2");

// The control for one option a format reports, as { row, value() }, or null
// when there is nothing to show: a fixed one is only worth a line when it
// has text for people.
function optionControl(key, option, current) {
  // configs spell it both ways: Type or type, Fixed or fixed
  const type = String(option.Type || option.type).toLowerCase();
  const label = option.Name || spaced(key);
  if (type === "numberrange" && option.Range) {
    const { Low, High } = option.Range;
    const input = h("input", {
      type: "number",
      min: Low,
      max: High,
      required: true,
      value: current,
      "aria-label": label,
    });
    return {
      row: setting(
        label,
        `${Low.toLocaleString()} to ${High.toLocaleString()}`,
        input,
      ),
      value: () => (input.reportValidity() ? input.valueAsNumber : null),
    };
  }
  if (type === "listselect" && Array.isArray(option.List)) {
    const select = h(
      "select",
      { "aria-label": label },
      option.List.map((name) =>
        h("option", { value: name, selected: name === current }, name),
      ),
    );
    return { row: setting(label, "", select), value: () => select.value };
  }
  if (option.Text)
    return { row: setting(spaced(key), "", h("span", null, option.Text)) };
  return null;
}

async function load(body, page) {
  const formats = Object.entries(await get("/api/formats/available")).sort(
    ([, a], [, b]) => a.Id - b.Id,
  );
  let active = await get("/api/formats/active");
  if (formats.length < 2) {
    body.replaceChildren(
      h("p", { class: "muted" }, "This game has no special formats yet."),
    );
    return;
  }

  const list = h("div", { class: "profiles formats", role: "radiogroup" });
  const use = h("button", { class: "primary" });
  const rows = [];
  let picked;

  // says which format is in use and which one waits for the game to end
  const mark = () => {
    for (const { format, row, tag } of rows) {
      const on = format.Id === active.Id;
      row.classList.toggle("on", on);
      tag.textContent =
        active.Next && active.Next.Id === format.Id
          ? "Up next"
          : on
            ? "In use"
            : "";
    }
    clearTimeout(page.timer);
    if (active.Next && !page.gone) page.timer = setTimeout(check, CHECK_MS);
  };
  const check = async () => {
    try {
      active = await get("/api/formats/active");
    } catch (error) {
      console.warn(error); // the next check may get through
    }
    mark();
  };

  const pick = (entry) => {
    picked = entry;
    entry.radio.checked = true;
    for (const { settings } of rows)
      settings.classList.toggle("hide", settings !== entry.settings);
    use.textContent = `Use ${entry.name}`;
  };

  const chosen = active.Next || active;
  for (const [key, format] of formats) {
    const name = spaced(key);
    const radio = h("input", { type: "radio", name: "format" });
    const tag = h("span", { class: "inuse" });
    const row = h(
      "label",
      { class: "row" },
      radio,
      h(
        "span",
        null,
        h("span", { class: "nm" }, name),
        h("small", { class: "muted" }, format.Description || ""),
      ),
      h("span", { class: "spacer" }),
      tag,
    );
    const now = (chosen.Id === format.Id && chosen.Options) || {};
    const controls = Object.entries(format.Options || {})
      .map(([id, option]) => [
        id,
        optionControl(id, option, (now[id] || option).Value),
      ])
      .filter(([, control]) => control);
    const settings = h(
      "div",
      { class: "hide" },
      controls.map(([, control]) => control.row),
    );
    const entry = { format, name, radio, row, tag, settings, controls };
    radio.onchange = () => pick(entry);
    rows.push(entry);
    list.append(row, settings);
  }

  use.onclick = async () => {
    const options = {};
    for (const [id, control] of picked.controls) {
      if (!control.value) continue;
      const value = control.value();
      if (value === null) return; // the browser says what is wrong with it
      options[id] = { Value: value };
    }
    use.disabled = true;
    try {
      await adminCall("/api/formats/set", {
        format_id: picked.format.Id,
        Options: options,
      });
      await check();
    } catch (error) {
      // adminCall has said so
    }
    use.disabled = false;
  };

  pick(rows.find(({ format }) => format.Id === chosen.Id) || rows[0]);
  mark();
  body.replaceChildren(list, use);
}
