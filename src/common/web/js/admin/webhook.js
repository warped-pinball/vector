// The webhook part of the Network section: where the board sends its events,
// how the last send went, and a dialog to set the address and secret.

import { adminCall, loggedIn } from "../api.js";
import { confirmAction, h, openDialog, passwordField, setting } from "../ui.js";

const DOCS = "https://docs.warpedpinball.com/webhooks/";
const MAX_URL = 128; // characters after the //, as the board allows
const MAX_SECRET = 32;

// What /api/webhook/status says, in a line.
function describe(data) {
  if (!data.url) return "Off";
  let text = `Sending to ${data.url}. `;
  if (data.last_error) text += `Last attempt failed: ${data.last_error}.`;
  else if (data.last_status != null)
    text += `Last attempt: HTTP ${data.last_status}.`;
  else text += "Nothing sent yet.";
  if (data.queued > 0) text += ` ${data.queued} waiting.`;
  return text;
}

export function webhook() {
  const line = h("span", { role: "status" });
  const controls = h("div", { class: "inline" });
  let current = null; // the last status read, null until one is

  // The status needs the password, so it is read on its own only when the
  // admin is already signed in, and otherwise on request.
  async function check() {
    line.textContent = "Checking…";
    try {
      current = await (
        await adminCall(
          "/api/webhook/status",
          undefined,
          "The webhook status could not be read.",
        )
      ).json();
    } catch (error) {
      current = null;
    }
    show();
  }

  function show() {
    if (!current) {
      line.textContent = "Sign in to see where events go.";
      controls.replaceChildren(h("button", { onclick: check }, "Check"));
      return;
    }
    line.textContent = describe(current);
    controls.replaceChildren(
      h("button", { onclick: edit }, current.url ? "Change" : "Set up"),
    );
    if (current.url)
      controls.append(
        h("button", { class: "danger", onclick: turnOff }, "Turn off"),
      );
  }

  async function edit() {
    const url = h("input", {
      type: "url",
      value: (current && current.url) || "",
      placeholder: "http://example.com/hook",
      maxLength: MAX_URL + 8,
      "aria-label": "Webhook address",
    });
    const secret = passwordField({
      maxLength: MAX_SECRET,
      autocomplete: "off",
      "aria-label": "Webhook secret",
    });
    // An original Pico W does not have the memory for a TLS connection.
    const warning = h(
      "p",
      { class: "caution", role: "status" },
      "This board is built on the original Pico W, which does not have the memory for https://. Messages to an https:// address will almost always fail. Use an http:// address. The webhook guide lists ways to reach a service that only takes https://.",
    );
    const warn = () => {
      warning.hidden =
        current.https !== false || !/^\s*https:/i.test(url.value);
    };
    url.oninput = warn;
    warn();
    const saved = await openDialog({
      title: "Webhook",
      body: [
        h(
          "label",
          { class: "f" },
          "Address",
          h(
            "small",
            null,
            "Use an http:// address if your receiver accepts one. It is much lighter on the board than https://, and requests are signed either way.",
          ),
        ),
        url,
        warning,
        h(
          "label",
          { class: "f" },
          "Secret",
          h(
            "small",
            null,
            `Every request is signed with it. Up to ${MAX_SECRET} characters.`,
          ),
        ),
        secret.field,
      ],
      actions: [
        {
          label: "Save",
          run: async () => {
            if (!url.value.trim() || !secret.input.value) {
              (url.value.trim() ? secret.input : url).focus();
              return false;
            }
            try {
              await adminCall(
                "/api/webhook/target",
                { url: url.value.trim(), secret: secret.input.value },
                "That webhook could not be saved. Check the address and secret.",
              );
            } catch (error) {
              return false;
            }
          },
        },
      ],
    });
    if (saved) check();
  }

  async function turnOff() {
    const sure = await confirmAction(
      "Turn off the webhook?",
      "The board stops sending events and forgets the address and secret.",
      "Turn off",
      true,
    );
    if (!sure) return;
    try {
      await adminCall(
        "/api/webhook/target",
        { enable: false },
        "The webhook could not be turned off.",
      );
      check();
    } catch (error) {}
  }

  if (loggedIn()) check();
  else show();

  return [
    h("h2", null, "Webhook"),
    h(
      "p",
      { class: "muted" },
      "Sends board events to an address of your choice: startups, faults, games played, adjustment and setting changes, switch health, software updates and a daily heartbeat. Off unless you set it. ",
      h(
        "a",
        { href: DOCS, target: "_blank", rel: "noopener" },
        "How webhooks work",
      ),
    ),
    setting("Status", line, controls),
  ];
}
