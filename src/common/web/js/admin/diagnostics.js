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
      const play = h("div"); // ball search and tilt, on titles that have them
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

const TILT_CHOICES = [
  [0, "Game setting"],
  [1, "1 (sudden death)"],
  [2, "2"],
  [3, "3"],
  [4, "4"],
  [5, "5"],
  [7, "7"],
  [10, "10"],
];

// The ball search count and the tilt warnings control. Each is null on a
// title whose config has no address for it, and then it is left out.
async function ballSearch(play) {
  const report = await get("/api/ball_search");
  const rows = [];
  if (report.searches != null) {
    const count = h("b", null, report.searches);
    const reset = async () => {
      await adminCall(
        "/api/ball_search/reset",
        {},
        "The count could not be reset.",
      );
      count.textContent = "0";
    };
    rows.push(
      setting(
        "Ball searches",
        "Times the game has searched for a missing ball, since the last reset",
        h(
          "div",
          { class: "inline" },
          count,
          h(
            "button",
            {
              "aria-label": "Reset the ball search count",
              onclick: () => reset().catch(() => {}),
            },
            "Reset",
          ),
        ),
      ),
    );
  }
  if (report.tilt_warnings != null) {
    const select = h(
      "select",
      { "aria-label": "Tilt warnings each ball" },
      TILT_CHOICES.map(([value, label]) =>
        h("option", { value }, label),
      ),
    );
    let saved = String(report.tilt_warnings);
    // a value set some other way still shows as itself
    if (!TILT_CHOICES.some(([value]) => String(value) === saved))
      select.append(h("option", { value: saved }, saved));
    select.value = saved;
    select.onchange = async () => {
      select.disabled = true;
      try {
        await adminCall(
          "/api/tilt/warnings",
          { warnings: Number(select.value), every_ball: true },
          "The tilt warnings could not be changed.",
        );
        saved = select.value;
      } catch (error) {
        select.value = saved;
      }
      select.disabled = false;
    };
    rows.push(
      setting(
        "Tilt warnings each ball",
        "Given at the start of every ball, kept across restarts",
        select,
      ),
    );
  }
  play.replaceChildren(
    ...(rows.length ? [h("h2", null, "Ball search and tilt"), ...rows] : []),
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
