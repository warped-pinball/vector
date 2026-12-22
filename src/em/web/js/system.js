// The EM admin page: its own Game setup and Sensors sections in front of
// the shared ones. This file replaces src/common/web/js/system.js in an EM
// build.

import diagnostics from "./admin/diagnostics.js";
import emGame from "./admin/em_game.js";
import emSensors from "./admin/em_sensors.js";
import help from "./admin/help.js";
import machine from "./admin/machine.js";
import network from "./admin/network.js";
import scoreData from "./admin/score_data.js";
import scoring from "./admin/scoring.js";
import updates from "./admin/updates.js";

export const sections = [
  emGame,
  emSensors,
  scoring,
  network,
  updates,
  scoreData,
  diagnostics,
  machine,
  help,
];

export const features = {
  onMachineClaim: false,
  showIp: false,
  importScores: false,
  switchDiagnostics: false,
  memorySnapshot: false,
  romVersion: false,
  rebootGame: false,
};
