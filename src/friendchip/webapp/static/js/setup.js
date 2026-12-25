/* setup.js — Bio2TIFF tab + experiment/acquisition setup */

import { setMenu, storedOn, api, log, setTerminalLines, updateProgress, elsewhereNote, autoSave, wireAutosave, debounce, flushSave, hasUnsavedEdits } from './utils.js';
import { state } from './state.js';
import { updateTiffImportControls } from './tiff-import.js';

let bio2tiffDiscovery = null;
// Which experiment the cached scan above describes. Without this the discovery
// outlives the experiment it came from: it is PREFERRED over the config in
// bio2TiffRunPayload, so after switching directories (via the picker or "Work
// locally") a stale reference file, scene count and scene names from the
// PREVIOUS experiment would be sent as the new one's. Nothing surfaces it —
// the values are plausible, just wrong.
let bio2tiffDiscoverySource = null;
let bio2tiffGroupSelections = {};
let browserPath = "";

// Called by app.js's refresh() so it can seed browserPath on first load
export function setInitialBrowserPath(dir) {
  if (!browserPath) browserPath = dir || "";
}

/* ── Bio2TIFF run controls ──────────────────────────────────────────────────── */
export function updateBio2TiffRunControls() {
  const running = state.bio2tiffRunState === "running";
  ["inspectBio2Tiff", "testBio2Tiff", "startBio2Tiff"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = running;
  });
  updateTiffImportControls();
  _syncBio2TiffRunBlock();
}

// Progress and the log say nothing until there is a run or an export to report.
let _bio2tiffPercent = 0;
function _syncBio2TiffRunBlock() {
  const block = document.getElementById("bio2tiffRunBlock");
  if (!block) return;
  const idle = !state.bio2tiffRunState || state.bio2tiffRunState === "idle";
  block.style.display = idle && !_bio2tiffPercent ? "none" : "";
}

export function applyBio2TiffProgress(data, autoSwitch = false) {
  const wasReady = state.bio2tiffReady;
  state.bio2tiffReady = !!data.ready;
  state.bio2tiffProgress = data;   // updateTabLocks words the lock from it
  updateProgress("bio2tiffProgressFill", "bio2tiffProgressLabel", data);
  const statusEl = document.getElementById("bio2tiffStatus");
  if (statusEl) statusEl.textContent = data.message || "";
  _bio2tiffPercent = Number(data.percent) || 0;
  _syncBio2TiffRunBlock();
  state.updateTabLocks?.();
  // `lastRun` is the export's report status, the one the sidebar's row reads.
  // A failed or killed export turns the dot red, whatever TIFFs are on disk:
  // it stayed green after a failed re-export. `ready` still says
  // the TIFFs are there, which is what unlocks the next steps.
  const failed = data.lastRun === "failed" || data.lastRun === "never finished";
  const tone = failed ? " error" : data.lastRun === "running" ? " running" : (state.bio2tiffReady ? " done" : "");
  const dot = document.getElementById("nav-dot-setup");
  if (dot) dot.className = "nav-dot" + tone;
  const sub = document.getElementById("nav-sub-setup");
  // The TIFFs' readiness, not the last run's outcome: after an export refused
  // over TIFFs already there, "Complete" stood beside the sidebar's failed
  // export row. A failed export is said after it.
  const present = data.ready ? "TIFFs present" : (data.percent ? data.percent + "%" : "");
  if (sub) sub.textContent = failed ? (present ? present + " · last export failed" : "Last export failed") : present;
  if (state.bio2tiffReady && !wasReady && autoSwitch) state.showTab?.("crop", true);
  return data;
}

export function bio2TiffRunLabel(data) {
  const st = data.state || "idle";
  const mode = data.mode ? `${data.mode} ` : "";
  if (st === "running") return `Running ${mode}extraction. Keep this webapp process open; stop the configure process to interrupt it.`;
  if (st === "succeeded") return data.message || `${mode}extraction completed.`;
  if (st === "failed") return data.message || `${mode}extraction failed.`;
  // A start refused at the door answers {error}, not the run status's
  // {message}; the line says the refusal, not "has not started".
  return data.message || data.error || "Extraction has not started from this webapp session.";
}

