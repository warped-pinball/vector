import { adminCall, get } from "../api.js";
import { board } from "../board.js";
import { signedByWarpedPinball } from "../signature.js";
import {
  confirmAction,
  h,
  openDialog,
  recall,
  remember,
  setting,
} from "../ui.js";

// The board hands over the release record as Warped Pinball signed it. The
// board has checked that signature; the page checks it again and uses only
// what was signed, so nothing between the two can change the notes, the link
// or the checksum.
const signedRelease = (answer) => {
  const { payload, signature } = (answer && answer.signed) || {};
  if (!payload || !signedByWarpedPinball(payload, signature))
    throw new Error("The release information is not signed by Warped Pinball");
  const release = JSON.parse(payload);
  // A record can name a second, smaller update file ("bin") for boards that
  // can read it. The board says which one it takes; the page goes along only
  // when that link and checksum are in the signed record.
  const file =
    [release.bin || {}, release].find(
      (signed) => signed.url === answer.url && signed.sha256 === answer.sha256,
    ) || release;
  return { ...release, url: file.url, sha256: file.sha256 };
};

// The board fetches the release record in the background and answers from
// memory, but a board that has just started or has no internet has nothing
// to give yet. So the signed answer is also kept in this browser: used as it is for ten minutes, and for a
// day whenever the board cannot get a newer one. It is checked again each
// time it is read, so a changed copy is never shown.
const FRESH_MS = 10 * 60 * 1000;
const KEEP_MS = 24 * 60 * 60 * 1000;
const kept = () => {
  try {
    const { at, ...answer } = JSON.parse(recall("release"));
    const age = Date.now() - at;
    if (age >= 0 && age < KEEP_MS)
      return { fresh: age < FRESH_MS, release: signedRelease(answer) };
  } catch (error) {
    // nothing kept, or not as it was signed
  }
  return null;
};
async function ask(tries) {
  for (let attempt = 1; ; attempt++) {
    try {
      const answer = await get("/api/update/check", {
        timeoutMs: 30000,
        retries: 0,
      });
      const release = signedRelease(answer);
      remember(
        "release",
        JSON.stringify({
          at: Date.now(),
          signed: answer.signed,
          url: answer.url,
          sha256: answer.sha256,
        }),
      );
      return release;
    } catch (error) {
      if (attempt >= tries || /signed/.test(error.message)) throw error;
      await new Promise((resolve) => setTimeout(resolve, 4000));
    }
  }
}

// One check per page load.
let checking = null;
const check = () =>
  (checking =
    checking ||
    (async () => {
      const last = kept();
      if (!last) return ask(3);
      return last.fresh ? last.release : ask(1).catch(() => last.release);
    })());
const version = () =>
  board.version ||
  get("/api/version").then(
    (v) => ((board.bootId = v.boot_id), (board.version = v.version)),
  );

// true when version a is newer than b ("2.1.0" against "2.0.4")
const newer = (a, b) => {
  const [x, y] = [a, b].map((v) => String(v).split(".").map(Number));
  for (let i = 0; i < 3; i++)
    if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
};

export default {
  id: "updates",
  title: "Updates",
  // a dot on the category while an update is waiting
  badge: async () => newer((await check()).version, await version()),
  render(pane) {
    const button = h("button", { disabled: true }, "Checking for updates…");
    const line = h("small");
    const notes = h(
      "details",
      { class: "hide" },
      h("summary", null, "What is new"),
    );
    const hardwareName = h("span", null, "…");
    pane.append(
      h("div", { class: "update" }, button, line),
      notes,
      h("h2", null, "Developer builds"),
      setting("Hardware", null, hardwareName),
      setting(
        "Install a developer build",
        "For developers and advanced users, at your own risk",
        h("button", { onclick: developerBuild }, "Install from a link"),
      ),
    );
    show(button, line, notes);
    get("/api/version")
      .then((v) => {
        hardwareName.textContent = HARDWARE[v.system] || v.system || "Unknown";
      })
      .catch(() => (hardwareName.textContent = "Unknown"));
  },
};

// the board's systemConfig.vectorSystem, as people call it
const HARDWARE = {
  wpc: "WPC",
  sys11: "System 11 and 9",
  data_east: "Data East",
  whitestar: "Whitestar",
  classic: "Classics",
  em: "EM",
};

