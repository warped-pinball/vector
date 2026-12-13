// What the pages know about this board. Filled in by app.js at start.

import { get } from "./api.js";

export const board = {
  name: "", // the game's name
  version: "",
  bootId: 0,
  apMode: false,
  peers: {}, // other boards on the network, by address
};

// Every setting the admin page shows, in one request shared by the sections
// that are drawn together.
let asked = null;
export const settings = () =>
  (asked =
    asked ||
    get("/api/settings").finally(() => setTimeout(() => (asked = null), 2000)));
