// The classic admin page: the shared sections without Adjustments. Classic
// Bally and Stern games keep their settings on mechanical switches, so
// adjustment profiles will never apply to them. This file replaces
// src/common/web/js/system.js in a classic build.

import diagnostics from "./admin/diagnostics.js";
import help from "./admin/help.js";
import machine from "./admin/machine.js";
import network from "./admin/network.js";
import scoreData from "./admin/score_data.js";
import scoring from "./admin/scoring.js";
import updates from "./admin/updates.js";

export const sections = [
  scoring,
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
  rebootGame: true,
};