/* `refreshCrop: false` when the caller refreshes the crop positions itself —
 * `refresh()` does, alongside this call, and a second concurrent fetch rebuilt
 * cropState twice per page load. The SSE "export finished" path
 * leaves it on: there, nothing else would pick up the new positions. */
export async function refreshBio2TiffRunStatus(autoSwitch = false, { refreshCrop = true } = {}) {
  const res = await api("/api/bio2tiff/run-status");
  const data = await res.json();
  state.bio2tiffRunState = data.state || "idle";
  const statusEl = document.getElementById("bio2tiffRunStatus");
  if (statusEl) statusEl.textContent = bio2TiffRunLabel(data);
  setTerminalLines("bio2tiffTerminal", data.log || []);
  updateBio2TiffRunControls();
  if (data.progress) {
    applyBio2TiffProgress(data.progress, autoSwitch);
    if (data.progress.ready && autoSwitch && refreshCrop) {
      await state.refreshCropPositions?.();
    }
  }
  return data;
}

/* Progress only — this NEVER navigates. Crop/stab rectangles are the one thing
 * an experiment cannot regenerate, so which position is on screen is the user's
 * decision; `finishCrop` in crop.js is the single door to Pipeline Settings.
 * This used to auto-switch when `ready` first flipped true, which fired while
 * the user was reviewing the last seeded position and pulled it off screen. */
export async function refreshCropProgress() {
  const res = await api("/api/crop/progress");
  const data = await res.json();
  state.cropReady = !!data.ready;
  state.cropProgress = data;
  updateProgress("cropProgressFill", "cropProgressLabel", data);
  state.updateTabLocks?.();
  const dot = document.getElementById("nav-dot-crop");
  if (dot) dot.className = "nav-dot" + (state.cropReady ? " done" : (state.bio2tiffReady ? "" : ""));
  // nav-sub-crop is written by updateTabLocks (app.js): it is the lock text while
  // locked and the percentage otherwise, so a write here would fight it.
  return data;
}

/* ── Directory browser ──────────────────────────────────────────────────────── */
export async function browseDirectory(path = "") {
  const query = path ? "?path=" + encodeURIComponent(path) : "";
  const res = await api("/api/filesystem" + query);
  const data = await res.json();
  browserPath = data.path || "";
  const box = document.getElementById("directoryBrowser");
  box.innerHTML = "";
  document.getElementById("sourcePath").value = browserPath;
  if (data.error) { document.getElementById("sourceStatus").textContent = data.error; return; }
  const parent = document.createElement("button");
  parent.className = "pos-item";
  parent.textContent = "..";
  parent.onclick = () => browseDirectory(data.parent);
  box.appendChild(parent);
  (data.directories || []).forEach(dir => {
    const btn = document.createElement("button");
    btn.className = "pos-item";
    btn.textContent = dir.name;
    btn.onclick = () => browseDirectory(dir.path);
    box.appendChild(btn);
  });
}

export async function selectSourceDirectory(path) {
  const res = await api("/api/source-dir", { method: "POST", body: { path } });
  const data = await res.json();
  if (data.error) {
    document.getElementById("sourceStatus").textContent = data.error;
    log(data.error);
    return;
  }
  state.setConfig?.(data.config);
  log(data.rewriteSkipped
    ? `Opened ${data.configPath}, left as it is: its friendchip_config.json.old ` +
      `copy could not be written (${data.rewriteSkipped})`
    : `Saved ${data.configPath}`);
  await state.refresh?.();
}

export async function refreshBio2TiffFiles() {
  const res = await api("/api/bio2tiff/files");
  const data = await res.json();
  const count = (data.files || []).length;
  const statusEl = document.getElementById("bio2tiffScanSummary");
  if (statusEl && !statusEl.textContent) {
    statusEl.textContent = `${_counted(count, "source file")} found. Scan to list the positions and channels.`;
  }
}

