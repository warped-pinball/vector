// Scores: the game being played, scores waiting to be claimed, and one
// board at a time (leaderboard, tournament, personal bests with the players).

import { adminCall, get, post } from "../api.js";
import {
  confirmAction,
  formatScore,
  h,
  openDialog,
  poll,
  segmented,
  toast,
} from "../ui.js";

const TABS = [
  ["leaders", "Leaderboard"],
  ["tournament", "Tournament"],
  ["personal", "Personal bests"],
];
const POST_GAME_HOLD_MS = 15000;

export function mount(root, arg) {
  const stops = [];
  const live = liveGame(stops);
  const claim = claimBar(stops);
  const board = scoreBoard(stops, arg === "players" ? "personal" : "leaders");
  root.append(
    h("div", { class: "scorepage" }, h("div", null, live, claim), board),
  );
  return () => stops.forEach((stop) => stop());
}

//
// The game in progress: two by two, the way a machine shows it
//
function liveGame(stops) {
  const status = h("p", { class: "eyebrow" });
  const players = [1, 2, 3, 4].map((n) => ({
    box: h("div", { class: "hide" }),
    score: h("b"),
    value: 0,
    changes: [],
  }));
  players.forEach((p, i) =>
    p.box.append(h("small", null, `Player ${i + 1}`), p.score),
  );
  const section = h(
    "section",
    { class: "livegame hide", "aria-live": "off" },
    status,
    h(
      "div",
      { class: "live" },
      players.map((p) => p.box),
    ),
  );

  let last = null; // the last report of a game in play
  let lastAt = 0;

  function showScore(p, score) {
    const rise = score - p.value;
    if (p.value > 0 && rise > 0) {
      // a jump is sized against this player's recent scoring
      const average = p.changes.length
        ? p.changes.reduce((a, b) => a + b, 0) / p.changes.length
        : rise;
      p.changes.push(rise);
      if (p.changes.length > 10) p.changes.shift();
      if (p.changes.length > 3) {
        const size = rise / (average || 1);
        p.score.style.setProperty(
          "--jump",
          size >= 4 ? 1.5 : size >= 2 ? 1.3 : size >= 1 ? 1.15 : 1.07,
        );
        p.score.classList.remove("jump");
        void p.score.offsetWidth; // restart the animation
        p.score.classList.add("jump");
        if (size >= 4) fireworks(p.score);
      }
    }
    p.value = score;
    p.score.textContent = formatScore(score);
  }

  stops.push(
    poll(async () => {
      const report = await get("/api/game/status");
      const now = Date.now();
      if (report.GameActive) {
        // every score back at zero is a new game, not a moment to hold
        if (
          last &&
          report.Scores.every((s) => !s) &&
          last.Scores.some((s) => s)
        )
          players.forEach((p) => ((p.value = 0), (p.changes = [])));
        last = report;
        lastAt = now;
      }
      // a finished game stays up for a moment so the last score can be read
      const held =
        !report.GameActive && last && now - lastAt < POST_GAME_HOLD_MS;
      const shown = report.GameActive ? report : held ? last : null;
      section.classList.toggle("hide", !shown);
      if (!shown) {
        players.forEach((p) => ((p.value = 0), (p.changes = [])));
        return;
      }
      status.textContent = held
        ? "Game over"
        : shown.BallInPlay > 0
        ? `Game in progress · Ball ${shown.BallInPlay}`
        : "Game in progress";
      const count = Math.max(
        shown.PlayersInGame || 0,
        shown.Scores.reduce((n, s, i) => (s ? i + 1 : n), 1),
      );
      players.forEach((p, i) => {
        p.box.classList.toggle("hide", i >= count);
        p.box.classList.toggle("up", !held && shown.PlayerUp === i + 1);
        showScore(p, shown.Scores[i] || 0);
      });
    }, 1500),
  );
  return section;
}

