// Small DOM helpers shared by every page.

// h("button", { class: "primary", onclick: save }, "Save")
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key in el) el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c != null && c !== false));
  return el;
}

export function icon(path) {
  const t = document.createElement("template");
  t.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
  return t.content.firstChild;
}

// A password field with a button that shows what was typed.
export function passwordField(props) {
  const input = h("input", { type: "password", ...props });
  const eye = h(
    "button",
    { type: "button", "aria-label": "Show password", "aria-pressed": "false" },
    icon(
      "M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
    ),
  );
  eye.onclick = () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    eye.setAttribute("aria-pressed", show);
    eye.setAttribute("aria-label", show ? "Hide password" : "Show password");
  };
  return { input, field: h("div", { class: "pw" }, input, eye) };
}

export const formatScore = (score) => {
  const n = parseInt(score, 10);
  return isNaN(n) ? String(score ?? "") : n.toLocaleString();
};

export function toast(message, bad = false) {
  const el = h(
    "div",
    { class: bad ? "toast bad" : "toast", role: "status" },
    message,
  );
  document.body.append(el);
  setTimeout(() => el.remove(), 4000);
}

// A modal dialog. `actions` are buttons; each `run` may return false to keep
// the dialog open (a failed save, say). Resolves with what `run` returned,
// or null when the dialog was dismissed.
export function openDialog({ title, body, actions = [], cancel = "Cancel" }) {
  return new Promise((resolve) => {
    let result = null;
    const footer = h("footer", null);
    const dialog = h(
      "dialog",
      { class: "dialog" },
      h("h2", null, title),
      body,
      footer,
    );
    if (cancel)
      footer.append(h("button", { onclick: () => dialog.close() }, cancel));
    for (const action of actions) {
      const button = h(
        "button",
        { class: action.danger ? "danger" : "primary" },
        action.label,
      );
      button.onclick = async () => {
        button.disabled = true;
        try {
          const value = await action.run();
          if (value === false) return;
          result = value === undefined ? true : value;
          dialog.close();
        } finally {
          button.disabled = false;
        }
      };
      footer.append(button);
    }
    dialog.addEventListener("close", () => {
      dialog.remove();
      resolve(result);
    });
    // Enter in a field is the last action, not the form's own submit
    dialog.addEventListener("submit", (event) => event.preventDefault());
    dialog.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.target.tagName !== "INPUT") return;
      event.preventDefault();
      if (actions.length) footer.lastChild.click();
    });
    // a tap on the backdrop closes it
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog && cancel) dialog.close();
    });
    document.body.append(dialog);
    dialog.showModal();
  });
}

export function confirmAction(
  title,
  detail,
  label = "Confirm",
  danger = false,
) {
  return openDialog({
    title,
    body: detail && h("p", { class: "muted" }, detail),
    actions: [{ label, danger, run: () => true }],
  });
}

// One setting: name and a short line on the left, its control on the right.
// `help` is the longer text behind the info button.
export function setting(label, line, control, help) {
  const text = h("div", null, h("b", null, label));
  if (help) {
    const more = h("p", { class: "help hide" }, help);
    const info = h(
      "button",
      {
        class: "info",
        "aria-label": `More about ${label}`,
        "aria-expanded": "false",
      },
      "i",
    );
    info.onclick = () => {
      const open = more.classList.toggle("hide") === false;
      info.setAttribute("aria-expanded", open);
    };
    text.append(info, line && h("small", null, line), more);
  } else if (line) {
    text.append(h("small", null, line));
  }
  return h("div", { class: "set" }, text, control);
}

// Fills `body` with `load(body)`. If that fails the part says so and offers
// another try, where it would otherwise be left blank.
export function filled(body, load) {
  load(body).catch((error) => {
    console.warn(error);
    body.replaceChildren(
      h(
        "p",
        { class: "muted" },
        "This part could not be loaded. ",
        h(
          "button",
          {
            class: "link",
            onclick: () => (body.replaceChildren(), filled(body, load)),
          },
          "Try again",
        ),
      ),
    );
  });
}

