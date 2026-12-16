//
// Settings
//

// Tournament Mode
async function tournamentModeToggle() {
  const response = await window.smartFetch(
    "/api/settings/get_tournament_mode",
    null,
    false,
  );
  const data = await response.json();

  const tournamentModeToggle = await window.waitForElementById(
    "tournament-mode-toggle",
  );

  tournamentModeToggle.checked = data["tournament_mode"];
  tournamentModeToggle.disabled = false;

  // add event listener to update the setting when the checkbox is changed
  tournamentModeToggle.addEventListener("change", async () => {
    const data = { tournament_mode: tournamentModeToggle.checked ? 1 : 0 };
    await window.smartFetch("/api/settings/set_tournament_mode", data, true);
  });
}

// Score claim methods
async function getScoreClaimMethods() {
  const response = await window.smartFetch(
    "/api/settings/get_claim_methods",
    null,
    false,
  );
  const data = await response.json();

  const onMachineToggle = await window.waitForElementById("on-machine-toggle");
  const webUIToggle = await window.waitForElementById("web-ui-toggle");

  onMachineToggle.checked = data["on-machine"];
  onMachineToggle.disabled = false;

  webUIToggle.checked = data["web-ui"];
  webUIToggle.disabled = false;

  // Helper function to add event listener to claim method toggle
  function addClaimMethodToggleListener(toggle) {
    toggle.addEventListener("change", async () => {
      const data = {
        "on-machine": onMachineToggle.checked ? 1 : 0,
        "web-ui": webUIToggle.checked ? 1 : 0,
      };
      await window.smartFetch("/api/settings/set_claim_methods", data, true);
    });
  }

  // Apply listener to both toggles
  addClaimMethodToggleListener(onMachineToggle);
  addClaimMethodToggleListener(webUIToggle);
}

async function getShowIP() {
  const response = await window.smartFetch(
    "/api/settings/get_show_ip",
    null,
    false,
  );
  const data = await response.json();

  const showIPToggle = await window.waitForElementById("show-ip-toggle");

  showIPToggle.checked = data["show_ip"];
  showIPToggle.disabled = false;

  // add event listener to update the setting when the checkbox is changed
  showIPToggle.addEventListener("change", async () => {
    const data = { show_ip: showIPToggle.checked ? 1 : 0 };
    await window.smartFetch("/api/settings/set_show_ip", data, true);
  });
}

// Ball search count and tilt warnings (titles with those addresses in their config)
async function loadBallSearch() {
  const response = await window.smartFetch("/api/ball_search", null, false);
  if (!response.ok) return;
  const data = await response.json();
  const section = await window.waitForElementById("ball-search-section");
  const count = document.getElementById("ball-search-count");
  const tilt = document.getElementById("tilt-warnings");
  if (data.searches == null && data.tilt_warnings == null) return;
  section.classList.remove("hide");
  count.textContent = data.searches ?? "not available";

  document.getElementById("ball-search-reset").onclick = async () => {
    await window.smartFetch("/api/ball_search/reset", null, true, {
      retries: 0,
    });
    count.textContent = 0;
  };

  if (data.tilt_warnings == null) return;
  document.getElementById("tilt-warnings-label").classList.remove("hide");
  tilt.value = data.tilt_warnings;
  tilt.onchange = async () => {
    const payload = { warnings: Number(tilt.value), every_ball: true };
    await window.smartFetch("/api/tilt/warnings", payload, true);
  };
}

