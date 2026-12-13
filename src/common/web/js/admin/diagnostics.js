import { adminCall, get, request } from "../api.js";
import { board } from "../board.js";
import { features } from "../system.js";
import { h, saveFile, setting, toast } from "../ui.js";

const today = () => new Date().toISOString().split("T")[0];

export default {
  id: "diagnostics",
  title: "Diagnostics",
  blurb: "Switch health and files for troubleshooting",
  render(pane) {
    if (features.switchDiagnostics) {
      const grid = h("div", {
        class: "switches",
        role: "grid",
        "aria-label": "Switch matrix",
      });
      const info = h(
        "p",
        { class: "muted", "aria-live": "polite" },
        "Pick a switch to see its details.",
      );
      const load = () =>
        switches(grid, info).catch(
          () => (grid.textContent = "The switch report could not be loaded."),
        );
      pane.append(
        h(
          "div",
          { class: "rowhead" },
          h("h2", null, "Switches"),
          h("button", { class: "link", onclick: load }, "Refresh"),
        ),
        h(
          "p",
          { class: "muted" },
          "Each switch is green, yellow or red by how many balls have been played since it last closed.",
        ),
        h("div", { class: "scroll" }, grid),
        info,
        h("h2", null, "Files"),
      );
      load();
    }

    const logs = async () => {
      try {
        saveFile(
          `${board.name}_log_${today()}.txt`,
          await (
            await adminCall(
              "/api/logs",
              undefined,
              "The log could not be downloaded.",
            )
          ).blob(),
        );
      } catch (error) {}
    };
    pane.append(
      setting(
        "Log",
        "What the board has recorded, for a support request",
        h("button", { onclick: logs }, "Download"),
      ),
    );
    if (features.memorySnapshot) {
      const snapshot = async () => {
        const response = await request("/api/memory-snapshot").catch(
          () => null,
        );
        if (!response || !response.ok)
          return toast("The memory snapshot could not be downloaded.", true);
        saveFile(`${board.name}_memory_${today()}.txt`, await response.text());
      };
      pane.append(
        setting(
          "Memory snapshot",
          "The game's memory as it is right now",
          h("button", { onclick: snapshot }, "Download"),
        ),
      );
    }
  },
};

async function switches(grid, info) {
  grid.textContent = "Loading…";
  const report = await get("/api/diagnostics/switches");
  const list = (Array.isArray(report) ? report : report.switches || []).filter(
    (s) => s && s.row != null && s.col != null,
  );
  const rows = Math.max(0, ...list.map((s) => s.row));
  const cols = Math.max(0, ...list.map((s) => s.col));
  if (!rows || !cols) {
    grid.textContent =
      "Switch diagnostics are not supported for this game yet.";
    info.classList.add("hide");
    return;
  }
  const at = new Map(list.map((s) => [`${s.row}-${s.col}`, s]));
  grid.replaceChildren();
  grid.style.gridTemplateColumns = `auto repeat(${cols}, minmax(0, 2.4rem))`;
  grid.append(h("span"));
  for (let col = 1; col <= cols; col++)
    grid.append(h("span", { class: "hd" }, col));
  for (let row = 1; row <= rows; row++) {
    grid.append(h("span", { class: "hd" }, row));
    for (let col = 1; col <= cols; col++) {
      const sw = at.get(`${row}-${col}`);
      if (!sw || sw.val == null) {
        grid.append(h("span", { class: "sw none" }));
        continue;
      }
      const value = Number(sw.val);
      const state = value === 0 ? "red" : value < 50 ? "yellow" : "green";
      const describe = `Column ${col}, row ${row}${
        sw.label ? `: ${sw.label}` : ""
      }. Value ${value}.`;
      const cell = h(
        "button",
        { class: `sw ${state}`, title: describe, "aria-label": describe },
        `${col}${row}`,
      );
      cell.style.setProperty("--fill", `${value}%`);
      cell.onclick = () => {
        grid.querySelectorAll(".sel").forEach((c) => c.classList.remove("sel"));
        cell.classList.add("sel");
        info.textContent = describe;
      };
      grid.append(cell);
    }
  }
}
