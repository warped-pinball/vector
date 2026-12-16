// Setup, shown while the board is its own WiFi network (AP mode): which
// WiFi to join, which game it is in, and the admin password.

import { get, request } from "../api.js";
import { board } from "../board.js";
import { h, openDialog, passwordField } from "../ui.js";

function bars(rssi) {
  const strength = rssi >= -60 ? 4 : rssi >= -70 ? 3 : rssi >= -80 ? 2 : 1;
  return h(
    "span",
    { class: "bars", title: `${rssi} dBm` },
    [1, 2, 3, 4].map((n) => h("i", { class: n > strength ? "off" : "" })),
  );
}

// Field sizes in the board's configuration record, in bytes
const SSID_MAX = 32;
const WIFI_PASSWORD_MAX = 32;
const ADMIN_PASSWORD_MAX = 16;
const bytes = (text) => new TextEncoder().encode(text).length;

// Why the board last failed to join WiFi, by the code /api/last_ip gives
const JOIN_FAILURES = {
  1: "Bad password",
  2: "Network not found",
  3: "No address from the router",
  4: "Could not connect",
};

export function mount(root) {
  let ssid = ""; // the network picked; null for one that is not listed
  let savedSsid = null; // the network the board is set up for
  let savedGame = null;
  const names = {}; // game file to the name shown
  const nets = h(
    "div",
    { class: "nets" },
    h("div", { class: "muted" }, "Looking for WiFi networks…"),
  );
  const hidden = h("input", {
    type: "text",
    placeholder: "Network name",
    "aria-label": "Hidden network name",
    maxLength: SSID_MAX,
    autocomplete: "off",
    autocapitalize: "off",
    spellcheck: false,
    class: "hide",
  });
  const wifi = passwordField({
    "aria-label": "WiFi password",
    autocomplete: "off",
  });
  const game = h(
    "select",
    { "aria-label": "Game" },
    h("option", { value: "" }, "Loading the list of games…"),
  );
  const admin = passwordField({
    "aria-label": "Admin password",
    autocomplete: "new-password",
  });
  const lastAddress = h("small");
  const reply = h("p", { class: "note hide", role: "status" });
  const saveButton = h("button", { class: "primary", onclick: save }, "Save");

  // SSIDs can begin or end with spaces, so a typed name is kept as typed
  const network = () => (ssid === null ? hidden.value : ssid);
  // The login prompt trims what is typed, so a password saved with spaces at
  // either end could never match.
  const adminPassword = () => admin.input.value.trim();
  // A blank WiFi password keeps the saved one, but only for the same network
  const keepsWifi = () =>
    board.saved.wifi && savedSsid !== null && network() === savedSsid;
  function hints() {
    const keep = "Saved (leave blank to keep)";
    wifi.input.placeholder = keepsWifi() ? keep : "";
    admin.input.placeholder = board.saved.admin ? keep : "";
  }
  hidden.oninput = hints;

  async function scan() {
    const picked = ssid;
    nets.replaceChildren(
      h("div", { class: "muted" }, "Looking for WiFi networks…"),
    );
    let found = [];
    let failed = false;
    try {
      found = await get("/api/available_ssids", { timeoutMs: 30000 });
    } catch (error) {
      console.warn(error);
      failed = true;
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
        hints();
      };
      el.value = value;
      rows.push(el);
      return el;
    };
    const current = found.find((net) => net.configured);
    savedSsid = current ? current.ssid : null;
    // A saved network the scan did not see (hidden, or out of range) goes in
    // the field for a name that is typed.
    const seen = found.filter((net) => !net.hidden);
    nets.replaceChildren(
      ...seen.map((net) =>
        row(
          net.ssid,
          net.configured ? `${net.ssid} (current)` : net.ssid,
          bars(net.rssi),
        ),
      ),
      row(null, h("span", { class: "muted" }, "A network that is not listed")),
    );
    if (failed)
      nets.prepend(
        h(
          "div",
          { class: "muted" },
          "Could not scan for WiFi networks. Scan again to retry.",
        ),
      );
    const other = rows[rows.length - 1];
    const again = picked && rows.find((r) => r.value === picked);
    if (again) again.click();
    else if (current && current.hidden) {
      hidden.value = hidden.value || current.ssid;
      other.click();
    } else if (current) rows.find((r) => r.value === current.ssid).click();
    else if (!seen.length || picked === null) other.click();
    hints();
  }

  async function games() {
    const [list, active] = await Promise.all([
      get("/api/game/configs_list"),
      get("/api/game/active_config"),
    ]);
    savedGame = active.active_config;
    const options = Object.entries(list)
      .map(([file, g]) => [file, g.rom ? `${g.name} · ROM ${g.rom}` : g.name])
      .sort((a, b) => a[1].localeCompare(b[1]));
    options.forEach(([file, label]) => (names[file] = label));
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

  // What has to be fixed before saving, or nothing when the form is complete
  function problem() {
    if (!network())
      return "Choose a WiFi network, or type the name of one that is not listed.";
    if (bytes(network()) > SSID_MAX)
      return `The WiFi network name is too long. Vector supports up to ${SSID_MAX} characters.`;
    if (bytes(wifi.input.value) > WIFI_PASSWORD_MAX)
      return `The WiFi password is too long. Vector supports up to ${WIFI_PASSWORD_MAX} characters.`;
    if (!game.value) return "Choose your game and ROM version.";
    if (!adminPassword() && !board.saved.admin)
      return "Set an admin password to continue.";
    if (bytes(adminPassword()) > ADMIN_PASSWORD_MAX)
      return `The admin password is too long. Use ${ADMIN_PASSWORD_MAX} characters or fewer.`;
    return "";
  }

  // The board answers a save it refuses with a 400 that names the field
  function refusal(text) {
    if (/game config/i.test(text))
      return "The board did not recognize that game. Choose your game and ROM version again.";
    const field = {
      ssid: "WiFi network name",
      wifi_password: "WiFi password",
      vector_password: "admin password",
    }[(/Invalid (\w+)/.exec(text) || [])[1]];
    return field
      ? `The board did not accept the ${field}. Check it and save again.`
      : "That did not save. Try again.";
  }

  // Saving restarts the board, and with it this WiFi network goes away, so
  // what happens next is explained before anything is sent.
  async function save() {
    const fix = problem();
    reply.className = fix ? "note" : "note hide";
    reply.textContent = fix;
    if (fix) return;
    const name = network();
    const changed = (now, before) => (now === before ? "Unchanged" : "Updated");
    const password = (typed, kept) =>
      typed ? "Updated" : kept ? "Unchanged" : "None";
    const line = (label, value, how) => [
      h("dt", null, label),
      h("dd", null, value),
      h("dd", { class: "how" }, how),
    ];
    const go = await openDialog({
      title: "Save and restart?",
      body: [
        h(
          "p",
          { class: "muted" },
          "Your game will restart. Then connect this device to ",
          h("b", null, name),
          " to use Vector.",
        ),
        h(
          "dl",
          { class: "changes" },
          line("Network", name, changed(name, savedSsid)),
          line("WiFi password", "", password(wifi.input.value, keepsWifi())),
          line(
            "Game",
            names[game.value] || game.value,
            changed(game.value, savedGame),
          ),
          line(
            "Admin password",
            "",
            password(adminPassword(), board.saved.admin),
          ),
        ),
      ],
      actions: [{ label: "Save and restart", run: () => true }],
    });
    if (!go) return;

    saveButton.disabled = true;
    saveButton.textContent = "Saving…";
    let failure = "";
    try {
      const response = await request("/api/settings/set_vector_config", {
        data: {
          ssid: name,
          wifi_password: wifi.input.value,
          vector_password: adminPassword(),
          game_config_filename: game.value,
        },
        timeoutMs: 8000,
      });
      if (!response.ok)
        failure = refusal(await response.text().catch(() => ""));
    } catch (error) {
      // the board restarts as soon as it has saved, so losing it means it worked
    }
    saveButton.disabled = false;
    saveButton.textContent = "Save";
    if (failure) {
      reply.className = "note";
      reply.textContent = failure;
      return;
    }
    openDialog({
      title: "Saved",
      body: h(
        "p",
        { class: "muted" },
        "Your game is restarting. Make sure the reset clip is in place, then connect this device to ",
        h("b", null, name),
        " to use Vector.",
      ),
      cancel: null,
    });
  }

  root.append(
    h(
      "div",
      { class: "narrow steps" },
      h("h1", null, "Set up your Vector"),
      h(
        "p",
        { class: "muted" },
        "Three steps. Saving restarts your game; then join your own WiFi again.",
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
      wifi.field,
      h("h2", null, "Game"),
      h(
        "label",
        { class: "f" },
        "Which game is this board in?",
        h(
          "small",
          null,
          "Pick the exact game and ROM version. If you are not sure, do not guess: write to ",
          h(
            "a",
            { href: "mailto:support@warpedpinball.com" },
            "support@warpedpinball.com",
          ),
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
      admin.field,
      reply,
      h("div", { class: "rowhead end" }, lastAddress, saveButton),
    ),
  );
  hints();

  // The quick requests first. The WiFi scan holds up the board's web server
  // for several seconds, and anything asked alongside it waits too.
  Promise.allSettled([
    games().catch(console.warn),
    get("/api/last_ip")
      .then(({ ip, wifi_error: code }) => {
        if (ip)
          lastAddress.append(
            "Last address: ",
            h("a", { href: `http://${ip}` }, ip),
          );
        if (JOIN_FAILURES[code])
          lastAddress.append(
            h("b", { class: "bad" }, ` WiFi failed: ${JOIN_FAILURES[code]}`),
          );
      })
      .catch(console.warn),
  ]).then(scan);
}
