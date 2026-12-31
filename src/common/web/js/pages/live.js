// The game in progress: two by two, the way a machine shows it. Scores
// count up, react to how big a rise is, crackle on a streak, and can be
// drawn as a graph of each player's score over their own playing time.
//
// The game is watched from the moment the page opens and for as long as it
// stays open, whichever part of it is on screen: what the graph has drawn
// of a game is still there after a visit to another page, and a game that
// starts while the admin page is up is on it from its first score. What
// was recorded is also kept in the browser, so a reload picks the same game
// up again.

import { get } from "../api.js";
import { forget, formatScore, h, icon, poll, recall, remember } from "../ui.js";

const POST_GAME_HOLD_MS = 60000; // a finished game stays up this long at most
// The board is asked for scores again a moment after each answer, never
// before it: a slow board is asked less often, and requests cannot pile up.
const CHECK_MS = 500; // the wait after an answer while a game is on
const WAIT_MS = 1500; // and while there is none
const AWAY_MS = 3000; // or none, and the scores are not on screen
const KEEP_EVERY_MS = 5000; // how often the game so far is put in storage
const KEEP_MS = 120000; // and how old it may be when a reload takes it back
const COUNT_MS = 800; // how long a score takes to count up
// a bar on a title's own fields is taken for a clock after this many falls
// in a row, over at least this long
const CLOCK_FALLS = 3;
const CLOCK_RUN_S = 2;
const CLOCK_SNAP = 0.2; // this close to one a second, it counts seconds
const CLOCK_PAUSE_MS = 1500; // no change for this long is a paused clock
const CLOCK_AHEAD_S = 1.5; // how far a clock may run on from the last look
const CLOCK_WAIT_MS = 3000; // a bar that has not moved for this long shows its count
const LOOK_MS = 25000; // a ball search is taken to go on this long after its last round
const RECENT = 32; // rises kept to know what a typical one is
const NICE = 3; // a rise this many times the typical one
const BIG = 10;
const HUGE = 30;
const BIG_SHARE = 0.1; // or a rise adding this much to the player's score
const HUGE_SHARE = 0.25;
const HUGE_REST_MS = 8000; // one huge reaction per player in this time
// A streak is about how often a player scores, the way a reaction is about
// how much: a burst is a run of rises with no rest between them, and it is
// a streak once it has more rises than most of the game's other bursts.
const BURST_REST_MS = 2500; // this long without a rise ends a burst
const BURST_RISES = 4; // rises a burst needs before it can be a streak
const BURSTS = 5; // earlier bursts needed before any can be called a streak
const STREAK_BEATS = [0.6, 0.8, 0.95]; // share of them beaten, for each step
const still = matchMedia("(prefers-reduced-motion: reduce)");
const last = (list) => list[list.length - 1];

let watched; // the one live game, made on first use