function _counted(n, noun) {
  return `${n} ${noun}${n === 1 ? "" : "s"}`;
}

function _renderScanSummary(name, scenes, frames, groups) {
  const el = document.getElementById("bio2tiffScanSummary");
  if (!el) return;
  const parts = [name];
  if (scenes) parts.push(_counted(scenes, "position"));
  if (frames) parts.push(_counted(frames, "frame"));
  if (groups > 1) parts.push(_counted(groups, "group"));
  el.textContent = parts.filter(Boolean).join(" · ");
}

/* ── Bio2TIFF group table ────────────────────────────────────────────────────── */
export function setBio2TiffSelectionFromConfig(config) {
  // Runs on every setConfig, which is every experiment switch — the one place
  // that can see the directory change, so it is where the stale scan is dropped.
  const configSource = config.paths?.source_directory || null;
  if (bio2tiffDiscovery && bio2tiffDiscoverySource !== configSource) {
    bio2tiffDiscovery = null;
    bio2tiffDiscoverySource = null;
  }
  const selection = config.positions?.mark_and_find_groups_selection || {};
  const detectedGroups = config.positions?.mark_and_find_groups_detected || {};
  const frameCounts = {};
  (config.bio2tiff?.detected_position_groups || []).forEach(group => {
    if (group.group_id) frameCounts[group.group_id] = group.frame_count;
  });
  bio2tiffGroupSelections = {};
  Object.entries(selection).forEach(([groupId, meta]) => {
    const posRange = meta.position_range || [];
    const frameRange = meta.frame_range || [];
    if (posRange.length === 2 && frameRange.length === 2) {
      bio2tiffGroupSelections[groupId] = {
        positionStart: posRange[0], positionEnd: posRange[1],
        frameStart: frameRange[0], frameEnd: frameRange[1],
        detectedPositions: detectedGroups[groupId] || [],
        frameCount: frameCounts[groupId] || null,
      };
    }
  });
  if (!Object.keys(bio2tiffGroupSelections).length) {
    (config.bio2tiff?.detected_position_groups || []).forEach(group => {
      const groupId = group.group_id;
      const positions = group.positions || [];
      if (!groupId || !positions.length) return;
      bio2tiffGroupSelections[groupId] = {
        positionStart: Math.min(...positions), positionEnd: Math.max(...positions),
        frameStart: 1, frameEnd: group.frame_count || config.bio2tiff?.detected_frame_count || 1,
        detectedPositions: positions, frameCount: group.frame_count || config.bio2tiff?.detected_frame_count || null,
      };
    });
  }
  if (!Object.keys(bio2tiffGroupSelections).length) {
    const posRange = config.bio2tiff?.selected_position_range || [];
    const frameRange = config.bio2tiff?.selected_frame_range || [];
    if (posRange.length === 2 && frameRange.length === 2) {
      const groupId = (config.bio2tiff?.selected_groups || [])[0] || config.bio2tiff?.reference_file || "Positions";
      const detectedCount = config.bio2tiff?.detected_scene_count;
      const detectedPositions = typeof detectedCount === "number"
        ? Array.from({ length: detectedCount }, (_, i) => i + 1) : [];
      bio2tiffGroupSelections[groupId] = {
        positionStart: posRange[0], positionEnd: posRange[1],
        frameStart: frameRange[0], frameEnd: frameRange[1],
        detectedPositions, frameCount: config.bio2tiff?.detected_frame_count || null,
      };
    }
  }
  if (!Object.keys(bio2tiffGroupSelections).length) {
    const groupId = config.bio2tiff?.reference_file || "Positions";
    bio2tiffGroupSelections[groupId] = {
      positionStart: 1, positionEnd: 1, frameStart: 1, frameEnd: 1,
      detectedPositions: [], frameCount: null,
    };
  }
  renderBio2TiffGroupTable();
  const scanned = config.bio2tiff || {};
  if (scanned.reference_file) {
    _renderScanSummary(
      scanned.reference_file, scanned.detected_scene_count, scanned.detected_frame_count,
      (scanned.detected_position_groups || []).length,
    );
  } else {
    const el = document.getElementById("bio2tiffScanSummary");
    if (el) el.textContent = "";
  }
  const warnings = document.getElementById("bio2tiffScanWarnings");
  if (warnings) warnings.textContent = "";
}

