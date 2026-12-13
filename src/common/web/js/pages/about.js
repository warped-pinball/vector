// About: who makes this, help, and where to ask.

import { board } from "../board.js";
import { logoUrl } from "../logo.js";
import { h } from "../ui.js";

const link = (href, text) =>
  h("a", { href, target: "_blank", rel: "noopener" }, text);
const help = (question, ...answer) =>
  h("details", null, h("summary", null, question), answer);

export function mount(root) {
  const version = h("p", { class: "muted" });
  const showVersion = () =>
    (version.textContent = board.version ? `Vector ${board.version}` : "");
  showVersion();
  document.addEventListener("board", showVersion);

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
        ),
      ),
      h(
        "section",
        { class: "cols2" },
        h(
          "div",
          null,
          h("h2", null, "Help"),
          help(
            "Finding this machine on your network",
            h(
              "p",
              null,
              "From any Vector page, the games button next to the game name lists every Vector on your network. A game that just started can take about 30 seconds to appear.",
            ),
            h(
              "p",
              null,
              "With “Show address on the machine” on, an idle game shows its address on the display about every 30 seconds. On System 9 it appears in the player scores.",
            ),
            h(
              "p",
              null,
              "Your router's device list shows each board under a name starting with WP-. Giving the board a fixed address there keeps it the same after a restart.",
            ),
          ),
          help(
            "Getting back to setup (AP mode)",
            h(
              "ol",
              null,
              h(
                "li",
                null,
                "Power off the pinball machine and wait for the lights on the Vector board to go out.",
              ),
              h(
                "li",
                null,
                "Hold the small button that is ",
                h("u", null, "not"),
                " labeled BOOTSEL and power the machine on.",
              ),
              h(
                "li",
                null,
                "Let go when the light next to the button starts flashing.",
              ),
              h(
                "li",
                null,
                "Join the WiFi network named “Warped Pinball”. The setup page opens by itself.",
              ),
            ),
            h(
              "p",
              null,
              "The setup page also shows the last address this board had, which usually still works after a restart.",
            ),
          ),
          help(
            "Resetting the admin password",
            h(
              "p",
              null,
              "Go back to setup with the steps above and type a new admin password there.",
            ),
          ),
          help(
            "Is my game supported?",
            h(
              "p",
              null,
              "Search the ",
              link(
                "https://warpedpinball.com/compatibility.html",
                "compatibility list",
              ),
              " on our site. If your ROM is not there, ask us: we may be able to add it.",
            ),
          ),
        ),
        h(
          "div",
          null,
          h("h2", null, "Get in touch"),
          h(
            "p",
            { class: "muted" },
            "An idea, a bug, a story? We would love to hear it, and we answer as fast as an after-hours project can.",
          ),
          h(
            "ul",
            { class: "plain" },
            h(
              "li",
              null,
              link("https://discord.gg/eCPxrsusCm", "Ask on Discord"),
              h("small", null, " the fastest way to reach us and other owners"),
            ),
            h(
              "li",
              null,
              link(
                "https://github.com/warped-pinball/vector/issues/new/choose",
                "Report a bug or request a feature",
              ),
            ),
            h(
              "li",
              null,
              link("https://warpedpinball.com", "warpedpinball.com"),
            ),
            h(
              "li",
              null,
              link(
                "https://pinside.com/pinball/community/pinsiders/supersonicpin",
                "Pinside",
              ),
              " · ",
              link(
                "https://www.facebook.com/profile.php?id=61582953387700",
                "Facebook",
              ),
              " · ",
              link("https://www.youtube.com/@warpedpinball", "YouTube"),
              " · ",
              link("https://github.com/warped-pinball/vector/", "GitHub"),
            ),
          ),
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
      version,
    ),
  );
  return () => document.removeEventListener("board", showVersion);
}