export function liveGame() {
  if (watched) return watched;
  const status = h("p", { class: "eyebrow" });
  const players = [1, 2, 3, 4].map((n) => {
    const p = { box: h("div", { class: "hide" }), score: h("b"), hist: [] };
    p.frame = h("span", { class: "frame" }, p.score); // what a streak outlines
    p.box.append(h("small", { class: `p${n}` }, `Player ${n}`), p.frame);
    return p;
  });
  const grid = h(
    "div",
    { class: "live" },
    players.map((p) => p.box),
  );
  const graph = scoreGraph(players, grid);
  // a thin ribbon under the scores while the game hunts for the ball
  const search = h("p", { class: "searching hide" }, "Searching for ball");
  // what only this title has, such as the clock on Safe Cracker
  const modes = h("div", { class: "modes hide" });
  const section = h(
    "section",
    { class: "livegame hide", "aria-live": "off" },
    status,
    grid,
    modes,
    search,
    h("div", { class: "graphbar" }, graph.button),
    graph.chart,
  );

  let recent = []; // the latest rises of this game, every player's
  let bursts = []; // how many rises each finished burst of this game had
  let seen = null; // the last report of a game in play
  let seenAt = 0;
  let asked = 0; // when the scores were last looked at
  let playing = false;
  let crackle = 0;
  let keptAt = 0;
  let turn = ""; // the ball and player of the last look
  let searches = null; // the board's ball search count then
  let hitsLeft = null; // and the tilt bob hits the ball could still take
  let looking = 0; // the game is taken to be searching for the ball until then
  // Extra balls: the game counts down the ones waiting as each goes into
  // play, and keeps the ball number. `n` is how many the player up has
  // started on this ball, so the graph can give each its own stretch.
  let extra = {};
  let balls = 0; // balls in play at the last look

  // The game so far, put in the browser's storage now and then and when the
  // page is left.
  function keep() {
    if (!playing || !seen) return;
    keptAt = Date.now();
    remember(
      "game",
      JSON.stringify({
        at: keptAt,
        game: seen.game_num,
        ball: Number(seen.BallInPlay) || 0,
        recent,
        bursts,
        players: players.map((p) => ({ value: p.value, hist: p.hist })),
      }),
    );
  }
  addEventListener("pagehide", keep);
  // What was kept, if the game on the board now is surely the one it was
  // taken from: kept a moment ago, the same game by the board's count, on
  // the same ball or a later one, and no score lower than it was. Anything
  // else is another game, and the graph starts from here instead of showing
  // one game's start joined to another's end.
  function kept(report) {
    try {
      const was = JSON.parse(recall("game"));
      const same =
        Date.now() - was.at < KEEP_MS &&
        was.game === report.game_num &&
        (Number(report.BallInPlay) || 0) >= was.ball &&
        players.every(
          (p, i) =>
            Array.isArray(was.players[i].hist) &&
            // (parts saved by an older page lack the marks or bands)
            was.players[i].hist.every((part) => part.marks && part.multi) &&
            (report.Scores[i] || 0) >= was.players[i].value,
        );
      return same ? was : null;
    } catch (error) {
      return null; // nothing kept, or not in a shape this page wrote
    }
  }

  function reset() {
    recent = [];
    bursts = [];
    extra = {};
    modes.replaceChildren();
    players.forEach((p) => {
      cancelAnimationFrame(p.rolling);
      p.value = p.shown = p.rested = 0;
      p.burst = null;
      p.score.textContent = "0";
      p.hist = [];
      streak(p, 0);
    });
  }
  reset();

  // How much to make of a rise: 0 ordinary, 1 nice, 2 big, 3 huge. It is
  // sized against the median of the game's recent rises, which one jackpot
  // cannot move, and against how much it adds to the player's own score.
  function judge(p, rise) {
    const typical = [...recent].sort((a, b) => a - b)[recent.length >> 1];
    let level = 0;
    if (recent.length >= 4) {
      const size = rise / typical;
      const share = p.value ? rise / p.value : 0;
      level = size >= HUGE ? 3 : size >= BIG ? 2 : size >= NICE ? 1 : 0;
      if (level && share >= HUGE_SHARE) level = 3;
      else if (level && share >= BIG_SHARE) level = Math.max(level, 2);
      if (level === 3 && Date.now() < p.rested) level = 2;
      if (level === 3) p.rested = Date.now() + HUGE_REST_MS;
    }
    recent.push(rise);
    if (recent.length > RECENT) recent.shift();
    return level;
  }

  // Roll the number on the page up to the player's score instead of
  // swapping it, in steps of ten because that is how machines score.
  function countTo(p, ms) {
    cancelAnimationFrame(p.rolling);
    const from = p.shown;
    const rise = p.value - from;
    const step = p.value % 10 || from % 10 ? 1 : 10;
    const start = performance.now();
    const tick = (now) => {
      const t = rise > 0 && !still.matches ? (now - start) / ms : 1;
      if (t < 1) {
        const eased = 1 - (1 - t) ** 3;
        p.shown = from + Math.floor((rise * eased) / step) * step;
        p.rolling = requestAnimationFrame(tick);
      } else p.shown = p.value;
      p.score.textContent = formatScore(p.shown);
    };
    tick(start);
  }

  function react(p, level) {
    // nothing flies across another page
    if (still.matches || !section.isConnected) return;
    if (level === 3) {
      const styles = [hammer, halo, shockwave];
      return styles[Math.floor(Math.random() * 3)](p.score, grid);
    }
    p.score.style.setProperty("--jump", [1.1, 1.25, 1.5][level]);
    play(p.score, "jump");
    if (level === 2) sparks(p.score, 14, 110);
  }

  // The electric outline around the score of a player on a streak, in three
  // steps.
  function streak(p, level) {
    if (still.matches) level = 0;
    if (level === (p.streak || 0)) return;
    p.streak = level;
    if (p.arc) p.arc.remove();
    p.arc = level ? svg("arc", "<path/><path/><path/>") : null;
    if (level) p.frame.prepend(p.arc);
    const any = players.some((q) => q.streak);
    if (any && !crackle)
      crackle = setInterval(
        () => section.isConnected && players.forEach(strike),
        70,
      );
    if (!any) crackle = clearInterval(crackle);
  }

  function showScore(p, score) {
    const rise = score - p.value;
    if (rise > 0) {
      const level = judge(p, rise);
      p.value = score;
      p.burst = p.burst || { rises: 0 };
      p.burst.rises++;
      p.burst.at = Date.now();
      countTo(p, level === 3 ? COUNT_MS * 2 : COUNT_MS);
      react(p, level);
    } else if (rise < 0) {
      p.value = score;
      countTo(p, COUNT_MS);
    } else if (p.burst && Date.now() - p.burst.at > BURST_REST_MS) {
      // the burst is over: it joins the ones later bursts are held against
      if (p.burst.rises > 1) bursts.push(p.burst.rises);
      p.burst = null;
    }
    return rise;
  }

  // The title's own values, each drawn by its shape: [value, full] is a
  // bar, [word, lit] is letters to light, true is the name alone, anything
  // else is shown as it is. A name
  // keeps its element while it is sent, so a bar keeps what it has
  // learned. A new one pops in and one no longer sent drops out.
  let gliding = 0;
  function showModes(values) {
    const now = Date.now();
    const old = {};
    [...modes.children].forEach((el) => {
      if (!el.classList.contains("out")) old[el.dataset.key] = el;
    });
    Object.keys(values)
      .sort()
      .forEach((name) => {
        const value = values[name];
        // a word with some of its own letters blanked is its letters lit
        const letters =
          typeof value === "string" &&
          value.length === name.length &&
          [...value].every((c, i) => c === " " || c === name[i]);
        const shape = Array.isArray(value)
          ? "bar"
          : letters
            ? "letters"
            : value === true
              ? "flag"
              : "";
        const key = `${shape}:${name}`;
        let el = old[key];
        delete old[key];
        if (!el) {
          el = h(
            "div",
            { class: `${shape} in`, "data-key": key },
            h("small", {}, name),
            h("b"),
            h("span"),
          );
          // sorted by name, among the ones that are staying
          const next = [...modes.children].find(
            (other) =>
              !other.classList.contains("out") &&
              other.firstChild.textContent > name,
          );
          modes.insertBefore(el, next || null);
        }
        if (shape === "bar") {
          el.title = `${value[0]} of ${value[1]}`;
          learn((el.bar = el.bar || { since: now }), value[0], value[1], now);
        } else if (shape === "letters") {
          // the whole word is its own label
          const b = el.children[1];
          if (!b.children.length)
            b.replaceChildren(...[...name].map((c) => h("i", {}, c)));
          el.firstChild.hidden = true;
          [...b.children].forEach((c, i) =>
            c.classList.toggle("lit", value[i] !== " "),
          );
        } else if (value !== true)
          el.children[1].textContent =
            typeof value === "number" ? formatScore(value) : value;
      });
    Object.values(old).forEach((el) => {
      el.bar = null;
      el.classList.add("out");
      el.addEventListener("animationend", () => {
        el.remove();
        modes.classList.toggle("hide", !modes.children.length);
      });
    });
    if (modes.children.length) modes.classList.remove("hide");
    if (!gliding) gliding = requestAnimationFrame(glide);
  }

  // A bar that keeps falling is a clock. The board only says where it is
  // now and then, so its pace is taken from the looks so far: the fall
  // since the run began, over the time that took. Time added by a shot
  // starts the run again and keeps the pace. A clock that stops changing
  // has paused.
  function learn(bar, value, full, now) {
    const run = bar.run;
    if (bar.value === undefined || value === bar.value) {
      const wait = Math.max(CLOCK_PAUSE_MS, 3000 / (bar.pace || 1));
      if (run && now - run.at > wait) bar.run = null;
    } else if (value < bar.value && run) {
      run.falls++;
      run.at = now;
      const took = (now - run.began) / 1000;
      if (run.falls >= CLOCK_FALLS && took >= CLOCK_RUN_S) {
        const pace = (run.from - value) / took;
        // close to one a second is a clock that counts seconds
        bar.pace = Math.abs(pace - 1) < CLOCK_SNAP ? 1 : pace;
      }
    } else bar.run = { from: value, began: now, at: now, falls: 0 };
    if (value > bar.value) bar.left = Infinity; // time was added
    if (value !== bar.value) bar.since = now;
    bar.value = value;
    bar.full = full;
  }

  // Between looks a running clock goes on at its pace, but never past
  // what the next look could say, and never to empty: only the board
  // says when the time is out.
  function glide() {
    const now = Date.now();
    gliding = 0;
    [...modes.children].forEach((el) => {
      const bar = el.bar;
      if (!bar) return;
      const { value, full, pace, run } = bar;
      let at = value;
      if (pace && run && run.falls)
        at -= Math.min(
          (pace * (now - run.at)) / 1000,
          Math.max(1, pace * CLOCK_AHEAD_S),
        );
      if (value > 0) at = Math.max(at, Math.min(value, full / 100));
      el.children[1].style.setProperty(
        "--full",
        `${Math.min(1, Math.max(0, at / full || 0)) * 100}%`,
      );
      let text = "";
      if (pace) {
        // seconds left, which only go up when the board adds time
        const left = pace === 1 ? value : Math.ceil(at / pace);
        bar.left = Math.min(left, bar.left ?? left);
        text = `${Math.floor(bar.left / 60)}:${String(bar.left % 60).padStart(
          2,
          "0",
        )}`;
      } else if (now - bar.since > CLOCK_WAIT_MS)
        text = `${formatScore(value)} / ${formatScore(full)}`;
      if (el.lastChild.textContent !== text) el.lastChild.textContent = text;
      if (pace && run) gliding = gliding || requestAnimationFrame(glide);
    });
  }

  // How the burst a player is in compares with the game's bursts so far:
  // 0 for nothing special, then one step for each share of them it beats.
  function streakLevel(p) {
    const now = p.burst;
    if (!now || now.rises < BURST_RISES || bursts.length < BURSTS) return 0;
    const beaten =
      bursts.filter((rises) => rises < now.rises).length / bursts.length;
    return STREAK_BEATS.filter((share) => beaten >= share).length;
  }

  poll(
    async () => {
      const report = await get("/api/game/status");
      const now = Date.now();
      // seconds since the last look, for the graph's sense of time
      const passed = asked ? Math.min(2, (now - asked) / 1000) : 0;
      asked = now;
      playing = !!report.GameActive;
      // a game already under way when the page opens shows its scores as
      // they are, with no count up from zero
      let fresh = section.classList.contains("hide");
      if (report.GameActive) {
        // Every score back at zero is a new game, not a moment to hold. So
        // is another game by the board's count or an earlier ball, which is
        // what a phone finds when it wakes up some games later: it starts
        // over from what is on the board now.
        if (
          seen &&
          ((report.Scores.every((s) => !s) && seen.Scores.some((s) => s)) ||
            report.game_num !== seen.game_num ||
            Number(report.BallInPlay) < Number(seen.BallInPlay))
        ) {
          reset();
          fresh = true;
        }
        seen = report;
        seenAt = now;
      }
      // a finished game stays up for a moment so the last score can be read
      const held =
        !report.GameActive && seen && now - seenAt < POST_GAME_HOLD_MS;
      const shown = report.GameActive ? report : held ? seen : null;
      section.classList.toggle("hide", !shown);
      if (!shown) {
        forget("game");
        return reset();
      }
      const was = fresh && report.GameActive ? kept(report) : null;
      if (was) ({ recent, bursts } = was);
      // The board counts ball searches and the hits left before a tilt.
      // A count that rose is a search; hits left that fell on the same
      // ball are a danger, or the tilt once none are left.
      const here = held ? "" : `${shown.BallInPlay}/${shown.PlayerUp}`;
      const same = here && here === turn;
      // a search that starts (not a later round of the same one) gets a
      // magnifying glass on the graph
      const searching =
        same && searches !== null && shown.BallSearches > searches;
      const lost = searching && now >= looking;
      if (searching) looking = now + LOOK_MS;
      else if (!same) looking = 0;
      const hit =
        same && hitsLeft !== null && shown.TiltLeft < hitsLeft
          ? shown.TiltLeft > 0
            ? "!"
            : "TILT"
          : "";
      turn = here;
      searches = Number.isInteger(shown.BallSearches)
        ? shown.BallSearches
        : null;
      hitsLeft = Number.isInteger(shown.TiltLeft) ? shown.TiltLeft : null;
      status.textContent = held
        ? "Game over"
        : shown.BallInPlay > 0
          ? `Game in progress · Ball ${shown.BallInPlay}`
          : "Game in progress";
      // the end of ball bonus so far, on games whose config can read it
      if (!held && shown.Bonus != null)
        status.textContent +=
          ` · Bonus ${formatScore(shown.Bonus)}` +
          (shown.BonusX > 1 ? ` × ${shown.BonusX}` : "");
      // on games whose config can read it, the extra balls waiting
      const left = shown.ExtraBalls;
      if (!held && left > 0)
        status.textContent +=
          left > 1 ? ` · ${left} extra balls` : " · Extra ball";
      if (extra.up !== shown.PlayerUp || extra.ball !== shown.BallInPlay)
        extra = { up: shown.PlayerUp, ball: shown.BallInPlay, n: 0 };
      else if (left < extra.left) extra.n += extra.left - left;
      extra.left = left;
      // on games whose config can read it, how many balls are in play;
      // two looks in a row, so a ball being locked as the next one is
      // served is not taken for a multiball
      const multi = !held && shown.BallsInPlay > 1 && balls > 1;
      balls = held ? 0 : shown.BallsInPlay || 0;
      if (multi) status.textContent += " · Multiball";
      const count = Math.max(
        shown.PlayersInGame || 0,
        shown.Scores.reduce((n, s, i) => (s ? i + 1 : n), 1),
      );
      players.forEach((p, i) => {
        const score = shown.Scores[i] || 0;
        const up = !held && shown.PlayerUp === i + 1;
        p.box.classList.toggle("hide", i >= count);
        p.box.classList.toggle("up", up);
        if (fresh) {
          p.value = p.shown = score;
          p.score.textContent = formatScore(score);
        }
        if (was) {
          // the same game as before a reload: its graph goes on, with what
          // was scored in between as one jump
          p.hist = was.players[i].hist;
          const before = was.players[i].value;
          if (score > before)
            graph.note(p, Number(shown.BallInPlay) || 1, up, true, before, 0);
        }
        const before = p.value;
        const rise = showScore(p, score);
        if (rise > 0) looking = 0; // the ball turned up
        if (up && hit) graph.mark(p, hit);
        if (up && lost) graph.mark(p, "search");
        streak(p, held ? 0 : streakLevel(p));
        const ball = Number(shown.BallInPlay) || 1;
        graph.note(
          p,
          // each extra ball starts a stretch of its own
          up && extra.n ? `${ball}E${extra.n}` : ball,
          up,
          rise > 0,
          before,
          passed,
          up && multi,
        );
      });
      showModes((!held && shown.Modes) || {});
      search.classList.toggle("hide", held || now >= looking);
      graph.draw();
      if (now - keptAt > KEEP_EVERY_MS) keep();
    },
    () => (playing ? CHECK_MS : section.isConnected ? WAIT_MS : AWAY_MS),
  );
  return (watched = section);
}

