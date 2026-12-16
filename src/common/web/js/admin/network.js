import { adminCall, get } from "../api.js";
import { features } from "../system.js";
import { filled, h, icon, setting, toggle } from "../ui.js";
import { webhook } from "./webhook.js";

export default {
  id: "network",
  title: "Network",
  render(pane) {
    const body = h("div");
    pane.append(body, ...webhook());
    filled(body, load);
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
  const name = await get("/api/settings/get_network_name");
  const nameCell = h("dd");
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
      h("dt", null, "Network name"),
      nameCell,
    ),
  );

  // The name is changed where it is shown. A new one is used from the next
  // restart, so until then the board still goes by the old one.
  const current = wifi.hostname || name.current || "Unknown";
  let saved = name.name || "";
  function shown() {
    const next = saved || name.default || "";
    nameCell.replaceChildren(
      h(
        "span",
        { class: "inline name" },
        current,
        h(
          "button",
          {
            class: "pen",
            "aria-label": "Change the network name",
            title: "Change the network name",
            onclick: editing,
          },
          icon(
            "M3 17.25V21h3.750L17.810 9.940l-3.750-3.750zM20.710 7.040a1 1 0 0 0 0-1.410l-2.340-2.340a1 1 0 0 0-1.410 0l-1.830 1.830 3.750 3.750z",
          ),
        ),
      ),
    );
    if (next && next.toUpperCase() !== current.toUpperCase())
      nameCell.append(
        h(
          "small",
          { class: "hint", role: "status" },
          `${next} from the next restart`,
        ),
      );
  }
  function editing() {
    const input = h("input", {
      type: "text",
      maxLength: 18,
      value: saved,
      placeholder: name.default || "Automatic",
      "aria-label": "Network name",
    });
    const save = async () => {
      try {
        const answer = await (
          await adminCall(
            "/api/settings/set_network_name",
            { name: input.value },
            "That name could not be saved.",
          )
        ).json();
        saved = answer.name || "";
        shown();
      } catch (error) {}
    };
    input.onkeydown = (event) => {
      if (event.key === "Enter") save();
      if (event.key === "Escape") shown();
    };
    nameCell.replaceChildren(
      h(
        "span",
        { class: "inline name" },
        input,
        h("button", { class: "primary", onclick: save }, "Save"),
        h("button", { onclick: shown }, "Cancel"),
      ),
      h(
        "small",
        { class: "hint" },
        "What your router calls this board. Letters, digits and hyphens, up to 18. Leave it blank for the automatic name.",
      ),
    );
    input.focus();
  }
  shown();

  if (!features.showIp) return;
  const show = await get("/api/settings/get_show_ip");
  body.append(
    setting(
      "Show address on the machine",
      "Adds this board's address to the custom message in attract mode",
      toggle("Show address on the machine", show.show_ip, (on) =>
        adminCall("/api/settings/set_show_ip", { show_ip: on ? 1 : 0 }),
      ),
      "If the address changes and this is off, setup (AP mode) shows the last one.",
    ),
  );
}
