// The page shell: header, navigation, theme, and which page is showing.

import { get, loggedIn, logout, onAuthChange } from "./api.js";
import { board } from "./board.js";
import { logoUrl } from "./logo.js";
import { liveGame } from "./pages/live.js";
import * as about from "./pages/about.js";
import * as admin from "./pages/admin.js";
import * as players from "./pages/players.js";
import * as scores from "./pages/scores.js";
import * as setup from "./pages/setup.js";
import { glider, h, icon, openDialog, recall, remember } from "./ui.js";

const pages = {
  scores: {
    title: "Scores",
    page: scores,
    icon: "M5 3h14v2h3v4a4 4 0 0 1-4 4h-.4A6 6 0 0 1 13 16.9V19h4v2H7v-2h4v-2.1A6 6 0 0 1 6.4 13H6a4 4 0 0 1-4-4V5h3zm0 4H4v2a2 2 0 0 0 1 1.7zm14 3.700A2 2 0 0 0 20 9V7h-1z",
  },
  players: {
    title: "Players",
    page: players,
    icon: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8m0 2c-3.3 0-7 1.600-7 4v3h14v-3c0-2.400-3.700-4-7-4m7.500-2a3.500 3.500 0 1 0-1.200-6.800 6 6 0 0 1 0 6.600q.6.2 1.200.2m1.400 2.200c1.300.9 2.100 2.200 2.100 3.800v3h2v-3c0-1.900-2-3.300-4.100-3.800",
  },
  about: {
    title: "About",
    page: about,
    icon: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20m1 15h-2v-6h2zm0-8h-2V7h2z",
  },
  admin: {
    title: "Admin",
    page: admin,
    icon: "M4 7h9.2a3 3 0 0 0 5.600 0H20V5h-1.2a3 3 0 0 0-5.6 0H4zm0 12h1.2a3 3 0 0 0 5.600 0H20v-2h-9.2a3 3 0 0 0-5.6 0H4zm0-6h7.2a3 3 0 0 0 5.600 0H20v-2h-3.2a3 3 0 0 0-5.6 0H4z",
  },
};

//
// Shell
//
const gameName = h("span", { class: "game" });
const swapCount = h("span");
const swap = h(
  "button",
  {
    class: "swap hide",
    "aria-label": "Switch to another game",
    "aria-haspopup": "true",
    onclick: () => menu.classList.toggle("hide"),
  },
  icon("M7 4 3 8l4 4V9h10V7H7zm10 8v3H7v2h10v3l4-4z"),
  swapCount,
);
const menu = h("div", { class: "menu hide" });
const nav = h("nav", { class: "tabs", "aria-label": "Pages" });
for (const [key, { title, icon: path }] of Object.entries(pages)) {
  nav.append(h("a", { href: `#/${key}`, "data-page": key }, icon(path), title));
}
const navMark = glider(nav, "line");
const out = (href, text) =>
  h("a", { href, target: "_blank", rel: "noopener" }, text);
// Every page ends with the maker's mark, a few links and the version.
const footerVersion = h("small");
const footer = h(
  "footer",
  { class: "foot wrap" },
  h(
    "a",
    { class: "mark", href: "#/about" },
    h("img", { src: logoUrl, alt: "Warped Pinball" }),
  ),
  h(
    "span",
    null,
    h("a", { href: "#/admin/help" }, "Help"),
    out("https://docs.warpedpinball.com", "Documentation"),
    out("https://discord.gg/eCPxrsusCm", "Discord"),
    out(
      "https://github.com/warped-pinball/vector/issues/new/choose",
      "Report a bug",
    ),
    out("https://warped-pinball.square.site", "Shop"),
  ),
  footerVersion,
);
const logoutButton = h(
  "button",
  {
    class: "icon-btn",
    "aria-label": "Log out",
    title: "Log out",
    onclick: logout,
  },
  icon(
    "M17 7l-1.4 1.400L18.200 11H8v2h10.2l-2.6 2.600L17 17l5-5zM4 5h8V3H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h8v-2H4z",
  ),
);
const themeButton = h("button", {
  class: "icon-btn",
  "aria-label": "Light or dark theme",
  title: "Light or dark theme",
});
themeButton.innerHTML =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 3.5a8.5 8.5 0 0 1 0 17z"/></svg>';
themeButton.onclick = () =>
  setTheme(
    document.documentElement.dataset.theme === "dark" ? "light" : "dark",
  );

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  remember("theme", theme);
}
document.documentElement.dataset.theme = recall("theme") || "dark";

