// EM only: the sensors that watch the score reels.

import { adminCall, get } from "../api.js";
import {
  formatScore,
  h,
  poll,
  segmented,
  setting,
  stepper,
  toast,
} from "../ui.js";

const DECADES = [10000, 1000, 100, 10, 1];
const short = (n) =>
  n >= 1e6 ? `${n / 1e6}M` : n >= 1000 ? `${n / 1000}k` : String(n);

export default {
  id: "sensors",
  title: "Sensors",
  blurb: "Sensitivity, calibration and the timing filter",
  render(pane) {
    const stops = [];
    const body = h("div");
    pane.append(body);
    load(body, stops).catch(console.warn);
    return () => {
      stops.gone = true;
      stops.forEach((stop) => stop());
    };
  },
};

// Saves a moment after the last change, so a run of taps is one request.
function later(save) {
  let timer;
  return () => {
    clearTimeout(timer);
    timer = setTimeout(save, 700);
  };
}

async function load(body, stops) {
  const [config, timing] = [
    await get("/api/em/get_config"),
    await get("/api/em/get_timing_sensitivity"),
  ];
  let sensitivity = (await get("/api/em/get_sensitivity")).sensitivity || 0;
  if (stops.gone) return; // left the page while loading

  //
  // Sensitivity
  //
  let unsaved = false;
  const saveSensitivity = later(() => {
    unsaved = false;
    adminCall(
      "/api/em/set_sensitivity",
      { sensitivity },
      "The sensitivity could not be saved.",
    ).catch(() => {});
  });
  const level = stepper(
    "sensitivity",
    sensitivity,
    { min: -200, max: 0, suffix: "%" },
    (value) => {
      sensitivity = value;
      unsaved = true;
      saveSensitivity();
    },
  );
  // the buttons on the board change it too
  stops.push(
    poll(async () => {
      const now = (await get("/api/em/get_sensitivity")).sensitivity;
      if (!unsaved && now != null && now !== sensitivity)
        level.set((sensitivity = now));
    }, 2000),
  );
  const recalibrate = h("button", null, "Recalibrate");
  recalibrate.onclick = async () => {
    recalibrate.disabled = true;
    recalibrate.textContent = "Calibrating…";
    try {
      await adminCall(
        "/api/em/recalibrate_sensors",
        {},
        "The sensors could not be recalibrated.",
      );
      level.set((sensitivity = 0));
      toast("Sensors recalibrated.");
    } catch (error) {}
    recalibrate.disabled = false;
    recalibrate.textContent = "Recalibrate";
  };
  body.append(
    setting(
      "Sensitivity",
      "All sensors together. The buttons on the board change it too.",
      level,
      "0% is where calibration left it. Lower it if reels are counted that did not move.",
    ),
    setting(
      "Recalibrate",
      "Measures every sensor again and puts sensitivity back to 0%",
      recalibrate,
    ),
  );

  //
  // Timing filter, one player at a time, with that player's live score
  //
  const players = config.hardware_version === "4player" ? 4 : 2;
  const saveTiming = later(() =>
    adminCall(
      "/api/em/set_timing_sensitivity",
      timing,
      "The timing filter could not be saved.",
    ).catch(() => {}),
  );
  const zeros = 10 ** (config.dummy_reels || 0);
  const table = h("table", { class: "timing" });
  const liveLabel = h("b");
  const liveScore = h("b", { class: "big" }, "0");
  let player = 1;

  function showPlayer(n) {
    player = n;
    liveLabel.textContent = `Player ${n} live score`;
    const row = (label, range, key, max) =>
      h(
        "tr",
        null,
        h("th", { scope: "row" }, label, h("small", null, ` ${range}`)),
        timing[key].map((value, i) => {
          const input = h("input", {
            type: "number",
            min: 1,
            max,
            value,
            inputMode: "numeric",
            "aria-label": `${label}, ${short(
              DECADES[i] * zeros,
            )} reel, player ${n}`,
          });
          input.onchange = () => {
            input.value = timing[key][i] = Math.min(
              max,
              Math.max(1, Math.trunc(Number(input.value)) || 1),
            );
            saveTiming();
          };
          return h("td", null, input);
        }),
      );
    table.replaceChildren(
      h(
        "tr",
        null,
        h("th", null, "Reel"),
        DECADES.map((d) => h("th", { scope: "col" }, short(d * zeros))),
      ),
      row("Score", "1 to 10", `p${n}_score`, 10),
      row("Reset", "1 to 15", `p${n}_reset`, 15),
    );
  }

  body.append(
    h("h2", null, "Timing filter"),
    h(
      "p",
      { class: "muted" },
      "If a reel counts twice or misses steps, tune it here. Score is how deep a pulse must be to count. Reset is how long the sensor waits before it can count again. Turn the reel by hand and watch the live score.",
    ),
    segmented(
      Array.from({ length: players }, (_, i) => [i + 1, `Player ${i + 1}`]),
      1,
      showPlayer,
      players === 4 ? "four" : "two",
    ),
    table,
    h(
      "div",
      { class: "livecheck" },
      h("div", null, liveLabel, h("small", null, "Updates as the reels move")),
      liveScore,
    ),
  );
  showPlayer(1);
  stops.push(
    poll(
      async () =>
        (liveScore.textContent = formatScore(
          ((await get("/api/game/status")).Scores || [])[player - 1] || 0,
        )),
      1000,
    ),
  );
}
