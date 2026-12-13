// Talking to the board: fetch with a timeout and retries, and the admin login.

import { hmacHex } from "./sha256.js";
import { h, openDialog, toast } from "./ui.js";

// fetch() for a Pico on WiFi, where packets get dropped and a connection
// sometimes goes half open. The timeout covers the wait for the response
// headers only, so a long streamed body (update progress) is not cut off.
// Network errors, timeouts and 5xx answers are retried; pass retries > 0 only
// for requests that are safe to repeat.
// Whether the board is answering at all. app.js shows a line while it is
// not, and brings the page back when it is again.
let reachable = true;
function reached(now) {
  if (now === reachable) return;
  reachable = now;
  document.dispatchEvent(new CustomEvent("reach", { detail: now }));
}

async function fetchWithTimeout(url, options, timeoutMs, retries) {
  let lastError;
  for (let attempt = 0; attempt <= retries; attempt++) {
    if (attempt) {
      await new Promise((r) =>
        setTimeout(r, 500 * 2 ** (attempt - 1) * (0.5 + Math.random())),
      );
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, {
        ...options,
        signal: controller.signal,
      });
      if (response.status >= 500 && attempt < retries) {
        lastError = new Error(`${url} returned ${response.status}`);
        lastError.status = response.status;
        continue;
      }
      reached(true);
      return response;
    } catch (error) {
      lastError =
        error.name === "AbortError" ? new Error(`${url} timed out`) : error;
    } finally {
      clearTimeout(timer);
    }
  }
  if (!lastError.status) reached(false); // no answer at all, not a bad one
  throw lastError;
}

//
// Admin login. The password never leaves the browser: each authenticated
// request is signed with it, over a one-time challenge from the board.
//
let sessionPassword = null;
const authListeners = [];

export const loggedIn = () =>
  sessionPassword !== null || localStorage.getItem("password") !== null;

export function onAuthChange(listener) {
  authListeners.push(listener);
}

export function logout() {
  sessionPassword = null;
  localStorage.removeItem("password");
  authListeners.forEach((listener) => listener());
}

async function getPassword() {
  const known = sessionPassword ?? localStorage.getItem("password");
  if (known !== null) return known;
  const input = h("input", {
    type: "password",
    placeholder: "Admin password",
    "aria-label": "Admin password",
    autocomplete: "current-password",
  });
  const stay = h("input", {
    type: "checkbox",
    class: "switch",
    role: "switch",
  });
  const form = h(
    "form",
    { method: "dialog" },
    input,
    h("label", { class: "check" }, stay, "Stay logged in on this device"),
  );
  const entered = await openDialog({
    title: "Admin password",
    body: form,
    actions: [{ label: "Log in", run: () => input.value.trim() }],
  });
  if (entered === null) return null;
  sessionPassword = entered;
  if (stay.checked) localStorage.setItem("password", entered);
  authListeners.forEach((listener) => listener());
  return entered;
}

// Sends a request and returns the Response. `data` makes it a POST. GETs are
// retried, POSTs are not: one that timed out may already have been applied.
export async function request(
  url,
  { data, auth = false, timeoutMs = 15000, retries } = {},
) {
  const headers = { "Content-Type": "application/json" };
  const body = data === undefined ? undefined : JSON.stringify(data);
  if (auth) {
    const password = await getPassword();
    if (password === null) throw new Error("Cancelled");
    const { challenge } = await get("/api/auth/challenge");
    const target = new URL(url, location.origin);
    headers["X-Auth-challenge"] = challenge;
    headers["X-Auth-HMAC"] = hmacHex(
      password,
      challenge + target.pathname + target.search + (body || ""),
    );
  }
  // a challenge works once, so a signed request cannot be resent as it is
  if (retries === undefined) retries = body || auth ? 0 : 2;
  const response = await fetchWithTimeout(
    url,
    { method: body ? "POST" : "GET", headers, body },
    timeoutMs,
    retries,
  );
  if (auth && response.status === 401) {
    logout();
    toast("That password was not accepted.", true);
  }
  return response;
}

async function checked(url, options) {
  const response = await request(url, options);
  if (!response.ok) {
    let reason = "";
    try {
      reason = (await response.text()).slice(0, 200);
    } catch (error) {}
    const failure = new Error(`${url}: ${response.status} ${reason}`);
    failure.status = response.status;
    throw failure;
  }
  return response;
}

export async function get(url, options) {
  return (await checked(url, options)).json();
}

// POSTs `data` and returns the Response; throws unless the board said OK.
export function post(url, data = {}, options) {
  return checked(url, { ...options, data });
}

// Something an admin does: a signed request (a POST when there is `data`),
// with a message if it fails. Resolves with the Response.
export async function adminCall(
  url,
  data,
  failed = "That did not work. Try again.",
) {
  try {
    return await checked(url, { data, auth: true });
  } catch (error) {
    if (error.status !== 401 && error.message !== "Cancelled")
      toast(failed, true);
    throw error;
  }
}
