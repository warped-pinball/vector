// About: what Warped Pinball makes and where to find it.

import { logoUrl } from "../logo.js";
import { h } from "../ui.js";

const link = (href, text, cls) =>
  h("a", { href, target: "_blank", rel: "noopener", class: cls }, text);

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
          h("p", { class: "eyebrow" }, "Own your game"),
          h(
            "p",
            { class: "lead" },
            "Modern features for classic games, built to outlast them by lifelong pinball people after hours. No subscriptions.",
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
          h("h2", null, "Say hello"),
          h(
            "p",
            null,
            "An idea, a bug, a story about your game? We would love to hear it.",
          ),
          h(
            "ul",
            { class: "plain" },
            h(
              "li",
              null,
              link("https://discord.gg/eCPxrsusCm", "Discord"),
              h("small", null, " the fastest way to reach us and other owners"),
            ),
            h(
              "li",
              null,
              link(
                "https://pinside.com/pinball/community/pinsiders/supersonicpin",
                "Pinside",
              ),
              " \u00b7 ",
              link(
                "https://www.facebook.com/profile.php?id=61582953387700",
                "Facebook",
              ),
              " \u00b7 ",
              link("https://www.youtube.com/@warpedpinball", "YouTube"),
              " \u00b7 ",
              link("https://github.com/warped-pinball/vector/", "GitHub"),
            ),
          ),
        ),
        h(
          "div",
          null,
          h("h2", null, "The team"),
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