export function groupRangeText(positions) {
  if (!positions || !positions.length) return "";
  const sorted = positions.map(v => Number(v)).sort((a, b) => a - b);
  return sorted.length === 1 ? String(sorted[0]) : `${sorted[0]}-${sorted[sorted.length - 1]}`;
}

export function renderBio2TiffGroupTable() {
  const body = document.getElementById("bio2tiffGroups");
  body.innerHTML = "";
  // Deterministic order (by first detected position, then group id) so the table
  // reads the same after a scan and after a config reload — object insertion
  // order differs between those two paths otherwise (the reorder bug).
  const _minPos = g => (g.detectedPositions && g.detectedPositions.length
    ? Math.min(...g.detectedPositions.map(Number)) : Number(g.positionStart) || Infinity);
  const entries = Object.entries(bio2tiffGroupSelections).sort((a, b) =>
    (_minPos(a[1]) - _minPos(b[1])) || a[0].localeCompare(b[0]));
  if (!entries.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "hint";
    cell.textContent = elsewhereNote() || "No Bio2TIFF groups detected.";
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }
  entries.forEach(([groupId, group]) => {
    const row = document.createElement("tr");
    const posStart = Number(group.positionStart) || 1;
    const posEnd = Number(group.positionEnd) || posStart;
    const fStart = Number(group.frameStart) || 1;
    const fEnd = Number(group.frameEnd) || fStart;
    // safe-html: every value is Number()-coerced above and the group id goes
    // through encodeURIComponent, so nothing data-derived reaches the markup.
    row.innerHTML = `
      <td><strong></strong></td>
      <td class="hint"></td>
      <td><div class="range-fields">
        <input class="bio2tiff-range" aria-label="First position" data-group="${encodeURIComponent(groupId)}" data-field="positionStart" type="number" min="1" value="${posStart}">
        <span class="range-sep">to</span>
        <input class="bio2tiff-range" aria-label="Last position" data-group="${encodeURIComponent(groupId)}" data-field="positionEnd" type="number" min="1" value="${posEnd}">
      </div></td>
      <td><div class="range-fields">
        <input class="bio2tiff-range" aria-label="First frame" data-group="${encodeURIComponent(groupId)}" data-field="frameStart" type="number" min="1" value="${fStart}">
        <span class="range-sep">to</span>
        <input class="bio2tiff-range" aria-label="Last frame" data-group="${encodeURIComponent(groupId)}" data-field="frameEnd" type="number" min="1" value="${fEnd}">
      </div></td>`;
    row.querySelector("strong").textContent = groupId;
    const detected = [];
    const positionText = groupRangeText(group.detectedPositions);
    if (positionText) detected.push(`Positions ${positionText}`);
    if (group.frameCount) detected.push(_counted(Number(group.frameCount), "frame"));
    row.querySelector(".hint").textContent = detected.join(" · ");
    body.appendChild(row);
  });
}

function collectBio2TiffGroupRows() {
  const groups = {};
  document.querySelectorAll(".bio2tiff-range").forEach(input => {
    const groupId = decodeURIComponent(input.dataset.group || "");
    const field = input.dataset.field || "";
    if (!groupId || !field) return;
    if (!groups[groupId]) groups[groupId] = {};
    groups[groupId][field] = input.value;
  });
  return groups;
}

function bio2TiffDetectedPayload() {
  return Object.entries(bio2tiffGroupSelections).map(([groupId, group]) => ({
    groupId, positions: group.detectedPositions || [], frameCount: group.frameCount || null,
  }));
}

/** Drop the group ranges of the previous experiment. See `setConfig` in app.js. */
export function forgetBio2TiffSelections() {
  bio2tiffGroupSelections = {};
  bio2tiffDiscovery = null;
  bio2tiffDiscoverySource = null;
}