// A burst of sparks around a score that just made a very big jump.
function fireworks(target) {
  const box = target.getBoundingClientRect();
  for (let i = 0; i < 40; i++) {
    const spark = h("i", { class: "spark" });
    spark.style.left = `${box.left + box.width / 2}px`;
    spark.style.top = `${box.top + box.height / 2}px`;
    document.body.append(spark);
    const angle = Math.random() * 2 * Math.PI;
    const reach = 50 + Math.random() * 90;
    const ms = 900 + Math.random() * 900;
    spark.animate(
      [
        { transform: "translate(0,0)", opacity: 1 },
        {
          transform: `translate(${Math.cos(angle) * reach}px, ${
            Math.sin(angle) * reach + 30
          }px)`,
          opacity: 0,
        },
      ],
      { duration: ms, easing: "cubic-bezier(.2,.8,.2,1)" },
    ).onfinish = () => spark.remove();
  }
}

//
// Claiming a score: one line that opens the list
//
function claimBar(stops) {
  let games = [];
  const text = h("span");
  const bar = h(
    "button",
    { class: "claimbar hide", onclick: () => claimDialog(games).then(refresh) },
    text,
  );

  async function refresh() {
    games = await get("/api/scores/claimable");
    const open = games.flat().filter(([initials]) => initials === "").length;
    bar.classList.toggle("hide", !open);
    text.replaceChildren(
      h(
        "b",
        null,
        open === 1 ? "1 score to claim." : `${open} scores to claim.`,
      ),
      " Just played? Add your initials.",
    );
  }
  stops.push(poll(refresh, 4000));
  return bar;
}

// `games` is newest first; each game lists [initials, score] by player.
async function claimDialog(games) {
  let picked = null; // { score, player_index }
  let submit = null; // the Claim button, once the dialog is up
  const players = await get("/api/players").catch(() => ({}));
  const rows = [];
  const blocks = games.map((game, g) =>
    h(
      "div",
      { class: "game-block" },
      h(
        "p",
        { class: "eyebrow" },
        g === 0
          ? "Last game"
          : g === 1
          ? "The game before"
          : `${g + 1} games ago`,
      ),
      game.map(([initials, score], player) => {
        const taken = initials !== "";
        const row = h(
          taken ? "div" : "button",
          { class: taken ? "pick taken" : "pick", type: "button" },
          h("span", { class: "radio" }),
          taken
            ? `Player ${player + 1} · claimed by ${initials}`
            : `Player ${player + 1}`,
          h("span", { class: "sc" }, formatScore(score)),
        );
        if (!taken) {
          rows.push(row);
          row.onclick = () => choose(row, { score, player_index: player });
          if (!picked) choose(row, { score, player_index: player });
        }
        return row;
      }),
    ),
  );
  function choose(row, value) {
    picked = value;
    rows.forEach((r) => r.classList.toggle("sel", r === row));
    if (submit) submit.textContent = `Claim ${formatScore(value.score)}`;
  }

  const known = h("span", { class: "muted" });
  const input = h("input", {
    type: "text",
    maxLength: 3,
    class: "initials",
    "aria-label": "Your initials",
    autocapitalize: "characters",
    autocomplete: "off",
  });
  input.oninput = () => {
    input.value = input.value.toUpperCase().replace(/[^A-Z]/g, "");
    const match = Object.values(players).find(
      (p) => p.initials.trim() === input.value && input.value,
    );
    known.textContent = match ? match.name : "";
  };
  const done = openDialog({
    title: "Claim a score",
    body: [
      h("small", null, "Pick your score, then enter your initials."),
      blocks,
      h(
        "label",
        { class: "f" },
        "Your initials",
        h(
          "small",
          null,
          "Three letters. Players you have set up are matched to their name.",
        ),
      ),
      h("div", { class: "inline" }, input, known),
    ],
    actions: [
      {
        label: "Claim",
        run: async () => {
          if (!picked || !input.value) {
            input.focus();
            return false;
          }
          try {
            await post("/api/scores/claim", {
              ...picked,
              initials: input.value,
            });
          } catch (error) {
            toast("That score could not be claimed.", true);
            return false;
          }
        },
      },
    ],
  });
  submit = document.querySelector("dialog[open] footer .primary");
  if (picked) submit.textContent = `Claim ${formatScore(picked.score)}`;
  return done;
}

