import { adminCall, get } from "../api.js";
import { features } from "../system.js";
import { h, setting, toggle } from "../ui.js";

export default {
  id: "network",
  title: "Network",
  blurb: "WiFi, signal, and the name this board uses on your network",
  render(pane) {
    const body = h("div");
    pane.append(body);
    load(body).catch(console.warn);
  },
};

async function load(body) {
  const wifi = await get("/api/wifi/status");
  const strength =
    wifi.rssi >= -60 ? 4 : wifi.rssi >= -70 ? 3 : wifi.rssi >= -80 ? 2 : 1;
  const signal =
    wifi.connected && typeof wifi.rssi === "number"
      ? [
          h(
            "span",
            { class: "bars" },
            [1, 2, 3, 4].map((n) =>
              h("i", { class: n > strength ? "off" : "" }),
            ),
          ),
          ["", "Poor", "Fair", "Good", "Excellent"][strength],
          h("small", null, ` ${wifi.rssi} dBm`),
        ]
      : "Unknown";
  body.append(
    h(
      "dl",
      { class: "kv" },
      h("dt", null, "WiFi"),
      h("dd", null, wifi.connected ? wifi.ssid || "Unknown" : "Not connected"),
      h("dt", null, "Signal"),
      h("dd", null, signal),
      h("dt", null, "Address"),
      h("dd", null, location.host),
      h("dt", null, "Name"),
      h("dd", null, wifi.hostname || "Unknown"),
    ),
  );

  const name = await get("/api/settings/get_network_name");
  const input = h("input", {
    type: "text",
    maxLength: 18,
    value: name.name || "",
    placeholder: name.default || "Automatic",
    "aria-label": "Network name",
  });
  const note = h("small", { role: "status" });
  const save = async () => {
    try {
      const saved = await (
        await adminCall(
          "/api/settings/set_network_name",
          { name: input.value },
          "That name could not be saved.",
        )
      ).json();
      input.value = saved.name || "";
      note.textContent = "Saved. It is used from the next restart.";
    } catch (error) {
      note.textContent = "";
    }
  };
  body.append(
    setting(
      "Network name",
      "What your router calls this board",
      null,
      "Routers list the devices on your network by name. This is the name this board gives, so you can tell your games apart there. Letters, digits and hyphens, up to 18. Leave it blank for the automatic name: WP- and a short form of the game's name. A new name is used from the next restart.",
    ),
    h(
      "div",
      { class: "inline" },
      input,
      h("button", { onclick: save }, "Save"),
    ),
    note,
  );

  if (!features.showIp) return;
  const show = await get("/api/settings/get_show_ip");
  body.append(
    setting(
      "Show address on the machine",
      "The display shows this board's address now and then",
      toggle("Show address on the machine", show.show_ip, (on) =>
        adminCall("/api/settings/set_show_ip", { show_ip: on ? 1 : 0 }),
      ),
      "While the game is idle its display shows the board's address about every 30 seconds, so you can type it into a browser. If the address changes and this is off, setup (AP mode) shows the last one.",
    ),
  );
}