async function loadSwitchDiagnostics() {
  const grid = await window.waitForElementById("switch-diagnostics-grid");
  grid.textContent = "Loading switch diagnostics...";
  const infoPanel = await window.waitForElementById("switch-info-panel");
  const infoContent = await window.waitForElementById("switch-info-content");
  const refreshButton = await window.waitForElementById(
    "switch-diagnostics-refresh",
  );
  const cellSizePx = 40;

  if (infoPanel) infoPanel.classList.remove("hide");

  if (refreshButton) refreshButton.disabled = true;

  const existingTooltip = document.getElementById("switch-tooltip");
  if (existingTooltip) existingTooltip.remove();

  const tooltip = document.createElement("div");
  tooltip.id = "switch-tooltip";
  tooltip.className = "switch-tooltip";
  document.body.appendChild(tooltip);

  const buildSwitchInfoLines = (details) => {
    const lines = [`Row: ${details.row}`, `Column: ${details.col}`];

    lines.push(`Value: ${details.value}`);

    if (details.label) {
      lines.push(`Label: ${details.label}`);
    }

    return lines;
  };

  const renderInfo = (details) => {
    if (!details || !details.present) {
      infoContent.textContent = "Click a switch with data to see its details.";
      return;
    }

    const lines = buildSwitchInfoLines(details);

    infoContent.innerHTML = "";
    lines.forEach((line) => {
      const div = document.createElement("div");
      div.className = "switch-info-line";
      div.textContent = line;
      infoContent.appendChild(div);
    });
  };

  renderInfo();

  const hideTooltip = () => {
    tooltip.style.display = "none";
  };

  const showTooltip = (details, event) => {
    if (!details.present) return;

    const lines = buildSwitchInfoLines(details);

    tooltip.innerHTML = "";
    lines.forEach((line) => {
      const div = document.createElement("div");
      div.className = "switch-info-line";
      div.textContent = line;
      tooltip.appendChild(div);
    });

    const offset = 12;
    const { clientX, clientY } = event;
    tooltip.style.left = `${clientX + offset}px`;
    tooltip.style.top = `${clientY + offset}px`;
    tooltip.style.display = "block";
  };

  try {
    const response = await window.smartFetch(
      "/api/diagnostics/switches",
      null,
      false,
    );

    if (!response.ok) {
      throw new Error(`Switch diagnostics request failed: ${response.status}`);
    }

    const payload = await response.json();

    const switches = Array.isArray(payload) ? payload : payload?.switches ?? [];

    if (!Array.isArray(switches) || switches.length === 0) {
      const unsupportedMessage =
        "Switch diagnostics are not yet supported for this title.";
      grid.textContent = unsupportedMessage;
      if (infoPanel) infoPanel.classList.add("hide");
      return;
    }

    const switchMap = new Map();
    let maxRow = 0;
    let maxCol = 0;

    switches.forEach((entry) => {
      if (!entry || entry.row == null || entry.col == null) return;
      switchMap.set(`${entry.row}-${entry.col}`, entry);
      maxRow = Math.max(maxRow, entry.row);
      maxCol = Math.max(maxCol, entry.col);
    });

    // If all entries were filtered out or no valid grid dimensions were found,
    // treat this the same as an unsupported/empty switch diagnostics case.
    if (switchMap.size === 0 || maxRow === 0 || maxCol === 0) {
      const unsupportedMessage =
        "Switch diagnostics are not yet supported for this title.";
      grid.textContent = unsupportedMessage;
      if (infoPanel) infoPanel.classList.add("hide");
      return;
    }
    grid.innerHTML = "";
    grid.setAttribute("role", "grid");
    grid.style.gridTemplateColumns = `auto repeat(${maxCol}, ${cellSizePx}px)`;
    grid.style.gridTemplateRows = `auto repeat(${maxRow}, ${cellSizePx}px)`;

    // Top-left spacer
    const spacer = document.createElement("div");
    spacer.classList.add("switch-header");
    spacer.setAttribute("role", "presentation");
    grid.appendChild(spacer);

    // Column headers
    for (let col = 1; col <= maxCol; col += 1) {
      const header = document.createElement("div");
      header.classList.add("switch-header");
      header.setAttribute("role", "columnheader");
      header.setAttribute("aria-label", `Column ${col}`);
      header.textContent = col;
      grid.appendChild(header);
    }

    let selectedCell = null;

    for (let row = 1; row <= maxRow; row += 1) {
      const rowHeader = document.createElement("div");
      rowHeader.classList.add("switch-header");
      rowHeader.setAttribute("role", "rowheader");
      rowHeader.setAttribute("aria-label", `Row ${row}`);
      rowHeader.textContent = row;
      grid.appendChild(rowHeader);

      for (let col = 1; col <= maxCol; col += 1) {
        const cell = document.createElement("div");
        cell.classList.add("switch-cell");
        cell.setAttribute("role", "gridcell");

        const key = `${row}-${col}`;
        var switchData = switchMap.get(key);
        const hasValue =
          switchData && switchData.val !== undefined && switchData.val !== null;

        const details = {
          row,
          col,
          present: Boolean(hasValue),
          value: hasValue ? Number(switchData.val) : null,
          label: switchData?.label ?? "",
        };

        if (!hasValue) {
          cell.classList.add("missing");
          cell.setAttribute(
            "aria-label",
            `Switch ${col}-${row}: no data available`,
          );
          cell.setAttribute("aria-disabled", "true");
          cell.setAttribute("tabindex", "-1");
        } else {
          cell.setAttribute("tabindex", "0");
          const value = Number(switchData.val);
          //If we're at zero, just fill the whole box red.
          const topPercent = value == 0 ? 0 : 100 - value;
          cell.innerHTML =
            '<div class="fill" style="top: ' +
            topPercent +
            '%;"></div><span class="switch-label">' +
            `${col}${row}` +
            "</span>";
          let statusClass = "green";
          let statusText = "good";

          if (value === 0) {
            statusClass = "red";
            statusText = "needs attention";
          } else if (value < 50) {
            statusClass = "yellow";
            statusText = "warning";
          }

          cell.classList.add(statusClass);

          // Build descriptive aria-label
          let ariaLabel = `Switch ${col}-${row}, status: ${statusText}, value: ${value}`;
          if (details.label) {
            ariaLabel += `, ${details.label}`;
          }
          cell.setAttribute("aria-label", ariaLabel);
        }

        cell.addEventListener("mouseenter", (event) => {
          showTooltip(details, event);
        });

        cell.addEventListener("mousemove", (event) => {
          if (tooltip.style.display === "block") {
            showTooltip(details, event);
          }
        });

        cell.addEventListener("mouseleave", hideTooltip);

        const handleActivation = () => {
          hideTooltip();

          if (selectedCell) {
            selectedCell.classList.remove("selected");
            selectedCell.setAttribute("aria-selected", "false");
          }

          if (!details.present) {
            renderInfo();
            selectedCell = null;
            return;
          }

          selectedCell = cell;
          cell.classList.add("selected");
          cell.setAttribute("aria-selected", "true");
          renderInfo(details);
        };

        cell.addEventListener("click", handleActivation);

        // Only add keyboard event listener to enabled cells
        if (hasValue) {
          cell.addEventListener("keydown", (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              handleActivation();
            }
          });
        }

        grid.appendChild(cell);
      }
    }
  } catch (error) {
    console.error("Failed to load switch diagnostics", error);
    grid.textContent = "Failed to load switch diagnostics.";

    // Ensure a clean error state: hide info panel and remove tooltip
    if (infoPanel) {
      infoPanel.classList.add("hide");
    }
    if (tooltip && tooltip.parentNode) {
      tooltip.remove();
    }
  } finally {
    if (refreshButton) refreshButton.disabled = false;
  }
}