// The line shown while the board does not answer. Its dots keep moving so
// it is plain the page is still trying, and the button tries right away.
const askBoard = () => get("/api/version", { retries: 0, timeoutMs: 4000 });
const tryNow = h(
  "button",
  {
    class: "link",
    type: "button",
    onclick: async () => {
      tryNow.disabled = true;
      await askBoard().catch(() => {});
      tryNow.disabled = false;
    },
  },
  "Try now",
);
const lost = h(
  "p",
  { class: "lost hide", role: "status" },
  h(
    "span",
    null,
    "Can't reach the board. Trying again",
    h("span", { class: "dots", "aria-hidden": "true" }),
  ),
  tryNow,
);
const main = h("main", { class: "wrap" });
document
  .getElementById("app")
  .append(
    h(
      "header",
      { class: "top" },
      h(
        "div",
        { class: "wrap" },
        gameName,
        swap,
        menu,
        h("span", { class: "spacer" }),
        nav,
        logoutButton,
        themeButton,
      ),
    ),
    lost,
    main,
    footer,
  );
document.head.append(h("link", { rel: "icon", href: logoUrl }));

document.addEventListener("board", () => {
  footerVersion.textContent = board.version ? `Vector ${board.version}` : "";
});

// A board that stops answering: say so, keep asking, and pick up where the
// page was once it is back. A board that restarted meanwhile may be running
// another version, so the page is loaded again from it.
let asking = 0;
document.addEventListener("reach", async ({ detail: reachable }) => {
  if (board.apMode) return; // setup ends with the board leaving this network
  lost.classList.toggle("hide", reachable);
  clearInterval(asking);
  if (!reachable) {
    asking = setInterval(() => askBoard().catch(() => {}), 3000);
    return;
  }
  if (document.querySelector("dialog[open]")) return; // an update watches its own restart
  const { boot_id: bootId } = await get("/api/version").catch(() => ({}));
  if (board.bootId && bootId && bootId !== board.bootId) location.reload();
  else if (current) {
    if (current.cleanup) current.cleanup();
    current = null;
    show();
  }
});

// The header steps aside while the page is scrolled down and comes back as
// soon as it is scrolled up, so it is never a long way off.
let scrolledTo = 0;
addEventListener(
  "scroll",
  () => {
    const y = Math.max(0, scrollY);
    if (Math.abs(y - scrolledTo) < 4) return;
    document.documentElement.classList.toggle(
      "headless",
      y > scrolledTo && y > 64,
    );
    scrolledTo = y;
  },
  { passive: true },
);

const showLogout = () => logoutButton.classList.toggle("hide", !loggedIn());
onAuthChange(showLogout);
showLogout();

document.addEventListener("click", (event) => {
  if (!swap.contains(event.target) && !menu.contains(event.target))
    menu.classList.add("hide");
});

//
// Routing: /#/admin/network. Links from before the redesign (/?page=admin)
// still land on the right page.
//
let current = null; // { key, cleanup }

