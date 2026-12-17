import { adminCall, get, request } from "../api.js";
import { board } from "../board.js";
import { features } from "../system.js";
import { h, saveFile, setting, toast } from "../ui.js";

const today = () => new Date().toISOString().split("T")[0];

export default {
  id: "diagnostics",
  title: "Diagnostics",
  render(pane) {
    if (features.switchDiagnostics) {
      const grid = h("div", {
        class: "switches",
        role: "grid",
        "aria-label": "Switch matrix",
      });
      const tip = h("div", { class: "tip hide", role: "status" });
      const worst = h("div", { class: "worst" });
      const box = h("div", { class: "swbox" }, grid, tip);
      const play = h("div"); // ball searches per game, on titles that have it
      const load = () => {
        ballSearch(play).catch(() => play.replaceChildren());
        return switches(box, grid, tip, worst).catch(() => {
          grid.textContent = "The switch report could not be loaded.";
          worst.replaceChildren();
        });
      };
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
          "A health check from play: the fuller and greener a switch, the more lately it has closed. Yellow has not for a while, red not for a long time. Pick a switch for its name.",
        ),
        h("div", { class: "swrow" }, h("div", { class: "scroll" }, box), worst),
        play,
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

// Ball searches per game, a running average the board keeps over about
// its last 100 games. Null on a title whose config has no way to see a
// search, and then it is left out.
async function ballSearch(play) {
  const report = await get("/api/ball_search");
  if (report.per_game == null) return play.replaceChildren();
  const average = h("b", null, report.per_game.toFixed(2));
  const reset = async () => {
    await adminCall(
      "/api/ball_search/reset",
      {},
      "The average could not be reset.",
    );
    average.textContent = "0.00";
  };
  play.replaceChildren(
    setting(
      "Ball searches per game",
      "How often the game has to look for a missing ball, averaged over its latest games",
      h(
        "div",
        { class: "inline" },
        average,
        h(
          "button",
          {
            "aria-label": "Reset the ball search average",
            onclick: () => reset().catch(() => {}),
          },
          "Reset",
        ),
      ),
    ),
  );
}

const STATES = {
  green: "Working",
  yellow: "Not hit for a while",
  red: "Not hit for a long time",
};
const WORST = 5; // how many switches the list beside the matrix names

async function switches(box, grid, tip, worst) {
  grid.textContent = "Loading…";
  tip.classList.add("hide");
  worst.replaceChildren();
  const report = await get("/api/diagnostics/switches");
  const list = (Array.isArray(report) ? report : report.switches || []).filter(
    (s) => s && s.row != null && s.col != null,
  );
  const rows = Math.max(0, ...list.map((s) => s.row));
  const cols = Math.max(0, ...list.map((s) => s.col));
  if (!rows || !cols) {
    grid.textContent =
      "Switch diagnostics are not supported for this game yet.";
    return;
  }
  const at = new Map(list.map((s) => [`${s.row}-${s.col}`, s]));
  const known = []; // { number, label, value, state, cell, line }
  // One switch is picked at a time: its cell and its line in the list are
  // marked, and a note at the cell says which switch it is.
  const pick = (sw) => {
    for (const other of known) {
      other.cell.classList.toggle("sel", other === sw);
      if (other.line) other.line.classList.toggle("sel", other === sw);
    }
    tip.replaceChildren(
      h("b", null, `${sw.number} ${sw.label || "Switch"}`),
      `${STATES[sw.state]} \u00b7 ${sw.value}%`,
    );
    tip.classList.remove("hide");
    const below = sw.cell.offsetTop < tip.offsetHeight + 12;
    tip.classList.toggle("below", below);
    tip.style.top = `${
      below
        ? sw.cell.offsetTop + sw.cell.offsetHeight + 10
        : sw.cell.offsetTop - tip.offsetHeight - 10
    }px`;
    const middle = sw.cell.offsetLeft + sw.cell.offsetWidth / 2;
    const left = Math.max(
      0,
      Math.min(middle - tip.offsetWidth / 2, box.offsetWidth - tip.offsetWidth),
    );
    tip.style.left = `${left}px`;
    tip.style.setProperty("--at", `${middle - left}px`);
  };
  grid.replaceChildren();
  grid.style.gridTemplateColumns = `auto repeat(${cols}, minmax(0, 2.4rem))`;
  grid.append(h("span"));
  for (let col = 1; col <= cols; col++)
    grid.append(h("span", { class: "hd" }, col));
  for (let row = 1; row <= rows; row++) {
    grid.append(h("span", { class: "hd" }, row));
    for (let col = 1; col <= cols; col++) {
      const found = at.get(`${row}-${col}`);
      if (!found || found.val == null) {
        grid.append(h("span", { class: "sw none" }));
        continue;
      }
      const value = Number(found.val);
      const sw = {
        number: `${col}${row}`,
        label: found.label,
        value,
        state: value === 0 ? "red" : value < 50 ? "yellow" : "green",
      };
      sw.cell = h(
        "button",
        {
          class: `sw ${sw.state}`,
          "aria-label": `Switch ${sw.number}${
            sw.label ? `, ${sw.label}` : ""
          }. ${STATES[sw.state]}, ${value}%.`,
          onclick: () => pick(sw),
        },
        sw.number,
      );
      sw.cell.style.setProperty("--fill", `${Math.max(value, 8)}%`);
      known.push(sw);
      grid.append(sw.cell);
    }
  }
  const poor = known
    .filter((sw) => sw.state !== "green")
    .sort((a, b) => a.value - b.value)
    .slice(0, WORST);
  for (const sw of poor)
    sw.line = h(
      "button",
      { class: sw.state, onclick: () => pick(sw) },
      h("i"),
      h("b", null, sw.number),
      h("span", null, sw.label || "Switch"),
      h("small", null, `${sw.value}%`),
    );
  worst.replaceChildren(
    h("h3", null, poor.length ? "Least healthy" : "All healthy"),
    ...(poor.length
      ? poor.map((sw) => sw.line)
      : [h("p", { class: "muted" }, "Every switch has closed lately.")]),
  );
}