// An on/off switch. `save(on)` is awaited; the switch goes back if it fails.
export function toggle(label, checked, save) {
  const input = h("input", {
    type: "checkbox",
    class: "switch",
    role: "switch",
    checked,
    "aria-label": label,
  });
  input.onchange = async () => {
    input.disabled = true;
    try {
      await save(input.checked);
    } catch (error) {
      input.checked = !input.checked;
    }
    input.disabled = false;
  };
  return input;
}

// Minus, value, plus. `change(value)` is called with the new value.
export function stepper(label, value, { min, max, suffix = "" }, change) {
  const shown = h("span", { "aria-live": "polite" });
  const show = () => (shown.textContent = value + suffix);
  const step = (by) => () => {
    const next = Math.min(max, Math.max(min, value + by));
    if (next === value) return;
    value = next;
    show();
    change(value);
  };
  show();
  const el = h(
    "div",
    { class: "stepper", role: "group", "aria-label": label },
    h(
      "button",
      { type: "button", "aria-label": `Lower ${label}`, onclick: step(-1) },
      "−",
    ),
    shown,
    h(
      "button",
      { type: "button", "aria-label": `Raise ${label}`, onclick: step(1) },
      "+",
    ),
  );
  el.set = (v) => {
    value = v;
    show();
  };
  return el;
}

// A row of buttons where one is selected.
// A highlight that slides to whichever child of `container` is current.
// Returns move(child); the container must be position: relative.
export function glider(container, extraClass = "") {
  const mark = h("span", {
    class: `glider ${extraClass}`,
    "aria-hidden": "true",
  });
  container.prepend(mark);
  let target = null;
  let placed = false;
  const place = () => {
    // not laid out (hidden, or not on the page yet): nothing to point at
    if (!target || !target.offsetParent) return (mark.style.opacity = 0);
    if (!placed) mark.style.transition = "none"; // appear in place, then slide
    mark.style.opacity = 1;
    mark.style.width = `${target.offsetWidth}px`;
    mark.style.height = `${target.offsetHeight}px`;
    mark.style.transform = `translate(${target.offsetLeft}px, ${target.offsetTop}px)`;
    if (!placed) {
      mark.offsetWidth; // apply without the transition
      mark.style.transition = "";
      placed = true;
    }
  };
  new ResizeObserver(place).observe(container);
  return (child) => {
    target = child;
    place();
  };
}

export function segmented(options, value, choose, extraClass = "") {
  const el = h("div", { class: `seg ${extraClass}`, role: "group" });
  const mark = glider(el);
  const select = (v) => {
    value = v;
    for (const button of el.querySelectorAll("button")) {
      const on = button.value === String(v);
      button.setAttribute("aria-pressed", on);
      if (on) mark(button);
    }
  };
  for (const [v, label] of options) {
    el.append(
      h(
        "button",
        {
          type: "button",
          value: String(v),
          onclick: () => (select(v), choose(v)),
        },
        label,
      ),
    );
  }
  select(value);
  el.set = select;
  return el;
}

export function saveFile(name, content, type = "text/plain") {
  const url = URL.createObjectURL(
    content instanceof Blob ? content : new Blob([content], { type }),
  );
  const link = h("a", { href: url, download: name.replace(/ /g, "_") });
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

// Runs `tick` now and then again `ms` after each run has finished, until the
// returned function is called, so runs never overlap or queue up. `ms` can
// be a function, for a wait that depends on what the last run found.
export function poll(tick, ms) {
  let stopped = false;
  let timer;
  const run = async () => {
    try {
      await tick();
    } catch (error) {
      console.warn(error);
    }
    if (!stopped) timer = setTimeout(run, typeof ms === "function" ? ms() : ms);
  };
  run();
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}

// A small thing kept in this browser, such as the initials last claimed
// with. Private browsing, or a page that shows this one in a frame, can be
// refused storage; then it is simply forgotten.
export function recall(key) {
  try {
    return localStorage.getItem(key) || "";
  } catch (error) {
    return "";
  }
}
export function remember(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch (error) {
    // nothing to do
  }
}
export function forget(key) {
  try {
    key ? localStorage.removeItem(key) : localStorage.clear();
  } catch (error) {
    // nothing to do
  }
}