//
// Reactions
//
const NS = "http://www.w3.org/2000/svg";
function svg(cls, inner = "") {
  const el = document.createElementNS(NS, "svg");
  el.setAttribute("class", cls);
  el.innerHTML = inner;
  return el;
}

// Restart one of the score's animations.
function play(el, name) {
  el.classList.remove("jump", "hammer", "dizzy", "boom", "shake");
  void el.offsetWidth;
  el.classList.add(name);
}

function middle(el) {
  const box = el.getBoundingClientRect();
  return {
    x: box.left + box.width / 2,
    y: box.top + box.height / 2,
    w: box.width,
    h: box.height,
  };
}

// Something drawn over the page at a point, moved with `animate`.
function fx(html) {
  const el = h("i", { class: "fx", innerHTML: html });
  document.body.append(el);
  return el;
}
const at = (x, y, more = "") => `translate(${x}px,${y}px) ${more}`;
const STAR =
  '<svg class="star" viewBox="-12 -12 24 24"><path d="M0-11 3.2-3.6 11-3.2 5 1.9 7 9.6 0 5.4-7 9.6-5 1.9-11-3.2-3.2-3.6Z"/></svg>';

// Streaks of light thrown straight out of a score, fading as they slow.
function sparks(el, count, power, upward) {
  const c = middle(el);
  for (let i = 0; i < count; i++) {
    const angle = upward
      ? -Math.PI * (0.08 + Math.random() * 0.84)
      : Math.random() * 2 * Math.PI;
    const reach = power * (0.5 + Math.random());
    const dx = Math.cos(angle) * reach;
    const dy = Math.sin(angle) * reach;
    const spark = fx(`<b class="spark" style="rotate:${angle}rad"></b>`);
    spark.animate(
      [
        { transform: at(c.x, c.y), opacity: 1 },
        {
          transform: at(c.x + dx * 0.8, c.y + dy * 0.8),
          opacity: 1,
          offset: 0.55,
        },
        { transform: at(c.x + dx, c.y + dy), opacity: 0 },
      ],
      {
        duration: 600 + Math.random() * 700,
        easing: "cubic-bezier(.1,.8,.3,1)",
      },
    ).onfinish = () => spark.remove();
  }
}