async function initNetworkName() {
  const input = document.getElementById("network-name-input");
  const save = document.getElementById("network-name-save");
  const note = document.getElementById("network-name-note");
  if (!input || !save || !note) return;

  try {
    const response = await window.smartFetch(
      "/api/settings/get_network_name",
      null,
      false,
    );
    const data = await response.json();
    input.value = data.name || "";
    input.placeholder = data.default || "Automatic";
  } catch (error) {
    console.error("Failed to load the network name", error);
    return;
  }
  input.disabled = false;
  save.disabled = false;

  save.addEventListener("click", async (event) => {
    event.preventDefault();
    try {
      const response = await window.smartFetch(
        "/api/settings/set_network_name",
        { name: input.value },
        true,
      );
      const data = await response.json().catch(() => ({}));
      if (response.ok) {
        input.value = data.name || "";
        note.innerText = "Saved. Restart Vector to use it.";
      } else {
        note.innerText = data.error || "Could not save the network name.";
      }
    } catch (error) {
      console.error("Failed to save the network name", error);
      note.innerText = "Could not save the network name.";
    }
  });
}

async function loadConfiguredSsidSignal() {
  const nameElement = await window.waitForElementById("configured-ssid-name");
  const rssiElement = await window.waitForElementById("configured-ssid-rssi");
  const qualityElement = await window.waitForElementById(
    "configured-ssid-quality",
  );

  try {
    const response = await window.smartFetch("/api/wifi/status", null, false);
    if (!response.ok) {
      throw new Error(`ssid fetch failed: ${response.status}`);
    }
    const data = await response.json();
    const hostnameElement = document.getElementById("configured-hostname");
    if (hostnameElement) hostnameElement.innerText = data.hostname || "Unknown";
    if (!data.connected) {
      nameElement.innerText = "Not connected";
      rssiElement.innerText = "Unavailable";
      qualityElement.innerText = "Unavailable";
      return;
    }

    nameElement.innerText = data.ssid ?? "Unknown SSID";
    if (typeof data.rssi === "number") {
      rssiElement.innerText = `${data.rssi} dBm`;
      if (data.rssi >= -60) {
        qualityElement.innerText = "Excellent";
      } else if (data.rssi >= -70) {
        qualityElement.innerText = "Good";
      } else if (data.rssi >= -80) {
        qualityElement.innerText = "Fair";
      } else {
        qualityElement.innerText = "Poor";
      }
    } else {
      rssiElement.innerText = "Unknown";
      qualityElement.innerText = "Unknown";
    }
  } catch (error) {
    console.error("Failed to load configured SSID signal strength", error);
    nameElement.innerText = "Unavailable";
    rssiElement.innerText = "Unavailable";
    qualityElement.innerText = "Unavailable";
    const hostnameElement = document.getElementById("configured-hostname");
    if (hostnameElement) hostnameElement.innerText = "Unavailable";
  }
}