export async function renderBio2TiffDiscovery(data) {
  bio2tiffDiscovery = data;
  bio2tiffDiscoverySource = state.currentConfig?.paths?.source_directory || null;
  const errors = data.errors || [];
  const warningsEl = document.getElementById("bio2tiffScanWarnings");
  if (!data.reference) {
    if (warningsEl) warningsEl.textContent = errors.length ? errors.join("; ") : "No source metadata";
    return;
  }
  const ref = data.reference;
  // Merge, don't replace: refresh each group's detected positions/frame count
  // from the scan, but PRESERVE any range the user already set (custom frame or
  // position ranges). Only newly-detected groups get scan defaults. This is what
  // lets a re-scan not clobber the user's settings.
  // The user's CURRENT draft, not the snapshot taken when the config loaded.
  // `saveBio2TiffSettings` sends the DOM values and never updates
  // `bio2tiffGroupSelections`, so a re-scan rebuilt the table from the stale
  // object and then auto-saved it: a range edited from [1,100] to [20,80] and
  // successfully saved reappeared as [1,100] and was written back over the new
  // one.
  const drafted = collectBio2TiffGroupRows();
  const previous = {};
  for (const [groupId, prior] of Object.entries(bio2tiffGroupSelections || {})) {
    const live = drafted[groupId] || {};
    const pick = (field) => {
      const v = parseInt(live[field], 10);
      return Number.isFinite(v) ? v : prior?.[field];
    };
    previous[groupId] = {
      ...prior,
      positionStart: pick("positionStart"),
      positionEnd: pick("positionEnd"),
      frameStart: pick("frameStart"),
      frameEnd: pick("frameEnd"),
    };
  }
  bio2tiffGroupSelections = {};
  (ref.positionGroups || []).forEach(group => {
    const positions = group.positions || [];
    if (!positions.length) return;
    const prior = previous[group.groupId];
    const detectedFrames = group.frameCount || ref.frameCount || 1;
    bio2tiffGroupSelections[group.groupId] = {
      positionStart: prior?.positionStart ?? Math.min(...positions),
      positionEnd: prior?.positionEnd ?? Math.max(...positions),
      frameStart: prior?.frameStart ?? 1,
      frameEnd: prior?.frameEnd ?? detectedFrames,
      detectedPositions: positions,
      frameCount: group.frameCount || ref.frameCount || null,
    };
  });
  if (!Object.keys(bio2tiffGroupSelections).length && data.patch) {
    setBio2TiffSelectionFromConfig(Object.assign({}, state.currentConfig, data.patch));
  } else {
    renderBio2TiffGroupTable();
  }
  const groupCount = Object.keys(bio2tiffGroupSelections).length;
  _renderScanSummary(ref.name, ref.sceneCount, ref.frameCount, groupCount);
  if (warningsEl) warningsEl.textContent = (data.scanWarnings || []).join("; ");
  // Persist the scan immediately so it is never lost by a later edit elsewhere
  // (the original data-loss report). The server merges the channels into the
  // selection (`channel_table.channel_scan_patch`), keeping a narrower one.
  if (!groupCount) return;
  await autoSave("bio2tiff", "/api/bio2tiff/selection", {
    ..._buildBio2TiffBody(),
    scannedRawChannels: ref.rawChannels || [],
  });
  await refreshChannelTable();
}

