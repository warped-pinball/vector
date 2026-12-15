// What the pages know about this board. Filled in by app.js at start.

export const board = {
  name: "", // the game's name
  version: "",
  bootId: 0,
  apMode: false,
  saved: { wifi: false, admin: false }, // in setup: which passwords the board has
  peers: {}, // other boards on the network, by address
};
