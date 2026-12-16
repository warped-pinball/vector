// About: what Warped Pinball makes and where to find it.

import { logoUrl } from "../logo.js";
import { h } from "../ui.js";

const link = (href, text, cls) =>
  h("a", { href, target: "_blank", rel: "noopener", class: cls }, text);

// Our newest video (the channel's uploads list starts with it), shown only when YouTube can be reached: a board often
// sits on a network with no way out, and an empty player says nothing.
const VIDEO =
  "https://www.youtube-nocookie.com/embed/videoseries?list=UUJy5AnD-BFx9A55_MMwzmhg";

const SIGNS_OF_YOUTUBE = [
  "https://www.youtube.com/favicon.ico",
  "https://i.ytimg.com/vi/eGVe5E9X-2I/default.jpg",
];

function video() {
  const box = h("section", { class: "video", hidden: true });
  const show = () => {
    if (!box.hidden) return;
    box.append(
      h(
        "p",
        { class: "over" },
        "Our latest video on ",
        link("https://www.youtube.com/@warpedpinball", "YouTube"),
      ),
      h("iframe", {
        src: VIDEO,
        title: "Our newest video",
        loading: "lazy",
        allow: "fullscreen; picture-in-picture; encrypted-media",
        allowfullscreen: true,
        referrerpolicy: "strict-origin-when-cross-origin",
      }),
    );
    box.hidden = false;
  };
  for (const sign of SIGNS_OF_YOUTUBE) {
    const probe = new Image();
    probe.onload = show;
    probe.src = sign;
  }
  return box;
}

export function mount(root) {
  root.append(
    h(
      "div",
      { class: "about" },
      h(
        "section",
        { class: "hero" },
        h("img", { src: logoUrl, alt: "Warped Pinball" }),
        h(
          "div",
          null,
          h("h1", null, "Warped Pinball"),
          h("p", { class: "tag" }, "Own your game"),
          h(
            "p",
            { class: "lead" },
            "That is our mission. ",
            h("b", null, "Own your machine"),
            ", hacked to do more. ",
            h("b", null, "Own your score"),
            ", kept in your game. ",
            h("b", null, "Own it outright"),
            ": buy it once and it is yours.",
          ),
          h(
            "p",
            { class: "cta" },
            link(
              "https://warped-pinball.square.site",
              "Visit the shop",
              "btn primary",
            ),
            link("https://warpedpinball.com", "warpedpinball.com", "btn"),
          ),
        ),
      ),
      video(),
      h("p", { class: "over" }, "What we make"),
      h(
        "section",
        { class: "cols2" },
        h(
          "div",
          null,
          h("h2", null, "Vector"),
          h(
            "p",
            null,
            "The board in this game. It plugs into the machine's own electronics and adds a leaderboard with names, personal bests, tournament mode, saved adjustment profiles and switch diagnostics, all on a page any phone can open. Updates arrive over WiFi.",
          ),
          h(
            "p",
            null,
            link("https://warpedpinball.com/vector.html", "More about Vector"),
            " \u00b7 ",
            link("https://docs.warpedpinball.com", "Documentation"),
            " \u00b7 ",
            link(
              "https://warpedpinball.com/compatibility.html",
              "Is my other game supported?",
            ),
          ),
        ),
        h(
          "div",
          null,
          h("h2", null, "Origin"),
          h(
            "p",
            null,
            "One box that brings every game in a home or arcade together. Players get a profile that follows them from game to game, you run events and tournaments across machines, and a big screen view puts live scores on any TV with our free Android TV and Fire TV apps. Vector games connect to it over your network.",
          ),
          h(
            "p",
            null,
            link("https://warpedpinball.com/origin.html", "More about Origin"),
          ),
        ),
      ),
      h(
        "section",
        { class: "cols2" },
        h(
          "div",
          null,
          h("h2", null, "Get in touch"),
          h(
            "p",
            null,
            "Have an idea, a bug, or a story to share? We would love to hear it. Your feedback shapes what we build next.",
          ),
          h(
            "dl",
            { class: "reach" },
            h(
              "dt",
              null,
              link("https://github.com/warped-pinball/vector/", "GitHub"),
            ),
            h("dd", null, "Report a bug, ask for a feature, read the code"),
            h("dt", null, link("https://discord.gg/eCPxrsusCm", "Discord")),
            h("dd", null, "Talk with us and other owners"),
            h(
              "dt",
              null,
              h("a", { href: "mailto:support@warpedpinball.com" }, "Email"),
            ),
            h("dd", null, "support@warpedpinball.com"),
          ),
          h(
            "p",
            { class: "muted" },
            "Also on ",
            link(
              "https://www.facebook.com/profile.php?id=61582953387700",
              "Facebook",
            ),
            " \u00b7 ",
            link(
              "https://pinside.com/pinball/community/pinsiders/supersonicpin",
              "Pinside",
            ),
            " \u00b7 ",
            link("https://www.youtube.com/@warpedpinball", "YouTube"),
          ),
        ),
        h(
          "div",
          null,
          h("h2", null, "Our team"),
          h(
            "p",
            null,
            "Warped Pinball was built after hours, the result of countless late nights and weekend projects. We are lifelong pinball enthusiasts bringing modern features to the games we love.",
          ),
          h(
            "ul",
            { class: "plain" },
            h(
              "li",
              null,
              h("b", null, "Paul"),
              h(
                "small",
                null,
                " hardware and firmware, hopeless pinball addict",
              ),
            ),
            h(
              "li",
              null,
              h("b", null, "Maxwell"),
              h("small", null, " software"),
            ),
            h(
              "li",
              null,
              h("b", null, "Caroline"),
              h("small", null, " web, social media, logistics"),
            ),
            h(
              "li",
              null,
              h("b", null, "Anna"),
              h("small", null, " graphic design, "),
              link("https://annaem.com", "annaem.com"),
            ),
          ),
        ),
      ),
    ),
  );
}