//
// The boards
//
function scoreBoard(stops, tab) {
  let player = null; // personal bests: the player whose scores are showing
  let editing = false;
  let rows = [];
  const head = h("header");
  const table = h("table", { class: "scores" });
  const empty = h("p", { class: "muted empty hide" });
  const tabs = segmented(TABS, tab, (chosen) => {
    tab = chosen;
    player = null;
    editing = false;
    load();
  });
  const section = h(
    "section",
    null,
    tabs,
    h("div", { class: "board" }, head, table, empty),
  );

  const when = (row) => [row.date, row.ago].filter(Boolean).join(" · ");

  async function load() {
    if (editing) return; // a refresh would drop the ticks
    const showing = tab + player;
    let data;
    let people = {};
    if (tab === "leaders") data = await get("/api/leaders");
    else if (tab === "tournament") data = await get("/api/tournament");
    else if (player)
      data = await (await post("/api/player/scores", { id: player.id })).json();
    else
      [people, data] = [
        await get("/api/players"),
        await get("/api/personal/bests"),
      ];
    if (showing !== tab + player || editing) return; // moved on while waiting
    rows = data;
    render(people);
  }

  function render(people) {
    const cells = [];
    let title;
    let actions = [];
    const canEdit =
      rows.length && tab !== "tournament" && (tab === "leaders" || player);
    if (editing) {
      actions = [
        h(
          "button",
          { class: "link", onclick: () => ((editing = false), load()) },
          "Cancel",
        ),
        h(
          "button",
          { class: "link danger", onclick: removeTicked },
          "Delete ticked",
        ),
      ];
    } else if (canEdit) {
      actions = [
        h(
          "button",
          { class: "link", onclick: () => ((editing = true), render()) },
          "Edit",
        ),
      ];
    }
    const rank = (row, i) =>
      editing
        ? h("input", {
            type: "checkbox",
            "aria-label": `Score ${formatScore(row.score)}`,
            "data-row": i,
          })
        : row.rank;

    if (tab === "leaders") {
      title = "Top scores on this machine";
      rows.forEach((row, i) =>
        cells.push([
          ["rk", rank(row, i)],
          ["in", row.initials],
          ["nm", row.full_name],
          ["dt", when(row)],
          ["sc", formatScore(row.score)],
        ]),
      );
      empty.textContent = "No scores yet. Go play a game.";
    } else if (tab === "tournament") {
      title = "Tournament scores, in the order they were played";
      rows.forEach((row) =>
        cells.push([
          ["rk", `Game ${row.game}`],
          ["in", row.initials],
          ["nm", ""],
          ["sc", formatScore(row.score)],
        ]),
      );
      empty.textContent =
        "No tournament scores. Turn on tournament mode in Admin to record them here.";
    } else if (player) {
      title = [
        h(
          "button",
          {
            class: "link",
            onclick: () => ((player = null), (editing = false), load()),
          },
          "‹ All players",
        ),
        ` · ${player.name || player.initials}`,
      ];
      rows.forEach((row, i) =>
        cells.push([
          ["rk", rank(row, i)],
          ["in", row.initials],
          ["nm", ""],
          ["dt", when(row)],
          ["sc", formatScore(row.score)],
        ]),
      );
      empty.textContent = "No scores yet for this player.";
    } else {
      title = "Each player's best score";
      actions = [
        h(
          "button",
          { class: "link", onclick: () => editPlayer(null, people).then(load) },
          "Add player",
        ),
      ];
      // players with a score, best first, then the ones still to play
      const best = new Map(rows.map((row) => [row.player_id, row]));
      const list = Object.entries(people)
        .map(([id, p]) => ({
          id: Number(id),
          initials: p.initials.trim(),
          name: p.name.trim(),
          best: best.get(Number(id)),
        }))
        .sort(
          (a, b) =>
            (b.best ? b.best.score : 0) - (a.best ? a.best.score : 0) ||
            a.name.localeCompare(b.name),
        );
      list.forEach((p, i) => {
        const open = () => ((player = p), load());
        cells.push([
          ["rk", p.best ? i + 1 : ""],
          [
            "in",
            h(
              "button",
              { class: "link plain", onclick: open },
              p.initials || "—",
            ),
          ],
          ["nm", p.name],
          ["dt", p.best ? when(p.best) : ""],
          [
            "sc",
            p.best
              ? formatScore(p.best.score)
              : h("small", null, "no scores yet"),
          ],
          [
            "ed",
            h(
              "button",
              {
                class: "link",
                "aria-label": `Edit ${p.name || p.initials}`,
                onclick: () => editPlayer(p, people).then(load),
              },
              "Edit",
            ),
          ],
        ]);
      });
      empty.textContent =
        "No players yet. Add one so initials on a score show a name and keep personal bests.";
    }

    head.replaceChildren(
      h("span", null, title),
      h("span", { class: "actions" }, actions),
    );
    table.className =
      tab === "leaders" || (tab === "personal" && !player)
        ? "scores podium"
        : "scores";
    table.replaceChildren(
      ...cells.map((row) =>
        h(
          "tr",
          null,
          row.map(([cls, content]) => h("td", { class: cls }, content)),
        ),
      ),
    );
    empty.classList.toggle("hide", cells.length > 0);
  }

  async function removeTicked() {
    const ticked = [...table.querySelectorAll("input:checked")].map(
      (box) => rows[box.dataset.row],
    );
    if (!ticked.length) return;
    const sure = await confirmAction(
      `Delete ${
        ticked.length === 1 ? "this score" : `these ${ticked.length} scores`
      }?`,
      "This cannot be undone.",
      "Delete",
      true,
    );
    if (!sure) return;
    await adminCall("/api/score/delete", {
      list: tab === "leaders" ? "leaders" : "individual",
      delete: ticked.map((row) => ({
        initials: row.initials,
        score: row.score,
      })),
    }).catch(() => {});
    editing = false;
    load();
  }

  stops.push(poll(load, 5000));
  return section;
}