// Midnight Madness settings
async function getMidnightMadness() {
  const response = await window.smartFetch(
    "/api/time/get_midnight_madness",
    null,
    false,
  );
  const data = await response.json();

  const enableToggle = await window.waitForElementById(
    "midnight-madness-enable-toggle",
  );
  const alwaysToggle = await window.waitForElementById(
    "midnight-madness-always-toggle",
  );
  const nowButton = await window.waitForElementById(
    "midnight-madness-now-button",
  );

  enableToggle.checked = data["enabled"];
  alwaysToggle.checked = data["always"];
  nowButton.disabled = !data["enabled"];

  enableToggle.disabled = false;
  alwaysToggle.disabled = false;

  function addListener(toggle, after) {
    toggle.addEventListener("change", async () => {
      const payload = {
        enabled: enableToggle.checked ? 1 : 0,
        always: alwaysToggle.checked ? 1 : 0,
      };
      await window.smartFetch("/api/time/set_midnight_madness", payload, true);
      if (after) after();
    });
  }

  addListener(enableToggle, () => {
    nowButton.disabled = !enableToggle.checked;
  });
  addListener(alwaysToggle);

  nowButton.addEventListener("click", async () => {
    // not retried: this GET has a side effect
    await window.smartFetch("/api/time/trigger_midnight_madness", null, true, {
      retries: 0,
    });
  });
}

async function initMidnightMadness() {
  const section = await window.waitForElementById("midnight-madness-section");
  const response = await window.smartFetch(
    "/api/time/midnight_madness_available",
    null,
    false,
  );
  const data = await response.json();
  if (!data.available) {
    section.classList.add("hide");
    return;
  }
  section.classList.remove("hide");
  await getMidnightMadness();
}

