// What this system's admin page is made of. A system that differs (EM)
// has its own copy of this file in src/<system>/web/js/, which the build
// lays over this one.

import adjustments from "./admin/adjustments.js";
import diagnostics from "./admin/diagnostics.js";
import formats from "./admin/formats.js";
import help from "./admin/help.js";
import machine from "./admin/machine.js";
import network from "./admin/network.js";
import scoreData from "./admin/score_data.js";
import scoring from "./admin/scoring.js";
import updates from "./admin/updates.js";

export const sections = [
  scoring,
  formats,
  adjustments,
  network,
  updates,
  scoreData,
  diagnostics,
  machine,
  help,
];

// Parts of the shared sections that only some systems have.
export const features = {
  onMachineClaim: true,
  showIp: true,
  importScores: true,
  switchDiagnostics: true,
  memorySnapshot: true,
  romVersion: true,
  rebootGame: true,
};