function route() {
  const [key, arg] = location.hash.replace(/^#\/?/, "").split("/");
  if (board.apMode) return { key: "setup", page: setup, title: "Setup" };
  return {
    key: pages[key] ? key : "scores",
    arg,
    ...(pages[key] || pages.scores),
  };
}

function show() {
  const { key, arg, page, title } = route();
  if (current && current.key === key && page.update) {
    page.update(arg); // same page, another part of it
  } else {
    if (current && current.cleanup) current.cleanup();
    main.replaceChildren();
    window.scrollTo(0, 0);
    current = { key, cleanup: page.mount(main, arg) };
  }
  for (const link of nav.querySelectorAll("a")) {
    if (link.dataset.page === key) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  navMark(nav.querySelector("[aria-current]"));
  document.title = board.name ? `${board.name} | ${title}` : title;
}

//
// Other boards on the network
//
async function loadPeers() {
  board.peers = await get("/api/network/peers");
  const others = Object.entries(board.peers).filter(([, peer]) => !peer.self);
  const self = Object.values(board.peers).find((peer) => peer.self);
  if (self && self.name) board.name = self.name;
  gameName.textContent = board.name;
  swap.classList.toggle("hide", !others.length);
  swapCount.textContent = `${others.length + 1} games`;
  menu.replaceChildren(
    h("p", { class: "eyebrow" }, "Games on this network"),
    h(
      "a",
      { "aria-current": "true" },
      board.name,
      h("small", null, "this game"),
    ),
    // a link opens the other game on the page showing here
    ...others
      .sort(([, a], [, b]) => a.name.localeCompare(b.name))
      .map(([ip, peer]) =>
        h(
          "a",
          {
            href: `http://${ip}/`,
            onclick: (event) =>
              (event.currentTarget.href = `http://${ip}/${location.hash}`),
          },
          peer.name,
        ),
      ),
  );
  document.title =
    document.title.includes("|") || !board.name
      ? document.title
      : `${board.name} | ${document.title}`;
}

// Faults the board found in its own installation. A fault can carry a link.
async function checkFaults() {
  const faults = await get("/api/fault");
  if (!faults.length) return;
  const list = h("ul", { class: "faults" });
  for (const fault of faults) {
    const item = h("li");
    fault.split(/(https?:\/\/[^\s)]+)/).forEach((part, i) => {
      item.append(
        i % 2
          ? h("a", { href: part, target: "_blank", rel: "noopener" }, part)
          : part,
      );
    });
    list.append(item);
  }
  openDialog({
    title: "Installation problems found",
    body: [
      h(
        "p",
        { class: "muted" },
        "Warped Pinball features may not work until these are fixed, and some problems can make the machine malfunction if left alone. ",
        h(
          "a",
          {
            href: "https://warpedpinball.com/warped-pinball-user-support/",
            target: "_blank",
            rel: "noopener",
          },
          "How to fix them",
        ),
      ),
      list,
    ],
    cancel: "Continue anyway",
  });
}

async function start() {
  const old = new URLSearchParams(location.search).get("page");
  if (old) history.replaceState(null, "", `/#/${old}`);

  try {
    const mode = await get("/api/in_ap_mode");
    board.apMode = mode.in_ap_mode;
    // never the passwords themselves, only whether one is saved
    board.saved = {
      wifi: !!mode.wifi_password_set,
      admin: !!mode.vector_password_set,
    };
  } catch (error) {
    console.warn(error);
  }
  if (board.apMode) {
    nav.classList.add("hide");
    footer.classList.add("hide"); // setup has no internet to follow its links
    gameName.textContent = "Warped Pinball";
    show();
    return;
  }
  window.addEventListener("hashchange", show);
  liveGame(); // watched from now on, whichever page is up
  show();
  get("/api/version")
    .then((v) => {
      board.version = v.version;
      board.bootId = v.boot_id;
      document.dispatchEvent(new Event("board"));
    })
    .catch(console.warn);
  const peers = () => loadPeers().catch(console.warn);
  peers().then(async () => {
    if (!board.name) {
      board.name = await (await fetch("/api/game/name")).text();
      gameName.textContent = board.name;
    }
  });
  setInterval(peers, 60000);
  checkFaults().catch(console.warn);
}

start();