/* ── Experiment info + acquisition ──────────────────────────────────────────── */
export function populateExperimentInfo(config) {
  const exp = config.experiment || {};
  const nameEl = document.getElementById("experimentName");
  const notesEl = document.getElementById("experimentNotes");
  const sourcePath = config.paths?.source_directory || exp.source_directory || "";
  const stem = sourcePath ? sourcePath.split('/').pop().replace(/\.[^/.]+$/, '') : '';
  if (nameEl) {
    nameEl.value = exp.name || stem;
    nameEl.placeholder = stem || "e.g. 2026-05 Growth assay";
  }
  // The sample note is the textarea's placeholder: as a VALUE the card's next
  // autosave stored it as a note nobody typed.
  if (notesEl) notesEl.value = exp.notes || "";
}
export function populateAcquisition(config) {
  const acq = config.acquisition || {};
  const bitsEl = document.getElementById("acquisitionDigitizerBits");
  setMenu(bitsEl, acq.digitizer_bits || "16");
  const contrastEl = document.getElementById("acquisitionContrastAdj");
  if (contrastEl) contrastEl.checked = storedOn(acq.contrast_adjustment);
  const expressionEl = document.getElementById("acquisitionFluorescenceIsExpression");
  if (expressionEl) expressionEl.checked = storedOn(acq.fluorescence_is_expression);
  const nonfluorescentEl = document.getElementById("acquisitionNonfluorescentStrain");
  if (nonfluorescentEl) nonfluorescentEl.checked = storedOn(acq.nonfluorescent_strain);
  _syncContrastWithExpression();
  refreshChannelTable();
}

// Fluorescence as expression exports unstretched whatever this box says, so it
// must not look like a live choice. Its value is kept for when that is turned off.
function _syncContrastWithExpression() {
  const on = !!document.getElementById("acquisitionFluorescenceIsExpression")?.checked;
  const contrast = document.getElementById("acquisitionContrastAdj");
  if (contrast) {
    contrast.disabled = on;
    contrast.closest(".check-option")?.classList.toggle("is-off", on);
  }
  const note = document.getElementById("acquisitionContrastNote");
  if (note) note.style.display = on ? "" : "none";
}

/* ── Channel table ────────────────────────────────────────────────────────────
 * One row per channel of the file: its name and whether it is exported. They save
 * together, through one endpoint, because the selection is a list of names
 * (`webapp/channel_table.py` holds the rules). Only the rows edited are sent, so
 * this tab's picture cannot undo what Pipeline Settings saved. Built with DOM
 * calls, never innerHTML: raw names are file metadata. */
const _channelEdits = new Map();
let _channelRequest = 0;

function _editChannel(raw, change) {
  _channelEdits.set(raw, { ...(_channelEdits.get(raw) || {}), ...change });
  debounce("channels", _saveChannelEdits);
}

async function _saveChannelEdits() {
  const edits = [..._channelEdits].map(([raw, change]) => ({ raw, ...change }));
  _channelEdits.clear();
  if (!edits.length) return;
  const ok = await autoSave(
    "channels", "/api/bio2tiff/channels", { edits },
    data => renderChannelTable(data.channels),
  );
  // A refused edit: draw what is stored, not what was refused.
  if (!ok) await refreshChannelTable();
}

export async function refreshChannelTable() {
  const request = ++_channelRequest;
  const res = await api("/api/bio2tiff/channels");
  if (!res.ok || request !== _channelRequest) return;
  renderChannelTable(await res.json());
}

function _channelRow(row) {
  const tr = document.createElement("tr");
  tr.dataset.raw = row.raw;
  const checkCell = document.createElement("td");
  const check = document.createElement("input");
  check.type = "checkbox";
  check.setAttribute("aria-label", `Export ${row.raw}`);
  check.addEventListener("change", () => _editChannel(row.raw, { export: check.checked }));
  checkCell.appendChild(check);
  const rawCell = document.createElement("td");
  rawCell.textContent = row.raw;
  const nameCell = document.createElement("td");
  const input = document.createElement("input");
  input.type = "text";
  input.setAttribute("aria-label", `Name of ${row.raw}`);
  input.addEventListener("input", () => _editChannel(row.raw, { name: input.value }));
  nameCell.appendChild(input);
  const statusCell = document.createElement("td");
  statusCell.className = "channel-status";
  tr.append(checkCell, rawCell, nameCell, statusCell);
  return tr;
}

function _paintChannelRow(tr, row) {
  const pending = _channelEdits.get(row.raw) || {};
  const check = tr.querySelector('input[type="checkbox"]');
  const input = tr.querySelector('input[type="text"]');
  if (!("export" in pending)) check.checked = !!row.exported;
  check.disabled = !row.name;
  check.style.visibility = row.absent ? "hidden" : "";
  // Never rewrite what is being typed, or an edit waiting to be saved.
  if (!("name" in pending) && document.activeElement !== input) input.value = row.typed || "";
  // Grey text under the box is the name it has when left blank.
  input.placeholder = row.source !== "declared" && row.name ? row.name : "Type a name";
  const status = tr.querySelector(".channel-status");
  status.textContent = row.status || "";
  status.classList.toggle("needs-name", !row.name && !row.absent);
}

