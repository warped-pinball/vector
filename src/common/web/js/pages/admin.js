// Admin: every category on one page to scroll through, with a list of them
// alongside that follows along. On a phone the same list is a drawer that
// slides in from the side. Which categories there are comes from
// system.js, so a system with its own (EM) only has to name them there.

import { sections } from "../system.js";
import { glider, h, icon } from "../ui.js";

const phone = matchMedia("(max-width: 720px)");
const calm = matchMedia("(prefers-reduced-motion: reduce)");
let links;
let shade;
let barTitle;
let mark;
let parts; // the <section> of each category, in order
let jumping = 0; // until when a scroll is one we started ourselves

export function mount(root, arg) {
  links = h("nav", { class: "cats", "aria-label": "Settings" });
  mark = glider(links);
  shade = h("div", { class: "shade", onclick: () => drawer(false) });
  barTitle = h("span");
  // phones: a bar that stays at the top, names the category and opens the list
  const bar = h(
    "button",
    {
      class: "catbar",
      "aria-label": "Admin categories",
      onclick: () => drawer(true),
    },
    icon("M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"),
    barTitle,
  );
  const pane = h("div", { class: "pane" }, bar);
  const cleanups = [];
  parts = [];
  for (const section of sections) {
    const dot = h("span", { class: "dot hide", title: "Needs a look" });
    links.append(
      h(
        "a",
        {
          href: `#/admin/${section.id}`,
          "data-id": section.id,
          onclick: () => drawer(false),
        },
        section.title,
        dot,
      ),
    );
    if (section.badge)
      section.badge().then(
        (on) => dot.classList.toggle("hide", !on),
        () => {},
      );
    const part = h(
      "section",
      { "data-id": section.id },
      h("h1", null, section.title),
    );
    parts.push(part);
    pane.append(part);
    cleanups.push(section.render(part));
  }
  root.append(h("div", { class: "settings" }, links, shade, pane));
  const onKey = (event) => event.key === "Escape" && drawer(false);
  addEventListener("keydown", onKey);

  // the list follows the category that has reached the top of the window
  let queued = false;
  const follow = () => {
    queued = false;
    if (Date.now() < jumping) return;
    let at = parts[0];
    for (const part of parts)
      if (part.getBoundingClientRect().top < innerHeight * 0.35) at = part;
    if (current(at.dataset.id))
      history.replaceState(null, "", `#/admin/${at.dataset.id}`);
  };
  const onScroll = () => {
    if (!queued) requestAnimationFrame(follow);
    queued = true;
  };
  addEventListener("scroll", onScroll, { passive: true });

  update(arg, true);
  return () => {
    removeEventListener("scroll", onScroll);
    removeEventListener("keydown", onKey);
    cleanups.forEach((cleanup) => cleanup && cleanup());
  };
}

function drawer(open) {
  links.classList.toggle("open", open);
  shade.classList.toggle("open", open);
}

// Marks a category as the current one. True when that changed.
function current(id) {
  let changed = false;
  for (const link of links.querySelectorAll("a")) {
    const on = link.dataset.id === id;
    if (on && !link.hasAttribute("aria-current")) changed = true;
    if (on) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
    if (on) mark(link);
    if (on) barTitle.textContent = link.firstChild.textContent;
  }
  return changed;
}

export function update(arg, first) {
  const part = parts.find((p) => p.dataset.id === arg);
  current((part || parts[0]).dataset.id);
  if (!part) return window.scrollTo(0, 0);
  jumping = Date.now() + 1000;
  part.scrollIntoView({
    behavior: first || phone.matches || calm.matches ? "auto" : "smooth",
  });
}
