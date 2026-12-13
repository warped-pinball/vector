// Admin: a list of categories and the one that is open. Which categories
// there are comes from system.js, so a system with its own (EM) only has to
// name them there.

import { sections } from "../system.js";
import { h } from "../ui.js";

const phone = matchMedia("(max-width: 720px)");
let pane;
let links;
let list;
let cleanup;

export function mount(root, arg) {
  links = h("nav", { class: "cats", "aria-label": "Settings" });
  list = h("div", { class: "catlist" });
  pane = h("div", { class: "pane" });
  for (const section of sections) {
    const dot = h("span", { class: "dot hide", title: "Needs a look" });
    links.append(
      h(
        "a",
        { href: `#/admin/${section.id}`, "data-id": section.id },
        section.title,
        dot,
      ),
    );
    list.append(
      h(
        "a",
        { href: `#/admin/${section.id}` },
        h(
          "div",
          null,
          h("b", null, section.title),
          h("small", null, section.blurb),
        ),
      ),
    );
    if (section.badge)
      section.badge().then(
        (on) => dot.classList.toggle("hide", !on),
        () => {},
      );
  }
  root.append(h("div", { class: "settings" }, links, list, pane));
  update(arg);
  return () => cleanup && cleanup();
}

export function update(arg) {
  if (cleanup) cleanup();
  cleanup = null;
  // a phone with no category chosen shows the list of them
  const section =
    sections.find((s) => s.id === arg) || (phone.matches ? null : sections[0]);
  list.classList.toggle("hide", !!section);
  pane.replaceChildren();
  for (const link of links.children) {
    if (section && link.dataset.id === section.id)
      link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (!section) return;
  pane.append(
    h("a", { class: "back", href: "#/admin" }, "‹ Admin"),
    h("h1", null, section.title),
  );
  cleanup = section.render(pane);
  window.scrollTo(0, 0);
}