function _andList(names) {
  if (names.length < 2) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

export function renderChannelTable(payload) {
  const body = document.getElementById("bio2tiffChannelRows");
  const table = document.getElementById("bio2tiffChannelTable");
  const notice = document.getElementById("bio2tiffChannelNotice");
  if (!body || !table) return;
  const rows = payload?.rows || [];
  table.style.display = rows.length ? "" : "none";
  // Keep the row elements across a repaint: replacing one drops the caret.
  const existing = new Map([...body.children].map(tr => [tr.dataset.raw, tr]));
  const same = rows.length === existing.size && rows.every(r => existing.has(r.raw));
  if (!same) {
    body.replaceChildren(...rows.map(_channelRow));
    existing.clear();
    [...body.children].forEach(tr => existing.set(tr.dataset.raw, tr));
  }
  rows.forEach(row => _paintChannelRow(existing.get(row.raw), row));

  if (!notice) return;
  const messages = [];
  if (!payload?.scanned) {
    const selected = payload?.selected || [];
    messages.push(elsewhereNote() || (selected.length
      ? `Exporting ${_andList(selected)}. Scan the source files to list and edit the channels.`
      : "Scan the source files to list the channels."));
  }
  if (payload?.orphans?.length) {
    messages.push(`${_andList(payload.orphans)} ${payload.orphans.length === 1 ? "is" : "are"} selected but not in the scanned file.`);
  }
  notice.textContent = messages.join(" ");
  notice.classList.toggle("is-quiet", !payload?.scanned);
}

// Another section saved a selection (Pipeline Settings): reflect it, without a
// request, on every row that holds no edit of its own.
export function syncChannelChecks(config) {
  const chosen = new Set((config?.channels?.selected || []).map(s => String(s).toLowerCase()));
  document.querySelectorAll("#bio2tiffChannelRows tr").forEach(tr => {
    const check = tr.querySelector('input[type="checkbox"]');
    const input = tr.querySelector('input[type="text"]');
    const name = input.value.trim() || input.placeholder;
    if (!check.disabled && !_channelEdits.has(tr.dataset.raw)) {
      check.checked = chosen.has(name.toLowerCase());
    }
  });
}

/* ── Save / run helpers ─────────────────────────────────────────────────────── */
function _buildBio2TiffBody() {
  return {
    groups: collectBio2TiffGroupRows(),
    detectedPositionGroups: bio2TiffDetectedPayload(),
    detectedSceneCount: bio2tiffDiscovery?.reference?.sceneCount || state.currentConfig.bio2tiff?.detected_scene_count || null,
    detectedFrameCount: bio2tiffDiscovery?.reference?.frameCount || state.currentConfig.bio2tiff?.detected_frame_count || null,
    detectedSceneNames: bio2tiffDiscovery?.reference?.sceneNames || state.currentConfig.bio2tiff?.detected_scene_names || [],
    referenceFile: bio2tiffDiscovery?.reference?.name || state.currentConfig.bio2tiff?.reference_file || "",
  };
}

// Silent auto-save (no discovery re-render → no loop with renderBio2TiffDiscovery,
// no full refresh → sibling sections keep their unsaved input). Returns ok so the
// run flow can gate on a successful save.
export async function saveBio2TiffSettings() {
  return autoSave("bio2tiff", "/api/bio2tiff/selection", _buildBio2TiffBody());
}

function _buildExperimentBody() {
  return {
    name: document.getElementById("experimentName")?.value?.trim() || "",
    notes: document.getElementById("experimentNotes")?.value?.trim() || "",
  };
}

function _buildAcquisitionBody() {
  return {
    digitizerBits: document.getElementById("acquisitionDigitizerBits")?.value || "16",
    contrastAdjustment: document.getElementById("acquisitionContrastAdj")?.checked ?? false,
    fluorescenceIsExpression: document.getElementById("acquisitionFluorescenceIsExpression")?.checked ?? false,
    nonfluorescentStrain: document.getElementById("acquisitionNonfluorescentStrain")?.checked ?? false,
  };
}

export async function startBio2TiffExtraction(test = false) {
  let body = {};
  if (test) {
    // A test run saves nothing: what the page holds that the config does not
    // yet travels with the request, and the server reads it without writing it.
    // The edits stay scheduled, so ordinary autosave still saves them.
    const selection = _buildBio2TiffBody();
    if (selection == null) return;
    body = { selection };
    if (_channelEdits.size) {
      body.channels = [..._channelEdits].map(([raw, change]) => ({ raw, ...change }));
    }
    if (hasUnsavedEdits("acquisition")) body.acquisition = _buildAcquisitionBody();
  } else {
    await flushSave("channels");
    await flushSave("acquisition");
    const saved = await saveBio2TiffSettings();
    if (!saved) return;
  }
  state.bio2tiffRunState = "running";
  updateBio2TiffRunControls();
  const endpoint = test ? "/api/bio2tiff/test" : "/api/bio2tiff/run";
  const res = await api(endpoint, { method: "POST", body });
  const data = await res.json();
  state.bio2tiffRunState = data.state || "idle";
  const statusEl = document.getElementById("bio2tiffRunStatus");
  if (statusEl) statusEl.textContent = bio2TiffRunLabel(data);
  if (data.log) setTerminalLines("bio2tiffTerminal", data.log);
  if (data.progress) applyBio2TiffProgress(data.progress, true);
  updateBio2TiffRunControls();
  // A start refused before a run answers the run status ({message}); a body
  // refused at the door answers {error}, as every view does.
  if (!res.ok) log(data.message || data.error || JSON.stringify(data, null, 2));
  else log(bio2TiffRunLabel(data));
}

/* ── Event wiring ───────────────────────────────────────────────────────────── */
export function initSetup() {
  document.getElementById("browseSource").onclick = async () => {
    await browseDirectory(document.getElementById("sourcePath").value || browserPath);
  };
  document.getElementById("selectSource").onclick = async () => {
    await selectSourceDirectory(document.getElementById("sourcePath").value || browserPath);
  };
  // Auto-save each setup section independently. The bio2tiff card holds two
  // separate settings (group ranges + acquisition), each with its own endpoint —
  // wiring them separately is exactly what stops one from clobbering the other.
  wireAutosave("experimentFields", "experiment", "/api/experiment", _buildExperimentBody);
  wireAutosave("acquisitionFields", "acquisition", "/api/acquisition", _buildAcquisitionBody);
  wireAutosave("bio2tiffGroups", "bio2tiff", "/api/bio2tiff/selection", _buildBio2TiffBody);
  document.getElementById("acquisitionFluorescenceIsExpression")
    ?.addEventListener("change", _syncContrastWithExpression);

  const scanButton = document.getElementById("inspectBio2Tiff");
  scanButton.onclick = async () => {
    const idleLabel = scanButton.textContent;
    scanButton.disabled = true;
    scanButton.textContent = "Scanning…";
    try {
      // A name typed just before the scan is part of what the scan applies.
      await flushSave("channels");
      const res = await api("/api/bio2tiff/discover", { method: "POST", body: {} });
      const data = await res.json();
      await renderBio2TiffDiscovery(data);  // merges + auto-saves the scan
      log((data.errors || []).length ? data.errors.join("\n") : "Bio2TIFF metadata scan complete.");
    } finally {
      scanButton.textContent = idleLabel;
      updateBio2TiffRunControls();
      scanButton.disabled = state.bio2tiffRunState === "running";
    }
  };
  document.getElementById("testBio2Tiff").onclick = async () => { await startBio2TiffExtraction(true); };
  document.getElementById("startBio2Tiff").onclick = async () => { await startBio2TiffExtraction(false); };
}
