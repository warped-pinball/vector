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
    const line = `${Low.toLocaleString()} to ${High.toLocaleString()}`;
    return {
      row: setting(label, line, input),
      input,
      value: () => input.valueAsNumber,
    };
  }
  if (type === "listselect" && Array.isArray(option.List)) {
    const input = h(
      "select",
      { "aria-label": label },
      option.List.map((name) =>
        h("option", { value: name, selected: name === current }, name),
      ),
    );
    return { row: setting(label, "", input), input, value: () => input.value };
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

  // what the board was last told to play, whether or not it has started
  const chosen = () => active.Next || active;
  const nameOf = (id) =>
    spaced((formats.find(([, format]) => format.Id === id) || ["Standard"])[0]);

  const status = h("p", { role: "status" });
  const select = h(
    "select",
    { "aria-label": "Format" },
    formats.map(([key, format]) =>
      h("option", { value: format.Id }, spaced(key)),
    ),
  );
  const about = h("p", { class: "muted" });
  const settings = h("div");
  const use = h("button", { class: "primary" });
  let controls = []; // of the picked format, as [option key, control]

  // the button only has something to do once a choice differs from the board's
  const compare = () => {
    const { Id, Options = {} } = chosen();
    use.disabled =
      Number(select.value) === Id &&
      controls.every(
        ([key, { value }]) => value() === (Options[key] || {}).Value,
      );
  };
  const show = () => {
    status.replaceChildren(
      "Currently on ",
      h("b", null, nameOf(active.Id)),
      ".",
    );
    if (active.Next && active.Next.Id === active.Id)
      status.append(" Your new settings apply when the next game starts.");
    else if (active.Next)
      status.append(
        " Switches to ",
        h("b", null, nameOf(active.Next.Id)),
        " when the next game starts.",
      );
    compare();
    clearTimeout(page.timer);
    if (active.Next && !page.gone) page.timer = setTimeout(check, CHECK_MS);
  };
  const check = async () => {
    try {
      active = await get("/api/formats/active");
    } catch (error) {
      console.warn(error); // the next check may get through
    }
    show();
  };

  const pick = () => {
    const [key, format] = formats.find(
      ([, { Id }]) => Id === Number(select.value),
    );
    const now = (chosen().Id === format.Id && chosen().Options) || {};
    controls = [];
    settings.replaceChildren();
    for (const [id, option] of Object.entries(format.Options || {})) {
      const control = optionControl(id, option, (now[id] || option).Value);
      if (!control) continue;
      settings.append(control.row);
      if (control.input) controls.push([id, control]);
    }
    about.textContent = format.Description || "";
    use.textContent = `Activate ${spaced(key)}`;
    compare();
  };
  select.onchange = pick;
  settings.oninput = compare;

  use.onclick = async () => {
    // the browser says what is wrong with a value
    if (!controls.every(([, { input }]) => input.reportValidity())) return;
    use.disabled = true;
    try {
      await adminCall("/api/formats/set", {
        format_id: Number(select.value),
        Options: Object.fromEntries(
          controls.map(([key, { value }]) => [key, { Value: value() }]),
        ),
      });
      await check();
    } catch (error) {
      compare(); // adminCall has said what went wrong
    }
  };

  if (formats.some(([, format]) => format.Id === chosen().Id))
    select.value = chosen().Id;
  pick();
  show();
  body.replaceChildren(
    h("div", { class: "formats" }, status, select, about, settings, use),
  );
}