// Add or change a player. `current` is null for a new one.
function editPlayer(current, people) {
  const initials = h("input", {
    type: "text",
    maxLength: 3,
    class: "initials",
    value: current ? current.initials : "",
    "aria-label": "Initials",
    autocapitalize: "characters",
  });
  initials.oninput = () =>
    (initials.value = initials.value.toUpperCase().replace(/[^A-Z]/g, ""));
  const name = h("input", {
    type: "text",
    maxLength: 16,
    value: current ? current.name : "",
    "aria-label": "Name",
  });
  const save = (id, a, b) =>
    adminCall("/api/player/update", { id, initials: a, full_name: b }).then(
      () => true,
      () => false,
    );
  const actions = [
    {
      label: "Save",
      run: () => {
        if (!initials.value) {
          initials.focus();
          return false;
        }
        let id = current && current.id;
        if (!current) {
          // the first free slot; the board keeps a fixed number of players
          id = 0;
          while (people[id]) id++;
        }
        return save(id, initials.value, name.value);
      },
    },
  ];
  if (current) {
    actions.unshift({
      label: "Delete player",
      danger: true,
      run: async () =>
        (await confirmAction(
          `Delete ${current.name || current.initials}?`,
          "They are removed from this board.",
          "Delete",
          true,
        )) && save(current.id, "", ""),
    });
  }
  return openDialog({
    title: current ? "Edit player" : "Add a player",
    body: [
      h(
        "label",
        { class: "f" },
        "Initials",
        h(
          "small",
          null,
          "The three letters this player enters on the machine.",
        ),
      ),
      initials,
      h(
        "label",
        { class: "f" },
        "Name",
        h("small", null, "Shown next to their scores."),
      ),
      name,
    ],
    actions,
  });
}