// Stars circling a score on a tilted ring, passing behind and in front.
function orbit(el, count, ms, lift) {
  const begin = performance.now();
  const stars = Array.from({ length: count }, () => fx(STAR));
  const step = (now) => {
    const t = (now - begin) / ms;
    if (t >= 1 || !el.isConnected) return stars.forEach((s) => s.remove());
    const c = middle(el);
    const fade = Math.min(1, t * 8, (1 - t) * 5);
    stars.forEach((star, i) => {
      const angle = (t * ms * Math.PI) / 550 + (i / count) * 2 * Math.PI;
      const depth = Math.sin(angle);
      star.style.transform = at(
        c.x + Math.cos(angle) * (c.w / 2 + 34),
        c.y - lift * c.h + depth * 13,
        `scale(${0.75 + depth * 0.3}) rotate(${angle * 1.5}rad)`,
      );
      star.style.opacity = fade * (depth < 0 ? 0.55 : 1);
    });
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// Huge, one: struck with a hammer. Squashed flat, springs up, sparks fly.
function hammer(score) {
  play(score, "hammer");
  setTimeout(() => sparks(score, 44, 210, true), 200);
}

// Huge, two: seeing stars. The score swells and wobbles as they circle it.
function halo(score) {
  play(score, "dizzy");
  sparks(score, 12, 90);
  orbit(score, 6, 2500, 0.45);
}

// Huge, three: a flash, rings spreading out, stars thrown, one shake.
function shockwave(score, grid) {
  play(score, "boom");
  setTimeout(() => {
    const c = middle(score);
    for (let i = 0; i < 3; i++) {
      const ring = fx('<b class="ring"></b>');
      ring.animate(
        [
          { transform: at(c.x, c.y, "scale(.3)"), opacity: 1 },
          { transform: at(c.x, c.y, `scale(${7 + i * 2})`), opacity: 0 },
        ],
        {
          duration: 900 + i * 200,
          delay: i * 140,
          easing: "cubic-bezier(.1,.7,.3,1)",
          fill: "backwards",
        },
      ).onfinish = () => ring.remove();
    }
    for (let i = 0; i < 9; i++) {
      const angle = (i / 9) * 2 * Math.PI + Math.random() * 0.5;
      const reach = 150 + Math.random() * 120;
      const x = c.x + Math.cos(angle) * reach;
      const y = c.y + Math.sin(angle) * reach;
      const star = fx(STAR);
      star.animate(
        [
          { transform: at(c.x, c.y, "scale(.4)"), opacity: 1 },
          { transform: at(x, y, "rotate(540deg)"), opacity: 1, offset: 0.7 },
          { transform: at(x, y, "rotate(720deg) scale(.6)"), opacity: 0 },
        ],
        {
          duration: 1300 + Math.random() * 500,
          easing: "cubic-bezier(.1,.8,.3,1)",
        },
      ).onfinish = () => star.remove();
    }
    sparks(score, 40, 220);
    play(grid, "shake");
  }, 180);
}

// One frame of a player's electric outline: a jagged path around the score,
// drawn again many times a second.
function strike(p) {
  if (!p.streak) return;
  const { width, height } = p.frame.getBoundingClientRect();
  const bolt = (rough) => {
    const points = [];
    const edge = (x0, y0, x1, y1) => {
      const n = Math.max(2, Math.round(Math.hypot(x1 - x0, y1 - y0) / 16));
      for (let i = 0; i < n; i++) {
        const jitter = () => (Math.random() - 0.5) * rough;
        points.push(
          `${(x0 + ((x1 - x0) * i) / n + jitter()).toFixed(1)},${(
            y0 +
            ((y1 - y0) * i) / n +
            jitter()
          ).toFixed(1)}`,
        );
      }
    };
    edge(-10, -2, width + 10, -2);
    edge(width + 10, -2, width + 10, height + 2);
    edge(width + 10, height + 2, -10, height + 2);
    edge(-10, height + 2, -10, -2);
    return `M${points.join("L")}Z`;
  };
  const [glow, core, extra] = p.arc.children;
  const rough = [0, 5, 9, 14][p.streak];
  const shape = bolt(rough);
  p.arc.style.color = p.streak === 3 ? "var(--accent)" : "var(--sky)";
  glow.setAttribute("d", shape);
  glow.style.strokeWidth = 2 + p.streak * 1.5;
  glow.style.filter = `blur(${2 + p.streak}px)`;
  glow.style.opacity = 0.5 + Math.random() * 0.4;
  core.setAttribute("d", shape);
  core.style.opacity =
    p.streak === 1 ? 0.35 + Math.random() * 0.4 : 0.8 + Math.random() * 0.2;
  // a second, wilder strand from the second step up
  extra.setAttribute("d", p.streak > 1 ? bolt(rough * 1.8) : "");
  extra.style.opacity = Math.random() * 0.8;
}

//
// The graph: every player's score over their own playing time. Time spent
// waiting for other players is not on it, a long pause is squeezed short,
// a numbered circle marks where each ball began, an E where an extra ball
// did, a warning sign each tilt danger, a TILT plate the tilt itself and a
// magnifying glass each ball search. A player's multiball is a bold stretch
// of their own line with an M ball where it began. Nothing is stored on the
// board; the page keeps what it saw while it was open, on any of its pages.
//
function scoreGraph(players, grid) {
  const LEAD = 0.8; // how far up the graph the best score sits
  const JUMP = 0.2; // seconds a jump in score takes up, at most
  const QUIET = 0.75; // seconds of a pause in scoring that are drawn
  const REST = 1.5; // seconds without a rise before a bonus count is over
  const chart = svg("scoregraph hide");
  // a quiet little button under the scores, there to be found; open, it
  // sits at the graph's top right corner
  const button = h(
    "button",
    {
      class: "graph-btn",
      type: "button",
      title: "Score graph",
      "aria-label": "Score graph",
      onclick: () => show(chart.classList.contains("hide")),
    },
    icon("M3 3h2v16h16v2H3zm4 11 4-5 3 3 5-7 1.6 1.2-6.4 9-3-3-2.6 3.3z"),
  );
  function show(on) {
    chart.classList.toggle("hide", !on);
    grid.classList.toggle("keyed", on); // each player's line color by their name
    button.setAttribute("aria-pressed", on);
    remember("graph", on ? "1" : "");
    draw();
  }

  // One look at one player, `passed` seconds after the one before. `len` is
  // the time they have spent scoring, in seconds. `multi` is set while they
  // have more than one ball in play.
  function note(p, ball, up, rose, before, passed, multi) {
    let part = last(p.hist);
    const begin = () =>
      p.hist.push(
        (part = {
          ball,
          len: 0,
          quiet: 0,
          points: [[0, before]],
          marks: [],
          multi: [],
        }),
      );
    if (!part) begin();
    // (a bonus that lands once the next player is up never starts a ball)
    else if (part.ball !== ball && up) {
      // A game can name the next ball while the bonus of the last one is
      // still counting. If the score was rising when the new ball was first
      // seen, those points stay with the old ball until the score rests.
      if (part.next !== ball) {
        part.next = ball;
        part.hold = rose;
        part.rest = 0;
      }
      part.rest = rose ? 0 : part.rest + passed;
      if (part.rest >= REST) part.hold = false;
      if (!part.hold) begin();
    }
    if (rose) {
      // scores jump, they do not ramp: flat up to the jump, then nearly
      // straight up
      part.len += passed;
      part.quiet = 0;
      part.points.push(
        [part.len - Math.min(JUMP, passed / 2), before],
        [part.len, p.value],
      );
    } else if (up && part.quiet < QUIET) {
      // time only runs while the score does: a pause is drawn short, so a
      // held flipper or a long shot is not a wide flat stretch
      const more = Math.min(passed, QUIET - part.quiet);
      part.len += more;
      part.quiet += more;
    }
    // each multiball is a [from, to] stretch of the ball's time
    const span = last(part.multi);
    if (!multi) part.inMulti = false;
    else if (part.inMulti) span[1] = part.len;
    else {
      part.inMulti = true;
      part.multi.push([part.len, part.len]);
    }
  }

  // A tilt danger ("!"), the tilt itself ("TILT") or the start of a ball
  // search ("search"), where the player's line is now.
  function mark(p, kind) {
    const part = last(p.hist);
    if (part) part.marks.push([part.len, p.value, kind]);
  }

  // What the graph should show now, in seconds played and points.
  function layout() {
    const length = (p) => p.hist.reduce((n, part) => n + part.len, 0);
    const lines = [];
    players.forEach((p, i) => {
      if (!p.hist.length || p.box.classList.contains("hide")) return;
      const line = {
        i,
        up: p.box.classList.contains("up"),
        pts: [],
        balls: [],
        marks: [],
        multi: [],
      };
      let played = 0;
      p.hist.forEach((part) => {
        part.points.forEach(([t, v]) => line.pts.push([played + t, v]));
        line.balls.push([played, part.points[0][1], part.ball]);
        part.marks.forEach(([t, v, kind]) =>
          line.marks.push([played + t, v, kind]),
        );
        part.multi.forEach(([from, to]) =>
          line.multi.push([played + from, played + to]),
        );
        played += part.len;
        line.pts.push([played, last(part.points)[1]]);
      });
      line.end = [played, p.value];
      lines.push(line);
    });
    // the leader sits about four fifths of the way up, with room above
    const best = Math.max(1, ...players.map((p) => p.value));
    return {
      total: Math.max(30, ...players.map(length)),
      max: best / LEAD,
      lines,
    };
  }
  function gridStep(top) {
    const unit = 10 ** Math.floor(Math.log10(top));
    return top / unit >= 5 ? unit : top / unit >= 2 ? unit / 2 : unit / 5;
  }

  // The graph slides like a timeline: what is on the page chases what it
  // should show, through one go-between, so it starts gently, runs at a
  // steady pace while scores keep coming and settles gently when they stop.
  const GLIDE_MS = 500;
  let goal = null; // what it should show
  let near = null; // the go-between
  let shown = null; // what is on the page
  let frame = 0; // set while it is moving
  let began = 0; // when the last news came
  let news = "";
  function draw() {
    const to = chart.clientWidth ? layout() : null;
    if (
      !to ||
      !shown ||
      still.matches ||
      !grows(shown, to) ||
      !grows(near, to)
    ) {
      cancelAnimationFrame(frame);
      frame = 0;
      news = "";
      shown = near = goal = to; // off, no game on the page, or a new game
      return to && render(to);
    }
    const key = JSON.stringify(to);
    goal = to;
    if (key === news) return frame || render(shown); // nothing new
    news = key;
    began = performance.now();
    if (frame) return;
    let then = began;
    const step = (now) => {
      const k = 1 - Math.exp(-Math.min(100, now - then) / GLIDE_MS);
      then = now;
      // a few seconds after the last news it has arrived
      const done = now - began > GLIDE_MS * 10;
      near = done ? goal : between(near, goal, k);
      render((shown = done ? goal : between(shown, near, k)));
      frame = done ? 0 : requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  }
  // Is `to` the same game as `from`, a little further on?
  function grows(from, to) {
    return (
      to.total >= from.total &&
      to.lines.every((line) => {
        const was = from.lines.find((l) => l.i === line.i);
        return !was || was.pts.length <= line.pts.length;
      })
    );
  }
  function between(from, to, k) {
    const mix = (a, b) => a + (b - a) * k;
    // time glides and so does the scale, but a score is where it is at once
    const point = (a, b) => [mix(a[0], b[0]), b[1], b[2]];
    return {
      total: mix(from.total, to.total),
      max: mix(from.max, to.max),
      lines: to.lines.map((line) => {
        const was = from.lines.find((l) => l.i === line.i);
        if (!was) return line;
        // a point or ball mark that is new starts where the line ended
        return {
          ...line,
          pts: line.pts.map((pt, n) => point(was.pts[n] || was.end, pt)),
          balls: line.balls.map((b, n) => point(was.balls[n] || was.end, b)),
          marks: line.marks.map((m, n) => point(was.marks[n] || was.end, m)),
          end: point(was.end, line.end),
        };
      }),
    };
  }

  function render({ total, max, lines }) {
    const width = chart.clientWidth;
    if (!width) return;
    const height = width < 500 ? 200 : 260;
    const left = 40;
    const right = 68;
    const top = 12;
    const w = width - left - right;
    const ht = height - top - 24;
    const stepY = gridStep(max);
    const x = (t) => (left + (t / total) * w).toFixed(1);
    const y = (v) => (top + ht - (v / max) * ht).toFixed(1);
    const short = (v) =>
      v >= 1e6
        ? `${+(v / 1e6).toFixed(1)}M`
        : v >= 1e3
          ? `${Math.round(v / 1e3)}K`
          : Math.round(v);
    let out = "";
    let marks = "";
    for (let v = 0; v <= max; v += stepY)
      out += `<path class="rule" d="M${left},${y(v)}h${w}"/><text x="${
        left - 8
      }" y="${+y(v) + 4}" text-anchor="end">${short(v)}</text>`;
    const stepX =
      [15, 30, 60, 120, 300, 600].find((n) => total / n <= 6) || 900;
    for (let t = stepX; t <= total; t += stepX)
      out += `<text x="${x(t)}" y="${
        height - 4
      }" text-anchor="middle">${Math.floor(t / 60)}:${String(t % 60).padStart(
        2,
        "0",
      )}</text>`;
    const ends = [];
    // the score at time t on a line, between the points either side
    const valueAt = (pts, t) => {
      const k = pts.findIndex(([pt]) => pt >= t);
      if (k < 0) return last(pts)[1];
      if (k === 0) return pts[0][1];
      const [[t0, v0], [t1, v1]] = [pts[k - 1], pts[k]];
      return t1 === t0 ? v1 : v0 + ((v1 - v0) * (t - t0)) / (t1 - t0);
    };
    // two balls, the multiball sign
    lines.forEach(({ i, up, pts, balls, marks: hits, multi, end }) => {
      const cls = `p${i + 1}${up ? " up" : ""}`;
      balls.forEach(([t, v, ball]) => {
        marks += `<g class="${cls}"><circle class="ball" cx="${x(t)}" cy="${y(
          v,
        )}" r="8"/><text class="num" x="${x(t)}" y="${
          +y(v) + 3.5
        }" text-anchor="middle">${
          typeof ball === "string" ? "E" : ball
        }</text></g>`;
      });
      // a danger, tilt or search sits just above the line, clear of the
      // ball marks
      hits.forEach(([t, v, kind]) => {
        const cx = +x(t);
        const cy = Math.max(top + 4, +y(v) - 15);
        marks +=
          kind === "search"
            ? `<g class="hit search p${i + 1}"><line x1="${cx + 2}" y1="${
                cy + 1
              }" x2="${cx + 7}" y2="${cy + 6}"/><circle cx="${cx - 2}" cy="${
                cy - 3
              }" r="6"/></g>`
            : kind === "!"
              ? `<g class="hit p${i + 1}"><path d="M${cx},${
                  cy - 10
                }l10,17h-20z"/><text x="${cx}" y="${
                  cy + 5
                }" text-anchor="middle">!</text></g>`
              : `<g class="hit p${i + 1}"><rect x="${cx - 16}" y="${
                  cy - 8
                }" width="32" height="15" rx="3"/><text x="${cx}" y="${
                  cy + 3.5
                }" text-anchor="middle">TILT</text></g>`;
      });
      out += `<path class="line ${cls}" d="M${pts
        .map(([t, v]) => `${x(t)},${y(v)}`)
        .join("L")}"/>`;
      // a multiball is the same line drawn bold over its stretch, with an M
      // ball where it began (the line glides to new points; the stretch never
      // runs ahead of it)
      multi.forEach(([from, to]) => {
        const stop = Math.min(to, end[0]);
        if (from > stop) return;
        const stretch = [
          [from, valueAt(pts, from)],
          ...pts.filter(([t]) => t > from && t < stop),
          [stop, valueAt(pts, stop)],
        ];
        const d = `M${stretch.map(([t, v]) => `${x(t)},${y(v)}`).join("L")}`;
        out += `<path class="multi p${i + 1}" d="${d}"/>`;
        const [t, v] = stretch[0];
        marks += `<g class="mb p${
          i + 1
        }"><title>Multiball</title><circle cx="${x(t)}" cy="${y(
          v,
        )}" r="8.5"/><text x="${x(t)}" y="${
          +y(v) + 3.8
        }" text-anchor="middle">M</text></g>`;
      });
      marks += `<circle class="end p${i + 1}" cx="${x(end[0])}" cy="${y(
        end[1],
      )}" r="${up ? 4.5 : 3}"/>`;
      // a jackpot can leave the graph for a moment; its name stays in sight
      ends.push({ i, y: Math.max(top, +y(end[1])), score: end[1] });
    });
    // names at the right, nudged apart so they never sit on each other
    ends
      .sort((a, b) => a.y - b.y)
      .forEach((end, n) => {
        end.at = n ? Math.max(end.y, ends[n - 1].at + 14) : end.y;
        marks += `<text class="who p${end.i + 1}" x="${left + w + 10}" y="${
          end.at + 4
        }">P${end.i + 1} <tspan>${short(end.score)}</tspan></text>`;
      });
    chart.setAttribute("viewBox", `0 0 ${width} ${height}`);
    chart.style.height = `${height}px`;
    chart.innerHTML = out + marks;
  }
  show(recall("graph") === "1");
  return { chart, button, note, mark, draw };
}
