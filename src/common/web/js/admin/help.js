// Help: the questions owners ask most, and where to ask the rest.

import { h } from "../ui.js";

const link = (href, text) =>
  h("a", { href, target: "_blank", rel: "noopener" }, text);
const help = (question, ...answer) =>
  h("details", null, h("summary", null, question), answer);

export default {
  id: "help",
  title: "Help",
  render(pane) {
    pane.append(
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
      help(
        "Something else",
        h(
          "ul",
          { class: "links" },
          h(
            "li",
            null,
            link(
              "https://github.com/warped-pinball/vector/issues/new/choose",
              "GitHub",
            ),
          ),
          h("li", null, link("https://discord.gg/eCPxrsusCm", "Discord")),
          h(
            "li",
            null,
            h("a", { href: "mailto:support@warpedpinball.com" }, "Email"),
          ),
          h(
            "li",
            null,
            link(
              "https://www.facebook.com/profile.php?id=61582953387700",
              "Facebook",
            ),
          ),
          h(
            "li",
            null,
            link(
              "https://pinside.com/pinball/community/pinsiders/supersonicpin",
              "Pinside",
            ),
          ),
          h(
            "li",
            null,
            link("https://www.youtube.com/@warpedpinball", "YouTube"),
          ),
        ),
      ),
    );
  },
};