if (typeof window !== "undefined") {
  tournamentModeToggle();
  getScoreClaimMethods();
  getShowIP();
  initMidnightMadness();
  loadSwitchDiagnostics();
  loadBallSearch().catch(() => {});

  window
    .waitForElementById("switch-diagnostics-refresh")
    .then((refreshButton) => {
      refreshButton.addEventListener("click", () => {
        loadSwitchDiagnostics();
        loadBallSearch().catch(() => {});
      });
    })
    .catch(() => {});

  //
  // Adjustment Profiles
  //

  async function populateAdjustmentProfiles() {
    const response = await window.smartFetch(
      "/api/adjustments/status",
      null,
      false,
    );
    const data = await response.json();

    console.log("Adjustment Profiles: ", data);

    if (data.adjustments_support === false) {
      console.log("Adjustments not supported");
      // add note to the page that adjustments are not supported for this title yet
      document
        .getElementById("adjustments-not-supported")
        .classList.remove("hide");
      return;
    }

    // iterate through list of (name, active, captured) and set the values
    const profiles = data.profiles;
    for (let i = 0; i < profiles.length; i++) {
      console.log("Profile: ", profiles[i]);
      const profileName = document.getElementById(`name-profile-${i}`);
      const profileRestore = document.getElementById(`restore-profile-${i}`);
      const profileCapture = document.getElementById(`capture-profile-${i}`);

      profileRestore.checked = profiles[i][1];
      profileRestore.disabled = !profiles[i][2];

      profileName.disabled = false;
      if (profiles[i][0] != "") {
        profileName.placeholder = profiles[i][0];
        profileName.value = "";
      }

      profileCapture.disabled = false;

      // add event listener to capture button
      profileCapture.addEventListener("click", async () => {
        await captureProfile(i);
      });

      // add event listener to restore button
      profileRestore.addEventListener("click", async () => {
        await restoreProfile(i);
      });

      // add event listener to name input
      profileName.addEventListener("blur", async () => {
        await setProfileName(i);
      });
    }
  }

  populateAdjustmentProfiles();

  async function setProfileName(index) {
    const input = document.getElementById(`name-profile-${index}`);
    const name = input.value;

    // check if name is still the placeholder
    if (name === input.placeholder || name === "") {
      return;
    }

    const data = { index: index, name: name };
    try {
      await window.smartFetch("/api/adjustments/name", data, true);
    } catch (e) {
      input.value = input.placeholder;
    }

    // repopulate the profiles
    populateAdjustmentProfiles();
  }

  // capture profile
  async function captureProfile(index) {
    const data = { index: index };
    const profileName = document.getElementById(
      `name-profile-${index}`,
    ).placeholder;
    // build callback function
    const callback = async () => {
      const response = await window.smartFetch(
        "/api/adjustments/capture",
        data,
        true,
      );
      populateAdjustmentProfiles();
    };
    // confirm action
    await confirmAction(
      'overwrite "' + profileName + '" with the currently active adjustments',
      callback,
    );
  }

  // restore profile
  async function restoreProfile(index) {
    const data = { index: index };
    const profileName = document.getElementById(
      `name-profile-${index}`,
    ).placeholder;

    // build callback function
    const callback = async () => {
      // get the current game status
      const gameStatusResponse = await window.smartFetch(
        "/api/game/status",
        null,
        false,
      );
      const gameStatus = await gameStatusResponse.json();

      // if the game is active we can't restore the profile
      if (gameStatus["GameActive"]) {
        alert(
          "Cannot restore adjustments while a game is in progress, please try again after the game has ended.",
        );
        populateAdjustmentProfiles();
        return;
      }

      const response = await window.smartFetch(
        "/api/adjustments/restore",
        data,
        true,
      );
      populateAdjustmentProfiles();
    };
    // confirm action
    await confirmAction(
      'restore adjustment profile: "' + profileName + '" and reboot the game',
      callback,
      populateAdjustmentProfiles, // if we cancel we need to reset the selected / active profile
    );
  }

  //
  // Actions
  //

  // Download Logs
  window.downloadLogs = async function () {
    console.log("Downloading logs...");

    // Perform the fetch (no auth needed if your endpoint doesn't require it)
    const response = await window.smartFetch("/api/logs", null, true);

    if (!response.ok) {
      console.error(
        "Failed to download logs:",
        response.status,
        response.statusText,
      );
      alert("Failed to download logs.");
      return;
    }

    // Get the response as a blob
    const blob = await response.blob();

    // Generate a filename similar to how you do CSVs (with game name, date, etc.)
    let filename = document.getElementById("game_name").innerText;
    filename += "_log_";
    filename += new Date().toISOString().split("T")[0];
    filename += ".txt";

    // Replace spaces with underscores
    filename = filename.replace(/ /g, "_");

    // Create a temporary link to trigger the download
    const url = window.URL.createObjectURL(blob);
    const element = document.createElement("a");
    element.href = url;
    element.download = filename;
    document.body.appendChild(element);
    element.click();

    // Clean up
    document.body.removeChild(element);
    window.URL.revokeObjectURL(url);

    console.log("Logs download initiated.");
  };

  // Download Memory Snapshot
  window.downloadMemorySnapshot = async function () {
    console.log("Downloading memory snapshot...");

    // Perform the fetch (no auth needed if your endpoint doesn't require it)
    const response = await window.smartFetch(
      "/api/memory-snapshot",
      null,
      false,
    );

    if (!response.ok) {
      console.error(
        "Failed to fetch memory snapshot:",
        response.status,
        response.statusText,
      );
      alert("Failed to download memory snapshot.");
      return;
    }

    // Get the response as text
    const content = await response.text();

    // Generate a filename similar to how you do CSVs
    let filename = document.getElementById("game_name").innerText;
    filename += "_memory_";
    filename += new Date().toISOString().split("T")[0];
    filename += ".txt";

    // Replace spaces with underscores
    filename = filename.replace(/ /g, "_");

    // Create a temporary link to trigger the download
    const element = document.createElement("a");
    element.href =
      "data:text/plain;charset=utf-8," + encodeURIComponent(content);
    element.download = filename;
    document.body.appendChild(element);
    element.click();

    // Clean up
    document.body.removeChild(element);

    console.log("Memory snapshot download initiated.");
  };

  // Download Scores
  window.downloadScores = async function () {
    console.log("Downloading scores...");

    const response = await window.smartFetch("/api/export/scores", null, false);

    if (!response.ok) {
      console.error(
        "Failed to download scores:",
        response.status,
        response.statusText,
      );
      alert("Failed to download scores.");
      return;
    }

    // Get the response
    const data = await response.json();

    // Generate a filename similar to how you do CSVs (with game name, date, etc.)
    let filename = document.getElementById("game_name").innerText;
    filename += "_scores_";
    filename += new Date().toISOString().split("T")[0];
    filename += ".json";

    // Replace spaces with underscores
    filename = filename.replace(/ /g, "_");

    // Create a temporary link to trigger the download
    const element = document.createElement("a");
    element.href =
      "data:text/json;charset=utf-8," +
      encodeURIComponent(JSON.stringify(data));
    element.download = filename;
    document.body.appendChild(element);
    element.click();

    // Clean up
    document.body.removeChild(element);

    console.log("Scores download initiated.");
  };

  // Import Scores
  window.clickedImportScores = async function () {
    var fileInput = document.querySelector("#input_scores");
    fileInput.onchange = (e) => {
      var file = e.target.files[0];
      file.filename;
      window.importScores(file);
    };
    fileInput.click();
  };

  window.importScores = async function (file) {
    if (file.name == "" || file.size == 0) {
      return;
    }
    if (file.type != "application/json") {
      alert("Not a JSON file!");
    }
    console.log("Importing scores...");
    var fileInput = document.querySelector("#input_scores");
    var fileBtn = document.querySelector("#input_scores_btn");
    if (file) {
      const previousText = fileBtn.innerHTML;
      try {
        const fileContent = await file.text(); // Read file as text
        const data = JSON.parse(fileContent); // Parse the text into JSON
        var response_json = null;
        fileBtn.disabled = true;
        fileBtn.innerHTML = "Importing...";
        const response = await window.smartFetch(
          "/api/import/scores",
          data,
          true,
        );
        response_json = await response.json();
      } catch (e) {
        console.error(e);
        return;
      }
      fileInput.value = "";
      fileBtn.innerHTML = previousText;
      fileBtn.disabled = false;
      if (response_json != null && response_json["success"]) {
        //TODO: would be nice to use the modals here...
        alert("Imported!");
      } else {
        if (response.status != 401) {
          //Show an error only if auth didn't fail.
          alert("Error Importing!");
        }
      }
    }
  };

  //
  // Updates
  //

  async function checkForUpdates() {
    // wait 1 second before checking for updates
    // this lets us prioritize loading the page and settings
    await new Promise((resolve) => setTimeout(resolve, 1000));

    try {
      // The device fetches this from GitHub synchronously (up to ~10s+), and
      // the route has a 10s cool down, so allow longer and don't retry.
      const response = await window.smartFetch(
        "/api/update/check",
        null,
        false,
        { timeoutMs: 30000, retries: 0 },
      );
      if (!response.ok) {
        // the board says why in the body when it can
        let reason = "";
        try {
          reason = (await response.text()).slice(0, 200);
        } catch (bodyError) {
          // no body to show
        }
        throw new Error(`update check failed: ${response.status} ${reason}`);
      }

      let data;
      try {
        data = await response.json();
      } catch (jsonError) {
        console.error("Invalid JSON in update check response", jsonError);
        throw jsonError;
      }

      console.debug("Update check response data:", data);

      const updateButton = document.getElementById("update-button");

      if (!updateButton) {
        console.log("No update button found, must have left page");
        return;
      }

      // get the current version from the page
      const current = document
        .getElementById("version")
        .textContent.split(" ")[1];

      // link to release notes in text
      const releaseNotes = document.getElementById("release-notes");
      const releaseLink = document.getElementById("release-link");
      const accordion = document.getElementById("release-notes-btn");
      if (releaseNotes) {
        if (data["release_page"]) {
          releaseLink.href = data["release_page"];
          releaseLink.textContent = `GitHub release for ${
            data["version"] || "unknown version"
          }`;
          releaseLink.classList.remove("hide");
        } else {
          releaseLink.classList.add("hide");
        }

        if (data["notes"]) {
          // the board only returns notes from a release record it verified, so they are ours
          releaseNotes.innerHTML = data["notes"];
          accordion.removeAttribute("disabled");
        }
      }

      // if the latest is equal to the current version we are up to date
      if (data["version"] === current) {
        updateButton.classList.remove("golden-button");
        updateButton.textContent = "Already up to date";
        updateButton.disabled = true;
      } else {
        // there is an update with an update.json asset

        // update available
        updateButton.disabled = false;
        updateButton.classList.add("golden-button");
        updateButton.textContent = `Update to ${data["version"]}`;

        // get the url for the update.json asset and add an event listener to the button
        update_url = data["url"];
        const update_sha256 = data["sha256"];

        // define the call back function to apply the update
        const callback = async () => {
          await applyUpdate(update_url, false, update_sha256);
        };

        updateButton.addEventListener("click", async () => {
          await confirmAction(
            "update to version: " + data["version"],
            callback,
          );
        });
      }
    } catch (e) {
      console.error("Failed to check for updates:", e);
      const updateButton = document.getElementById("update-button");
      if (updateButton) {
        updateButton.textContent = "Could not get updates";
        updateButton.disabled = true;
        updateButton.title = e.message || e.toString();
      }
    }
  }

  // The progress stream dropped, but the board finishes an update on its own.
  // Watch the version it reports until it restarts on the new one.
  // What the board says it is running: {version, boot_id}, or null when it
  // does not answer. One timer covers the headers and the body, so a
  // connection that goes quiet part way cannot hang the caller.
  async function readBoardIdentity(timeoutMs = 5000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch("/api/version", {
        signal: controller.signal,
        cache: "no-store",
      });
      if (!response.ok) return null;
      return await response.json();
    } catch (e) {
      return null;
    } finally {
      clearTimeout(timer);
    }
  }

  // `before` is the board's identity from before the update started. A new
  // boot_id means it restarted, which also covers an update to the same
  // version. Boards without boot_id are judged on the version alone.
  async function waitForUpdateToFinish(updateProgressLog, before) {
    const say = (line) => {
      updateProgressLog.textContent += line + "\n";
      updateProgressLog.scrollTop = updateProgressLog.scrollHeight;
    };
    const startVersion =
      (before && before.version) ||
      document.getElementById("version").textContent.split(" ")[1];
    const startBoot = before ? before.boot_id : undefined;

    say("Lost the connection to the board.");
    say("The update keeps running on the board. Leave the machine on.");
    say("Waiting for the board to restart...");

    const deadline = Date.now() + 5 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 5000));
      // null while the board is busy writing files or restarting
      const now = await readBoardIdentity();
      if (!now || !now.version) continue;
      const restarted = startBoot !== undefined && now.boot_id !== startBoot;
      if (restarted || now.version !== startVersion) {
        say(`The board restarted on version ${now.version}. Reloading.`);
        window.location.reload();
        return;
      }
    }

    say(`The board has not restarted and is still on ${startVersion}.`);
    say("The update did not finish. Refresh the page and try again.");
  }

  async function applyUpdate(url, skip_signature_check = false, sha256 = null) {
    const req_data = {
      url: url,
      skip_signature_check: skip_signature_check,
      sha256: sha256,
    };
    // taken before the update starts, to recognise the restart afterwards
    const before = await readBoardIdentity();
    const response = await window.smartFetch(
      "/api/update/apply",
      req_data,
      true,
    );
    if (!response.ok) {
      throw new Error("Failed to start update");
    }

    const updateModal = document.getElementById("update-progress-modal");
    updateModal.showModal();

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    const progressBar = document.getElementById("update-progress-bar");
    const updateProgressLog = document.getElementById("update-progress-log");

    // The board sends back-to-back JSON objects with no separator, and a
    // network read can end part way through one. Keep the unfinished tail in
    // `pending` and only parse objects whose closing brace has arrived.
    let pending = "";
    const takeCompleteObjects = () => {
      const objects = [];
      let depth = 0;
      let inString = false;
      let escaped = false;
      let start = -1;
      let consumed = 0;
      for (let i = 0; i < pending.length; i++) {
        const c = pending[i];
        if (inString) {
          if (escaped) escaped = false;
          else if (c === "\\") escaped = true;
          else if (c === '"') inString = false;
          continue;
        }
        if (c === '"') inString = true;
        else if (c === "{") {
          if (depth === 0) start = i;
          depth++;
        } else if (c === "}" && depth > 0) {
          depth--;
          if (depth === 0) {
            objects.push(pending.slice(start, i + 1));
            consumed = i + 1;
          }
        }
      }
      pending = pending.slice(consumed);
      return objects;
    };
    const showMessage = (text) => {
      let msg_obj;
      try {
        msg_obj = JSON.parse(text);
      } catch (parseError) {
        // a garbled message is not a lost connection; skip it
        console.warn("Unreadable update message", text, parseError);
        return;
      }
      if (msg_obj.log) {
        updateProgressLog.textContent += msg_obj.log + "\n";
      }
      if (msg_obj.percent) {
        progressBar.value = msg_obj.percent;
      }
    };

    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        pending += decoder.decode(value, { stream: true });
        takeCompleteObjects().forEach(showMessage);

        // scroll to the bottom of the log
        updateProgressLog.scrollTop = updateProgressLog.scrollHeight;
      }
      pending += decoder.decode();
      takeCompleteObjects().forEach(showMessage);
    } catch (e) {
      // if progress bar is at 100% then the update was successful and the server has just rebooted
      if (progressBar.value === 100) {
        // refresh the page
        window.location.reload();
      } else {
        await waitForUpdateToFinish(updateProgressLog, before);
        return;
      }
    }

    // The stream has no length or framing, so a dropped connection can also
    // look like a normal end. Every real ending reports 100 percent.
    if (response.status === 200 && progressBar.value < 100) {
      await waitForUpdateToFinish(updateProgressLog, before);
      return;
    }

    if (response.status !== 200) {
      updateProgressLog.textContent += "Failed to apply update.\n";
      updateProgressLog.textContent += "Status: " + response.status + "\n";
      updateProgressLog.textContent +=
        "Status Text: " + response.statusText + "\n";
    }
  }

  checkForUpdates();
  window.applyUpdate = applyUpdate;

  // custom update function
  window.customUpdate = async function () {
    // prompt the user for the update url
    const url = prompt("Enter the URL for the update");
    if (url === null) {
      return;
    }
    // optional checksum, e.g. the sha256 listed with the build on its PR
    const checksum = prompt(
      "Optional: enter the build's sha256 checksum to verify it (leave blank to skip)",
    );
    if (checksum === null) {
      return;
    }
    // confirm url
    await confirmAction(
      "Do you trust the source of this update and want to apply the update file at the url:" +
        url,
      async () => {
        await window.applyUpdate(url, true, checksum.trim() || null);
      },
    );
  };

  loadConfiguredSsidSignal();
  initNetworkName();
}