async function show(button, line, notes) {
  let latest;
  let current;
  try {
    [latest, current] = [await check(), await version()];
    if (!latest || !latest.version) throw new Error("no release");
  } catch (error) {
    checking = null;
    button.textContent = "Check again";
    button.disabled = false;
    button.onclick = () => {
      button.disabled = true;
      button.textContent = "Checking for updates…";
      line.textContent = "";
      show(button, line, notes);
    };
    line.textContent = /signed/.test(error.message)
      ? "Could not check for updates. The release information did not pass its signature check, so it is not shown."
      : "Could not check for updates. The board could not reach the update server. Check its internet connection.";
    return;
  }
  button.onclick = null;
  if (latest.notes) {
    // signed by Warped Pinball and checked above, so shown as written
    const text = h("div", { class: "notes" });
    text.innerHTML = latest.notes;
    notes.append(text);
    if (latest.release_page)
      notes.append(
        h(
          "a",
          { href: latest.release_page, target: "_blank", rel: "noopener" },
          `Release ${latest.version} on GitHub`,
        ),
      );
    notes.classList.remove("hide");
  }
  if (latest.version === current) {
    button.textContent = "Up to date";
    line.textContent = `This board runs Vector ${current}, the latest.`;
    return;
  }
  // a board on a developer build can be ahead of the latest release
  const ahead = !newer(latest.version, current);
  button.disabled = false;
  button.className = ahead ? "" : "magic";
  button.textContent = ahead
    ? `Go back to ${latest.version}`
    : `Update to ${latest.version}`;
  line.textContent = ahead
    ? `This board runs Vector ${current}, which is newer than the latest release.`
    : `This board runs Vector ${current}. Updating takes about two minutes.`;
  button.onclick = async () => {
    if (
      await confirmAction(
        `${ahead ? "Go back" : "Update"} to ${latest.version}?`,
        "Leave the machine on until it has finished.",
        ahead ? "Go back" : "Update",
      )
    )
      applyUpdate(latest.url, false, latest.sha256);
  };
}

async function developerBuild() {
  const url = h("input", {
    type: "text",
    placeholder: "https://…/update.json",
    "aria-label": "Link to the update file",
  });
  const sum = h("input", {
    type: "text",
    placeholder: "Optional",
    "aria-label": "sha256 checksum",
  });
  const go = await openDialog({
    title: "Install a developer build",
    body: [
      h(
        "p",
        { class: "muted" },
        "Only install a build from a source you trust. Its signature is not checked.",
      ),
      h("label", { class: "f" }, "Link to the update file"),
      url,
      h(
        "label",
        { class: "f" },
        "Checksum",
        h(
          "small",
          null,
          "The build's sha256, to make sure the download is intact. Leave it blank to skip the check.",
        ),
      ),
      sum,
    ],
    actions: [
      {
        label: "Install",
        run: () => (url.value.trim() ? true : (url.focus(), false)),
      },
    ],
  });
  if (go) applyUpdate(url.value.trim(), true, sum.value.trim() || null);
}

const identity = () =>
  get("/api/version", { timeoutMs: 5000, retries: 0 }).catch(() => null);

async function applyUpdate(url, skipSignatureCheck, sha256) {
  const before = await identity();
  let response;
  try {
    response = await adminCall(
      "/api/update/apply",
      { url, skip_signature_check: skipSignatureCheck, sha256 },
      "The update could not be started.",
    );
  } catch (error) {
    return;
  }
  const log = h("pre", { class: "log", "aria-live": "polite" });
  const bar = h("progress", { value: 0, max: 100 });
  const say = (text) => {
    log.textContent += text + "\n";
    log.scrollTop = log.scrollHeight;
  };
  openDialog({
    title: "Updating",
    body: [
      h(
        "p",
        { class: "muted" },
        h("b", null, "Keep this page open and the machine on."),
        " An update usually takes less than two minutes.",
      ),
      log,
      bar,
    ],
    cancel: null,
  });
  document
    .querySelector("dialog[open]")
    .addEventListener("cancel", (event) => event.preventDefault());

  // The board streams JSON objects back to back, with no newline between
  // them, and one can arrive split across chunks.
  let pending = "";
  const takeMessages = () => {
    let depth = 0;
    let inString = false;
    let escaped = false;
    let start = 0;
    let used = 0;
    for (let i = 0; i < pending.length; i++) {
      const c = pending[i];
      if (inString) {
        if (escaped) escaped = false;
        else if (c === "\\") escaped = true;
        else if (c === '"') inString = false;
      } else if (c === '"') inString = true;
      else if (c === "{" && depth++ === 0) start = i;
      else if (c === "}" && depth > 0 && --depth === 0) {
        try {
          const message = JSON.parse(pending.slice(start, i + 1));
          if (message.log) say(message.log);
          if (message.percent) bar.value = message.percent;
        } catch (error) {
          console.warn("Unreadable update message", error);
        }
        used = i + 1;
      }
    }
    pending = pending.slice(used);
  };

  try {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += decoder.decode(value, { stream: true });
      takeMessages();
    }
  } catch (error) {
    // the stream broke; the board finishes the update by itself
  }
  if (bar.value >= 100) {
    location.reload();
    return;
  }

  // Lost the progress stream before the end. Wait for the board to restart:
  // its boot id changes on every restart, even onto the same version.
  say("Lost the connection to the board.");
  say("The update keeps running on the board. Leave the machine on.");
  say("Waiting for the board to restart…");
  const deadline = Date.now() + 5 * 60 * 1000;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 5000));
    const now = await identity();
    if (!now || !now.version) continue;
    if (
      (before && now.boot_id !== before.boot_id) ||
      (before && now.version !== before.version)
    ) {
      say(`The board restarted on version ${now.version}. Reloading.`);
      location.reload();
      return;
    }
  }
  say(
    "The board has not restarted. The update did not finish: reload the page and try again.",
  );
}
