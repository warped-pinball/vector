// Setup, shown while the board is its own WiFi network (AP mode): which
// WiFi to join, which game it is in, and the admin password.

import { get, post } from "../api.js";
import { h } from "../ui.js";

function bars(rssi) {
  const strength = rssi >= -60 ? 4 : rssi >= -70 ? 3 : rssi >= -80 ? 2 : 1;
  return h(
    "span",
    { class: "bars", title: `${rssi} dBm` },
    [1, 2, 3, 4].map((n) => h("i", { class: n > strength ? "off" : "" })),
  );
}

export function mount(root) {
  let ssid = "";
  const nets = h(
    "div",
    { class: "nets" },
    h("div", { class: "muted" }, "Looking for WiFi networks…"),
  );
  const hidden = h("input", {
    type: "text",
    placeholder: "Network name",
    "aria-label": "Hidden network name",
    class: "hide",
  });
  const wifiPassword = h("input", {
    type: "password",
    "aria-label": "WiFi password",
    autocomplete: "off",
  });
  const game = h(
    "select",
    { "aria-label": "Game" },
    h("option", { value: "" }, "Loading the list of games…"),
  );
  const adminPassword = h("input", {
    type: "password",
    "aria-label": "Admin password",
    autocomplete: "new-password",
  });
  const lastAddress = h("small");
  const reply = h("p", { class: "note hide", role: "status" });
  const saveButton = h("button", { class: "primary", onclick: save }, "Save");

  async function scan() {
    nets.replaceChildren(
      h("div", { class: "muted" }, "Looking for WiFi networks…"),
    );
    let found = [];
    try {
      found = await get("/api/available_ssids", { timeoutMs: 30000 });
    } catch (error) {
      console.warn(error);
    }
    const rows = [];
    const row = (value, label, extra) => {
      const el = h(
        "button",
        { type: "button", class: "net" },
        h("span", { class: "radio" }),
        label,
        extra,
      );
      el.onclick = () => {
        ssid = value;
        rows.forEach((r) => r.classList.toggle("sel", r === el));
        hidden.classList.toggle("hide", value !== null);
        if (value === null) hidden.focus();
      };
      rows.push(el);
      return el;
    };
    nets.replaceChildren(
      ...found.map((net) => {
        const el = row(
          net.ssid,
          net.configured ? `${net.ssid} (current)` : net.ssid,
          bars(net.rssi),
        );
        if (net.configured) el.click();
        return el;
      }),
      row(null, h("span", { class: "muted" }, "A network that is not listed")),
    );
    if (!found.length) rows[0].click();
  }

  async function games() {
    const [list, active] = await Promise.all([
      get("/api/game/configs_list"),
      get("/api/game/active_config"),
    ]);
    const options = Object.entries(list)
      .map(([file, g]) => [file, g.rom ? `${g.name} · ROM ${g.rom}` : g.name])
      .sort((a, b) => a[1].localeCompare(b[1]));
    game.replaceChildren(
      h("option", { value: "" }, "Choose your game"),
      ...options.map(([file, label]) =>
        h(
          "option",
          { value: file, selected: file === active.active_config },
          file === active.active_config ? `${label} (current)` : label,
        ),
      ),
    );
  }

  async function save() {
    const name = ssid === null ? hidden.value.trim() : ssid;
    reply.className = "note";
    if (!name || !game.value) {
      reply.textContent = !name
        ? "Choose a WiFi network first."
        : "Choose your game first.";
      return;
    }
    saveButton.disabled = true;
    saveButton.textContent = "Saving…";
    let saved = true;
    try {
      await post(
        "/api/settings/set_vector_config",
        {
          ssid: name,
          wifi_password: wifiPassword.value,
          vector_password: adminPassword.value,
          game_config_filename: game.value,
        },
        { timeoutMs: 8000 },
      );
    } catch (error) {
      // the board restarts as soon as it has saved, so losing it means it worked
      saved = error.status === undefined;
    }
    saveButton.disabled = false;
    saveButton.textContent = "Save";
    reply.className = saved ? "note good" : "note";
    reply.textContent = saved
      ? "Saved. Vector is restarting. Power the machine off and on, make sure the reset clip is in place, then join your own WiFi again."
      : "That did not save. Try again.";
  }

  root.append(
    h(
      "div",
      { class: "narrow steps" },
      h("h1", null, "Set up your Vector"),
      h(
        "p",
        { class: "muted" },
        "Three steps. When you save, power the machine off and on, and join your own WiFi again.",
      ),
      h("h2", null, "WiFi"),
      h(
        "div",
        { class: "rowhead" },
        h("small", null, "Networks this board can see"),
        h("button", { class: "link", onclick: scan }, "Scan again"),
      ),
      nets,
      hidden,
      h("label", { class: "f" }, "WiFi password"),
      wifiPassword,
      h("h2", null, "Game"),
      h(
        "label",
        { class: "f" },
        "Which game is this board in?",
        h(
          "small",
          null,
          "Pick the exact game and ROM version. If you are not sure, do not guess: ",
          h("a", { href: "https://discord.gg/eCPxrsusCm" }, "ask us"),
          ". We may be able to add a ROM that is not listed.",
        ),
      ),
      game,
      h("h2", null, "Admin password"),
      h(
        "label",
        { class: "f" },
        "Set an admin password",
        h(
          "small",
          null,
          "Asked for before settings change, and used to connect Origin.",
        ),
      ),
      adminPassword,
      reply,
      h("div", { class: "rowhead end" }, lastAddress, saveButton),
    ),
  );

  scan();
  games().catch(console.warn);
  get("/api/last_ip")
    .then(
      ({ ip }) =>
        ip &&
        lastAddress.replaceChildren(
          "Last address: ",
          h("a", { href: `http://${ip}` }, ip),
        ),
    )
    .catch(console.warn);
}
