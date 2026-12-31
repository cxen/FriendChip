
// Factor role bindings (the experiment-factors plan). Options come from the
// experiment's own factors.json so the user picks a real column rather than
// typing a name; a constant factor is shown but flagged, because binding one
// collapses every grouped analysis into a single group.
async function _populateFactorSelects(config) {
  const bound = config.analysis?.factors ?? {};
  const groupSel = document.getElementById("factorGroupBy");
  const doseSel = document.getElementById("factorDose");
  const doseSplitsEl = document.getElementById("doseSplits");
  if (doseSplitsEl) {
    const stored = (config.analysis && config.analysis.factors
                    && config.analysis.factors.dose_splits) || [];
    doseSplitsEl.value = Array.isArray(stored) ? stored.join(", ") : String(stored);
  }
  if (!groupSel || !doseSel) return;

  // Seed each select with its already-bound value BEFORE the await below.
  // This function is async and is called without await, so between page load and
  // the fetch resolving these selects hold only their hardcoded blank option and
  // read as "". The settings patch builds analysis.factors.group_by straight from
  // this element (settings_patches.py), and auto-save fires ~600ms after any edit
  // — so touching any Pipeline Settings control in that window wrote "" over a
  // real binding and silently unbound the experiment's grouping axis. Measured on
  // the 2026-07-29 experiment: `group_by: "Medium"` was reset to "" by simply opening the webapp.
  // A config written before schema v3 spells auto as "": shown as what it does.
  // Seeding from the config means the element never misreports the bound value,
  // and it survives a failed fetch (see the early return below) too.
  for (const [sel, value] of [
    [groupSel, bound.group_by || _shipped("analysis.factors.group_by")],
    [doseSel, bound.dose || _shipped("analysis.factors.dose")],
  ]) {
    setMenu(sel, value, { exact: true });
  }

  let profile = null;
  try {
    // Must go through api(): /api/factors is not a PUBLIC_ENDPOINT, so a bare
    // fetch() has no Bearer token and the server answers 403 — which this
    // best-effort catch then swallows, leaving the select with only its blank
    // option. That read as "the dropdown is broken" for every experiment.
    const res = await api("/api/factors");
    if (res.ok) profile = await res.json();
  } catch { /* offline / not yet analysed — keep the seeded value */ }

  // No profile (offline, 403, no sample sheet): keep what the seeding above put
  // there. Rebuilding the options from an empty factor set would drop the seeded
  // option and drop the value back to "" — the same silent unbinding, just later.
  if (!profile) return;

  const factors = profile?.factors ?? {};
  // "auto" and "none" are VALUES, not a blank. They used to be one empty option
  // meaning both "resolve it" and "pool", which is exactly why an experiment
  // could carry a real dose axis and analyse it pooled.
  const fill = (sel, choices, keep) => {
    const current = sel.value;
    sel.replaceChildren(...choices.map(([value, label]) => optionEl(value, label)));
    Object.entries(factors).forEach(([name, f]) => {
      if (!keep(f)) return;
      const kind = f.numeric ? `numeric${f.unit ? " " + f.unit : ""}` : "categorical";
      const opt = optionEl(name, `${name} — ${f.n_levels} level(s), ${kind}` +
        (f.varies ? "" : "  (constant)"));
      if (!f.varies) opt.classList.add("is-degenerate");
      sel.appendChild(opt);
    });
    // A bound factor the profile does not offer (a constant one as the dose, one
    // the sheet lost) keeps its option: blank, the next save unbound it.
    setMenu(sel, current, { exact: true });
  };
  fill(groupSel, [
    ["auto", "Auto"],
    ["none", "None (pool all positions)"],
  ], () => true);
  // A dose must be numeric AND vary: a curve through one x is not a fit.
  fill(doseSel, [
    ["auto", "Auto"],
    ["none", "None (no dose-response)"],
  ], f => f.numeric && f.varies);
}
/* settings.js — Pipeline Settings tab */

import { storedOn, api, log, availablePositions, renderPositionBoxes, chamberBoxValues, availableChannels, selectedPositionNames, selectedChannelNames, renderCheckboxGroup, checkboxGroupValues, elsewhereNote, noneDetected, _splitRow, autoSave, debounce, hasUnsavedEdits, optionEl, setMenu, configSourceKey, _shipped, _shippedList, saveAdjustedNote, showSaveAdjusted, asTyped } from './utils.js';
import { fillSegPreview, initSegPreview } from './segmentation-preview.js';
import { state } from './state.js';

// Each method's shipped parameters are the stage's, served by /api/state as
// state.denoisingParamDefaults; the page keeps no copy.
function _denoisingDefaults(method) {
  return (state.denoisingParamDefaults || {})[method] || {};
}
const DENOISING_PARAM_GROUPS = ["wavelet", "tv_chambolle", "bilateral", "nl_means"];

function renderDenoisingParams(method) {
  for (const m of DENOISING_PARAM_GROUPS) {
    const el = document.getElementById("dp-" + m);
    // `contents`: the group's fields sit in the field row's own grid tracks.
    if (el) el.style.display = m === method ? "contents" : "none";
  }
}
function getDenoisingParams() {
  const method = document.getElementById("denoisingMethod")?.value || _shipped("denoising.method");
  const defaults = _denoisingDefaults(method);
  const params = {};
  for (const [key, defVal] of Object.entries(defaults)) {
    const el = document.getElementById(`dp-${method}-${key}`);
    if (!el) { params[key] = defVal; continue; }
    if (el.type === "checkbox") { params[key] = el.checked; }
    else {
      const raw = el.value;
      params[key] = (raw !== "" && !isNaN(Number(raw))) ? Number(raw) : raw;
    }
  }
  return { method, params };
}
function populateDenoisingMethod(config) {
  // Another name of a method ("tv") is that method, with its own boxes; the save
  // sends a method this page has no boxes for back with none, and the server keeps
  // its stored parameters.
  const stored = String(config.denoising?.method || _shipped("denoising.method")).trim();
  const method = state.denoisingMethodAliases?.[stored.toLowerCase()] ?? stored;
  const savedParams = config.denoising?.params || {};
  const methodEl = document.getElementById("denoisingMethod");
  setMenu(methodEl, method);
  renderDenoisingParams(method);
  // Every method's boxes, not only the stored one's: a method chosen later is
  // shown at its shipped parameters (the boxes carry no value of their own).
  for (const m of DENOISING_PARAM_GROUPS) {
    const saved = m === method ? savedParams : {};
    for (const [key, defVal] of Object.entries(_denoisingDefaults(m))) {
      const el = document.getElementById(`dp-${m}-${key}`);
      if (!el) continue;
      const val = saved[key] !== undefined ? saved[key] : defVal;
      // Read by its text: Boolean("false") is true.
      if (el.type === "checkbox") el.checked = storedOn(val);
      else if (el.tagName === "SELECT") setMenu(el, val);
      else el.value = String(val);
    }
  }
}

function renderSplitsTable(splits, emptyMessage) {
  const container = document.getElementById("splitsTableContainer");
  if (!container) return;
  container.innerHTML = "";
  if (!splits.length) {
    const hint = document.createElement("span");
    hint.style.cssText = "color:var(--text-muted);font-size:13px;";
    hint.textContent = emptyMessage ||
      "No splits defined. Click \"+ Add split\" to add named time segments.";
    container.appendChild(hint);
    return;
  }
  const table = document.createElement("table");
  table.className = "range-table"; table.style.maxWidth = "480px";
  table.innerHTML = "<thead><tr><th>Name</th><th>Start frame</th><th>End frame</th><th></th></tr></thead>";
  const tbody = document.createElement("tbody");
  for (const [name, startFrame, endFrame] of splits)
    tbody.appendChild(_splitRow(name, startFrame, endFrame, true));
  table.appendChild(tbody);
  container.appendChild(table);
}
// One table row as the save sends it: [name, start, End]. End left blank → null
// → the server derives it contiguously (next split's start − 1). A half-filled
// row (no name, or no start) is sent as it is, so the save's answer can name it
// instead of the row vanishing here; a wholly blank row (one just added) is not
// sent.
// Start and End go as typed (`asTyped`), so the save names a 12.5 instead of
// storing 12.
export function splitRowPayload(nameRaw, startRaw, endRaw) {
  const name = String(nameRaw ?? "").trim();
  const start = asTyped(startRaw) ?? "";
  const end = asTyped(endRaw);
  if (!name && start === "" && end === null) return null;
  return [name, start, end];
}
function collectSplitRows() {
  const rows = document.querySelectorAll("#splitsTableContainer tbody tr");
  const splits = [];
  for (const row of rows) {
    const inputs = row.querySelectorAll("input");
    const sent = splitRowPayload(inputs[0]?.value, inputs[1]?.value, inputs[2]?.value);
    if (sent) splits.push(sent);
  }
  return splits;
}
// The table's rows for a config: [name, start, End]. End is blank (null) for a
// split the last save of the table left blank (`splits.auto_ends`), so saving
// the table again sends it blank and it still follows the next split's start.
// A config with no such record shows every End as a number.
// The record alone is not enough: a `range` edited by hand (a gap typed into the
// file) while its name is still listed would be drawn blank, and the next save
// would close the gap. So an End is blank only when the stored End is also what
// a blank End resolves to, the frame before the next split's start. The last
// split has no next start and the page does not know the last frame, so there
// the record is trusted.
export function splitTableRows(config) {
  const splitRanges = config.splits?.split_ranges;
  if (!Array.isArray(splitRanges)) return [];
  const autoEnds = config.splits?.auto_ends;
  const blank = new Set(Array.isArray(autoEnds) ? autoEnds : []);
  const starts = splitRanges.map(r => Number(r.start_frame));
  return splitRanges.map((r, i) => {
    const end = Array.isArray(r.range) ? r.range[1] : null;
    if (end === null || !blank.has(r.name)) return [r.name, r.start_frame, end];
    // The save resolves in start order; the next split is the next entry there.
    const later = starts.filter((s, j) => j !== i && (s > starts[i] || (s === starts[i] && j > i)));
    if (!later.length) return [r.name, r.start_frame, null];
    const derived = Math.max(starts[i], Math.min(...later) - 1);
    return [r.name, r.start_frame, Number(end) === derived ? null : end];
  });
}
// What a save of the table did to the rows, for the line beside the table: the
// rows it left out, the Ends it pulled back, the splits that overlap.
export function splitSaveNote(data) {
  const notes = Array.isArray(data?.notes) ? data.notes : [];
  return notes.length ? "Saved, but: " + notes.join("; ") + "." : "";
}
function populateSplits(config) {
  const splits = splitTableRows(config);
  // "No splits defined" is correct for an unsplit experiment but wrong for an
  // origin staged elsewhere, where they may well be defined — in the other copy.
  renderSplitsTable(splits, elsewhereNote(config));
}

function _getPixelSize() {
  const input = document.querySelector("#growthPixelSizeUmContainer input[type=number]");
  const v = input ? parseFloat(input.value) : NaN;
  return (isFinite(v) && v > 0) ? v : null;
}

// The pixel-size field, or NOTHING. Sending the rendered value on every
// unrelated autosave is what once replaced a stored calibration with the
// default, so the key is omitted until the box is actually edited
// (or Detect fills it) and the deep-merge keeps what is stored. ONE value for
// every channel since schema 12.
function _pixelSizeField() {
  const container = document.getElementById("growthPixelSizeUmContainer");
  if (!container || container.dataset.dirty !== "1") return {};
  const v = _getPixelSize();
  return v == null ? {} : { growthPixelSizeUm: v };
}

// One µm/px box. A pre-schema-12 per-channel map shows its first value — what
// every run read from it (`_resolve_pixel_size_um`) — and saving stores that.
function _renderPixelSizeInput(raw, { dirty = false } = {}) {
  const container = document.getElementById("growthPixelSizeUmContainer");
  if (!container) return;
  let value = raw;
  if (value && typeof value === "object") {
    value = Object.values(value).find(v => typeof v === "number" && v > 0);
  }
  if (!(typeof value === "number" && value > 0)) value = _shipped("growth_analysis.pixel_size_um");
  container.innerHTML = "";
  container.dataset.dirty = dirty ? "1" : "";
  const input = document.createElement("input");
  input.type = "number";
  input.min = "0.0001";
  input.max = "100";
  input.step = "0.0001";
  input.style.width = "80px";
  input.value = parseFloat(Number(value).toPrecision(6));
  input.addEventListener("input", () => {
    container.dataset.dirty = "1";  // only an edited field is sent
  });
  container.appendChild(input);
}

// With use_denoised on, the identity rule measures denoised fluorescence.
function _updateUseDenoisedWarning() {
  const warn = document.getElementById("segUseDenoisedWarning");
  if (warn) warn.style.display = document.getElementById("segUseDenoised")?.checked ? "" : "none";
}

// What Range low/high MEAN depends on the mode: percentiles under
// hybrid and percentile, an h⁻¹ window under absolute, nothing under legacy. The
// values are never rewritten here (an autosave would store them): only the unit
// hints, and the line saying which window absolute draws with while Range is
// still the shipped percentile pair (growth_movies.SHIPPED_PERCENTILE_RANGE →
// ABSOLUTE_DEFAULT_WINDOW; a test holds both pairs to the runner's).
const SHIPPED_PERCENTILE_RANGE = [5, 95];
const ABSOLUTE_DEFAULT_WINDOW = [0, 0.7];
const BRIGHTNESS_RANGE_UNITS = { hybrid: "percentile", percentile: "percentile", absolute: "h⁻¹", legacy: "not read" };

function _updateBrightnessRangeHints() {
  const mode = document.getElementById("growthBrightnessMode")?.value ?? _shipped("growth_movies.brightness_scale.mode");
  const unit = BRIGHTNESS_RANGE_UNITS[mode] ?? "percentile";
  for (const id of ["growthBrightnessLoUnit", "growthBrightnessHiUnit"]) {
    const hint = document.getElementById(id);
    if (hint) hint.textContent = unit;
  }
  const note = document.getElementById("growthBrightnessAbsoluteNote");
  if (!note) return;
  const lo = Number(document.getElementById("growthBrightnessLo")?.value);
  const hi = Number(document.getElementById("growthBrightnessHi")?.value);
  const shipped = lo === SHIPPED_PERCENTILE_RANGE[0] && hi === SHIPPED_PERCENTILE_RANGE[1];
  note.textContent = `Range ${SHIPPED_PERCENTILE_RANGE[0]}–${SHIPPED_PERCENTILE_RANGE[1]} is the default percentile pair, not an h⁻¹ window: `
    + `the movies draw with ${ABSOLUTE_DEFAULT_WINDOW[0]}–${ABSOLUTE_DEFAULT_WINDOW[1]} h⁻¹. Set Range low/high to choose another window.`;
  note.style.display = mode === "absolute" && shipped ? "" : "none";
}

function _updateGfpDerivationToggle() {
  const shown = document.getElementById("segIdentityRule")?.value ?? "";
  // A stored rule that is none of these runs as the shipped one.
  const rule = Object.hasOwn(_IDENTITY_RULE_LABELS, shown) ? shown : _shipped("segmentation.gfp_derivation.identity_rule");
  const validated = rule === "validated";
  const plane = rule === "plane";
  const ratioThrField = document.getElementById("segRatioThresholdField");
  // The calibrated bar is read by BOTH rules: validated uses it alone, plane uses it
  // only where a cell clears both floors (the one place a ratio is sound).
  if (ratioThrField) ratioThrField.style.opacity = (validated || plane) ? "" : "0.4";
  const ratioThr = document.getElementById("segRatioThreshold");
  if (ratioThr) ratioThr.disabled = !(validated || plane);
  // Plane floor is the plane rule's alone. Min corroborated cells is NOT dimmed:
  // every rule reads it (the orphan gate and the presence window).
  const planeFloorField = document.getElementById("segPlaneFloorField");
  if (planeFloorField) planeFloorField.style.opacity = plane ? "" : "0.4";
  const planeFloor = document.getElementById("segPlaneFloor");
  if (planeFloor) planeFloor.disabled = !plane;
}

function _updateRadiusPreview() {
  // A single fixed-name base dir + a distance/ tree: one manual_<R>um per
  // configured distance (the derived `auto` is retired).
  const el = document.getElementById("growthRadiusDirPreview");
  if (el) el.textContent = "whole_chamber/radius_analysis/  (+ distance/manual_<R>um/, one per Interface distance)";
}


// ── Stage accordions: collapsed-summary text + open/closed persistence ──────
const _DENOISE_LABELS = { wavelet: "wavelet", tv_chambolle: "total variation", bilateral: "bilateral", nl_means: "NL-means" };
// The identity rules the select offers, each with its summary word.
const _IDENTITY_RULE_LABELS = { validated: "validated", mask_only: "mask only", plane: "plane (v2)" };

function _accMeta(id, text) {
  const el = document.getElementById("acc-meta-" + id);
  if (el) el.textContent = text || "";
}
function _v(id) { return document.getElementById(id)?.value ?? ""; }
function _c(id) { return document.getElementById(id)?.checked ?? false; }

// The images on Pipeline Settings cut into chambers, with their chambers'
// names, as last drawn.
let _imageChambers = {};

/* The positions the save sends (`chamberBoxValues`): the image's name alone
 * when every one of its chambers is ticked. */
function _selectedPositionValues() {
  return chamberBoxValues("settingsPositions", _imageChambers);
}

// Fill each collapsed stage's one-line summary from current control values.
function updateStageSummaries() {
  const nPos = _selectedPositionValues().length;
  const channels = checkboxGroupValues("settingsChannels");
  const nCh = channels.length;
  // The preview takes what the stage would: an image's chambers, not the image.
  fillSegPreview(
    _selectedPositionValues().flatMap(name => _imageChambers[name] || [name]), channels);
  _accMeta("data", `${nPos} position${nPos === 1 ? "" : "s"} · ${nCh} channel${nCh === 1 ? "" : "s"}`);

  const method = _v("denoisingMethod") || _shipped("denoising.method");
  _accMeta("denoise", `${_DENOISE_LABELS[method] || method} · CPU`);

  const rule = _v("segIdentityRule") || _shipped("segmentation.gfp_derivation.identity_rule");
  _accMeta("seg", _c("segDeriveGFP") ? `Omnipose · identity ${_IDENTITY_RULE_LABELS[rule] ?? rule}` : "Omnipose · GFP segmented");
  _accMeta("track", _v("trackMethod") === "packtrack" ? "PackTrack"
    : `STRACK · ${_v("trackMaxDist")} px · ${_c("trackUseMomentum") ? "momentum on" : "momentum off"}`);
  _accMeta("growth", `whole chamber + interface · min ${_v("growthMinImageNumber")} frames`);
  _accMeta("growthtime", `per scope · min ${_v("growthTimeMinFrames")} frames`);
  _accMeta("growthviz", `smoothing ${_v("growthSmoothingWindow")} · α ${_v("growthSigAlpha")}`);
  _accMeta("radius", `${_v("growthDistancesMicrons") || "no"} µm · cut ${_v("growthRadiusMoviesThreshold")}`);
  _accMeta("radiusmovies", _c("growthRadiusMoviesSkip") ? "skipped" : "one movie per distance");
  _accMeta("compute", `${_v("computeBackend") || _shipped("compute.backend")} · ≤${_v("computeMaxGpuJobs")} GPU jobs`);
}

const _ACC_STATE_KEY = "fc-settings-accordions";
function _saveAccState() {
  const st = {};
  document.querySelectorAll(".stage-acc[id]").forEach(d => { st[d.id] = d.open; });
  try { localStorage.setItem(_ACC_STATE_KEY, JSON.stringify(st)); } catch { /* storage unavailable */ }
}
// Restore each accordion's remembered open/closed state (default markup wins if unseen).
function _initAccordions() {
  let st = {};
  try { st = JSON.parse(localStorage.getItem(_ACC_STATE_KEY)) || {}; } catch { st = {}; }
  document.querySelectorAll(".stage-acc[id]").forEach(d => {
    if (Object.prototype.hasOwnProperty.call(st, d.id)) d.open = st[d.id];
    d.addEventListener("toggle", _saveAccState);
  });
}

/* ── Staleness ───────────────────────────────────────────────────────────────
 * Pipeline Settings is painted from the config, but other sections WRITE the
 * config it is painted from. The Bio2TIFF scan saves the positions and channels,
 * and that save lands through the silent `mergeConfig`, which never repaints.
 * So on a fresh experiment the section kept its pre-scan "No positions detected
 * yet" through export and Finish Crop, until a reload repainted it.
 *
 * A merge written by ANOTHER section marks this one stale. Entering the tab
 * repaints a stale section, unless it holds an edit the server has not
 * acknowledged. That exception is the clobber `mergeConfig` exists to prevent. A
 * clean section's DOM equals the config it was saved into, so the repaint
 * changes only what the other section wrote. */
const _OWN_SAVE_KEYS = ["pipeline", "splits"];
let _staleBy = null;

export function markPipelineSettingsStale(byKey) {
  if (_OWN_SAVE_KEYS.includes(byKey)) return;
  _staleBy = byKey || "(unkeyed merge)";
}

export function refreshStalePipelineSettings(config = state.currentConfig) {
  if (!_staleBy || hasUnsavedEdits(..._OWN_SAVE_KEYS)) return false;
  // Same breadcrumb shape as setConfig's, so a console transcript shows a
  // repaint happened and which save caused it.
  console.info("[friendchip] repainted Pipeline Settings", {
    after: _staleBy,
    positions: (config.positions?.selected || []).length,
    channels: (config.channels?.selected || []).length,
  });
  populatePipelineSettings(config);
  return true;
}

export function populatePipelineSettings(config) {
  _staleBy = null;
  // What an earlier save clamped is in the boxes now; another experiment's
  // line would name its keys here.
  _showPipelineAdjusted("");
  const allPositions = availablePositions(config);
  const allChannels = availableChannels(config);
  const selPositions = selectedPositionNames(config);
  const selChannels = selectedChannelNames(config);
  // An ORIGIN whose work is staged elsewhere carries none of this — the scan,
  // the channels and the splits were all written to the working copy. The bare
  // "No options detected yet." then reads as a broken page rather than as the
  // wrong copy, which is exactly how staged settings came to look lost.
  // renderCheckboxGroup applies elsewhereNote() itself, so every group below
  // (and every one added later) says where they are without being told.
  // The door applies elsewhereNote() before either `emptyMessage`, and adds the
  // "Go to Bio2TIFF" button (emptyMessage + goto) when genuinely unscanned.
  const noPositions = noneDetected("positions");
  const noChannels = noneDetected("channels");
  // Each chamber of an image cut into chambers gets its own box, after its
  // image, and the image's box stands for all of them: a chamber
  // had a box only when the selection already named it.
  _imageChambers = renderPositionBoxes("settingsPositions", config, allPositions,
    selPositions.length ? selPositions : allPositions, selPositions, noPositions, "setup");
  renderCheckboxGroup("settingsChannels", allChannels, selChannels.length ? selChannels : allChannels, noChannels, "setup");
  const denoisingOptions = selChannels.length ? selChannels : allChannels;
  // A list names the channels and a bare name is a one-item list; anything
  // else (the shipped "*") is every channel, as the denoising stage reads it
  // (`resolve_denoise_channels`). Drawn unticked, the next save sent [].
  const savedDenoising = config.denoising?.channels;
  const savedName = typeof savedDenoising === "string" ? savedDenoising.trim() : "";
  const denoisingTicked = Array.isArray(savedDenoising) ? savedDenoising
    : (savedName && savedName !== "*") ? [savedName] : denoisingOptions;
  renderCheckboxGroup("denoisingChannels", denoisingOptions, denoisingTicked);
  populateDenoisingMethod(config);
  populateSplits(config);
  const seg = config.segmentation || {};
  const segUseDenoised = document.getElementById("segUseDenoised");
  if (segUseDenoised) segUseDenoised.checked = storedOn(seg.use_denoised ?? _shipped("segmentation.use_denoised"));
  _updateUseDenoisedWarning();
  const segDeriveGFP = document.getElementById("segDeriveGFP");
  if (segDeriveGFP) segDeriveGFP.checked = storedOn(seg.derive_gfp_from_phase ?? _shipped("segmentation.derive_gfp_from_phase"));
  const segDeriveMCherry = document.getElementById("segDeriveMCherry");
  if (segDeriveMCherry) segDeriveMCherry.checked = storedOn(seg.derive_mcherry_from_phase ?? _shipped("segmentation.derive_mcherry_from_phase"));
  const gfpDeriv = seg.gfp_derivation || {};
  const segIdentityRule = document.getElementById("segIdentityRule");
  setMenu(segIdentityRule, gfpDeriv.identity_rule || _shipped("segmentation.gfp_derivation.identity_rule"));
  const segRatioThreshold = document.getElementById("segRatioThreshold");
  if (segRatioThreshold) segRatioThreshold.value = gfpDeriv.calibrated_ratio_threshold ?? _shipped("segmentation.gfp_derivation.calibrated_ratio_threshold");
  const segPlaneFloor = document.getElementById("segPlaneFloor");
  if (segPlaneFloor) segPlaneFloor.value = gfpDeriv.plane_floor ?? _shipped("segmentation.gfp_derivation.plane_floor");
  const segMinCorroborated = document.getElementById("segMinCorroborated");
  if (segMinCorroborated) segMinCorroborated.value = gfpDeriv.min_corroborated_cells ?? _shipped("segmentation.gfp_derivation.min_corroborated_cells");
  _updateGfpDerivationToggle();
  const trk = config.tracking || {};
  const stageChannelOptions = selChannels.length ? selChannels : allChannels;
  renderCheckboxGroup("trackChannels", stageChannelOptions, Array.isArray(trk.channels) ? trk.channels : []);
  const trackMethod = document.getElementById("trackMethod");
  setMenu(trackMethod, trk.method || _shipped("tracking.method"));
  const trackMaxDist = document.getElementById("trackMaxDist");
  if (trackMaxDist) trackMaxDist.value = trk.max_distance ?? _shipped("tracking.max_distance");
  const trackMaxAngle = document.getElementById("trackMaxAngle");
  if (trackMaxAngle) trackMaxAngle.value = trk.max_angle ?? _shipped("tracking.max_angle");
  const trackUseGpu = document.getElementById("trackUseGpu");
  if (trackUseGpu) trackUseGpu.checked = storedOn(trk.use_gpu ?? _shipped("tracking.use_gpu"));
  const trackUseMomentum = document.getElementById("trackUseMomentum");
  if (trackUseMomentum) trackUseMomentum.checked = storedOn(trk.use_momentum ?? _shipped("tracking.use_momentum"));
  const trackMomentumWeight = document.getElementById("trackMomentumWeight");
  if (trackMomentumWeight) trackMomentumWeight.value = trk.momentum_weight ?? _shipped("tracking.momentum_weight");
  const trackDivisionAreaBand = document.getElementById("trackDivisionAreaBand");
  if (trackDivisionAreaBand) {
    trackDivisionAreaBand.value = Array.isArray(trk.division_area_band) && trk.division_area_band.length === 2
      ? `${trk.division_area_band[0]}, ${trk.division_area_band[1]}` : "";
  }
  const trackMaxGpuJobs = document.getElementById("trackMaxGpuJobs");
  if (trackMaxGpuJobs) trackMaxGpuJobs.value = trk.max_gpu_jobs ?? _shipped("tracking.max_gpu_jobs");
  const segMaxGpuJobs = document.getElementById("segMaxGpuJobs");
  if (segMaxGpuJobs) segMaxGpuJobs.value = seg.max_gpu_jobs ?? _shipped("segmentation.max_gpu_jobs");
  const segOmni = seg.omnipose || {};
  const segMaskThreshold = document.getElementById("segMaskThreshold");
  if (segMaskThreshold) segMaskThreshold.value = segOmni.mask_threshold ?? _shipped("segmentation.omnipose.mask_threshold");
  const segTile = document.getElementById("segTile");
  if (segTile) segTile.checked = storedOn(segOmni.tile ?? _shipped("segmentation.omnipose.tile"));
  const segPresmoothSigma = document.getElementById("segPresmoothSigma");
  if (segPresmoothSigma) segPresmoothSigma.value = segOmni.presmooth_sigma ?? _shipped("segmentation.omnipose.presmooth_sigma");
  const segMinSize = document.getElementById("segMinSize");
  if (segMinSize) segMinSize.value = segOmni.min_size ?? _shipped("segmentation.omnipose.min_size");
  const segFlowThreshold = document.getElementById("segFlowThreshold");
  if (segFlowThreshold) segFlowThreshold.value = segOmni.flow_threshold ?? _shipped("segmentation.omnipose.flow_threshold");
  // Blank = the built-in model, which the placeholder names.
  const segModelPhase = document.getElementById("segModelPhase");
  setMenu(segModelPhase, segOmni.model_phase ?? "", { exact: true });
  const segModelFluorescence = document.getElementById("segModelFluorescence");
  setMenu(segModelFluorescence, segOmni.model_fluorescence ?? "", { exact: true });
  renderCheckboxGroup("segOmniChannels", stageChannelOptions, Array.isArray(segOmni.channels) ? segOmni.channels : ["Phase"]);
  const lin = config.lineage || {};
  renderCheckboxGroup("lineageChannels", stageChannelOptions, Array.isArray(lin.channels) ? lin.channels : []);
  const linSkipCellProps = document.getElementById("linSkipCellProps");
  if (linSkipCellProps) linSkipCellProps.checked = storedOn(lin.skip_cell_props ?? _shipped("lineage.skip_cell_props"));
  const gmov = config.growth_movies || {};
  const gsig = config.growth_significance || {};
  // Same precedence the RUNNERS use (resolve_expt_config: stage key -> global ->
  // metadata sheet). The select used to stop at the global and render "" as
  // "Default (GFP=green, mCherry=red)" on an experiment whose sheet says
  // Prototroph + Auxotroph — while the growth runners were already reading that
  // sheet and drawing ProtAux. The control has to describe the run.
  const detectedPreset = (state.detected || {}).colour_preset || "";
  const savedExptConfig = gmov.expt_config || gsig.expt_config || (config.general || {}).experiment_type || "";
  const sharedExptConfig = savedExptConfig || detectedPreset;
  const growthExptConfig = document.getElementById("growthExptConfig");
  if (growthExptConfig) {
    setMenu(growthExptConfig, sharedExptConfig, { exact: true });
    // "What is displayed came from detection, not from the config." Cleared the
    // moment the user picks something, which is the only thing that makes it an
    // override. See `_exptTypeField`.
    growthExptConfig.dataset.detectedOnly = savedExptConfig ? "" : "1";
    if (!growthExptConfig.dataset.overrideWired) {
      growthExptConfig.dataset.overrideWired = "1";
      growthExptConfig.addEventListener("change", () => {
        growthExptConfig.dataset.detectedOnly = "";
      });
    }
  }
  const growthExperimentGroup = document.getElementById("growthExperimentGroup");
  if (growthExperimentGroup) growthExperimentGroup.value = (config.general || {}).experiment_group || "";
  const exptProvenance = document.getElementById("growthExptConfigProvenance");
  if (exptProvenance) {
    const show = !savedExptConfig && detectedPreset;
    exptProvenance.textContent = show
      ? `Detected from ${(state.detected || {}).source} (not saved).`
      : "";
    exptProvenance.style.display = show ? "" : "none";
  }
  const growthSkipMovies = document.getElementById("growthSkipMovies");
  if (growthSkipMovies) growthSkipMovies.checked = storedOn(gmov.skip_movies ?? _shipped("growth_movies.skip_movies"));
  const growthUnfilteredMovies = document.getElementById("growthUnfilteredMovies");
  if (growthUnfilteredMovies) growthUnfilteredMovies.checked = storedOn(gmov.unfiltered_movies ?? _shipped("growth_movies.unfiltered_movies"));
  const growthSmoothingWindow = document.getElementById("growthSmoothingWindow");
  if (growthSmoothingWindow) growthSmoothingWindow.value = gmov.movie_smoothing_window ?? _shipped("growth_movies.movie_smoothing_window");
  const growthSmoothingMethod = document.getElementById("growthSmoothingMethod");
  setMenu(growthSmoothingMethod, gmov.movie_smoothing_method || _shipped("growth_movies.movie_smoothing_method"));
  const growthSmoothingMinObs = document.getElementById("growthSmoothingMinObs");
  if (growthSmoothingMinObs) growthSmoothingMinObs.value = gmov.movie_smoothing_min_obs ?? _shipped("growth_movies.movie_smoothing_min_obs");
  const bs = gmov.brightness_scale || {};
  const growthBrightnessMode = document.getElementById("growthBrightnessMode");
  setMenu(growthBrightnessMode, bs.mode || _shipped("growth_movies.brightness_scale.mode"));
  const bsRange = Array.isArray(bs.range) && bs.range.length === 2 ? bs.range : _shippedList("growth_movies.brightness_scale.range");
  const growthBrightnessLo = document.getElementById("growthBrightnessLo");
  if (growthBrightnessLo) growthBrightnessLo.value = bsRange[0] ?? "";
  const growthBrightnessHi = document.getElementById("growthBrightnessHi");
  if (growthBrightnessHi) growthBrightnessHi.value = bsRange[1] ?? "";
  const bsClamp = Array.isArray(bs.clamp) && bs.clamp.length === 2 ? bs.clamp : _shippedList("growth_movies.brightness_scale.clamp");
  const growthBrightnessClampLo = document.getElementById("growthBrightnessClampLo");
  if (growthBrightnessClampLo) growthBrightnessClampLo.value = bsClamp[0] ?? "";
  const growthBrightnessClampHi = document.getElementById("growthBrightnessClampHi");
  if (growthBrightnessClampHi) growthBrightnessClampHi.value = bsClamp[1] ?? "";
  _updateBrightnessRangeHints();  // populate fires no change event
  renderCheckboxGroup("growthMoviesChannels", stageChannelOptions, Array.isArray(gmov.channels) ? gmov.channels : []);
  const growthSigMetric = document.getElementById("growthSigMetric");
  setMenu(growthSigMetric, gsig.metric || _shipped("growth_significance.metric"), { exact: true });
  const growthSigAlpha = document.getElementById("growthSigAlpha");
  if (growthSigAlpha) growthSigAlpha.value = gsig.alpha ?? _shipped("growth_significance.alpha");
  const growthSigDormant = document.getElementById("growthSigDormant");
  if (growthSigDormant) growthSigDormant.value = gsig.dormant_threshold ?? _shipped("growth_significance.dormant_threshold");
  const sca = config.single_cell_analysis || {};
  const singleCellFilamentPct = document.getElementById("singleCellFilamentPct");
  if (singleCellFilamentPct) singleCellFilamentPct.value = sca.filament_percentile ?? _shipped("single_cell_analysis.filament_percentile");
  const singleCellLongCellUm = document.getElementById("singleCellLongCellUm");
  if (singleCellLongCellUm) singleCellLongCellUm.value = sca.long_cell_threshold_um ?? _shipped("single_cell_analysis.long_cell_threshold_um");
  const singleCellIntensity = document.getElementById("singleCellIntensity");
  if (singleCellIntensity) singleCellIntensity.checked = storedOn(sca.intensity_analysis ?? _shipped("single_cell_analysis.intensity_analysis"));
  const gda = config.growth_depth_analysis || {};
  const growthDepthBin = document.getElementById("growthDepthBinMicrons");
  if (growthDepthBin) growthDepthBin.value = gda.depth_bin_microns ?? _shipped("growth_depth_analysis.depth_bin_microns");
  const chamber = config.chamber || {};
  const chamberWidth = document.getElementById("chamberWidthMicrons");
  if (chamberWidth) chamberWidth.value = chamber.chamber_width_microns ?? _shipped("chamber.chamber_width_microns");
  const chamberDepth = document.getElementById("chamberDepthMicrons");
  if (chamberDepth) chamberDepth.value = chamber.chamber_depth_microns ?? _shipped("chamber.chamber_depth_microns");
  const im = config.interaction_model || {};
  const setIM = (id, val) => { const el = document.getElementById(id); if (el) el.value = val; };
  setIM("interactionFrameStride", im.frame_stride ?? _shipped("interaction_model.frame_stride"));
  setIM("interactionLambdaMin", im.screening_length_min_um ?? im.lambda_min_microns ?? _shipped("interaction_model.screening_length_min_um"));
  setIM("interactionLambdaMax", im.screening_length_max_um ?? im.lambda_max_microns ?? _shipped("interaction_model.screening_length_max_um"));
  const dq = config.data_quality || {};
  const setDQ = (id, val) => { const el = document.getElementById(id); if (el) el.value = val; };
  setDQ("dataQualityQcPositions", dq.qc_positions ?? _shipped("data_quality.qc_positions"));
  setDQ("dataQualityQcPositionSeed", dq.qc_position_seed ?? _shipped("data_quality.qc_position_seed"));
  setDQ("dataQualityParitySampleFrames", dq.parity_sample_frames ?? _shipped("data_quality.parity_sample_frames"));
  setDQ("dataQualityParityRelTol", dq.parity_rel_tol ?? _shipped("data_quality.parity_rel_tol"));
  setDQ("dataQualityMontageNTracks", dq.montage_n_tracks ?? _shipped("data_quality.montage_n_tracks"));
  setDQ("dataQualityMinTrackFrames", dq.min_track_frames ?? _shipped("data_quality.min_track_frames"));
  setDQ("dataQualityIdSwitchJumpFactor", dq.id_switch_jump_factor ?? _shipped("data_quality.id_switch_jump_factor"));
  setDQ("dataQualityAreaRatioMax", dq.area_ratio_max ?? _shipped("data_quality.area_ratio_max"));
  const ls = config.lineage_selection || {};
  const setLS = (id, val) => { const el = document.getElementById(id); if (el) el.value = val; };
  setLS("lineageSelectionBins", ls.n_phenotype_bins ?? _shipped("lineage_selection.n_phenotype_bins"));
  setLS("lineageSelectionMinTracks", ls.min_tracks_per_group ?? _shipped("lineage_selection.min_tracks_per_group"));
  setLS("lineageSelectionBoundaryMargin", ls.boundary_margin_um ?? _shipped("lineage_selection.boundary_margin_um"));
  setLS("lineageSelectionEndFrame", ls.analysis_end_frame ?? "");
  const lineageSelectionIntensity = document.getElementById("lineageSelectionIntensity");
  if (lineageSelectionIntensity) lineageSelectionIntensity.checked = storedOn(ls.intensity_phenotype ?? _shipped("lineage_selection.intensity_phenotype"));
  const ga = config.growth_analysis || {};
  const gta = config.growth_time_analysis || {};
  const gra = config.growth_radius_analysis || {};
  const grm = config.growth_radius_movies || {};
  // The interface threshold lives in growth_radius_analysis since schema 6; the
  // control keeps its id. An unmigrated config still names it under the movies.
  const growthRadiusMoviesThreshold = document.getElementById("growthRadiusMoviesThreshold");
  // One cut per distance since schema 7 ({"5": 0.1, …}); a number = the same cut everywhere.
  const thr = gra.interface_threshold ?? grm.partner_fraction_threshold ?? _shipped("growth_radius_analysis.interface_threshold");
  if (growthRadiusMoviesThreshold) growthRadiusMoviesThreshold.value = (thr && typeof thr === "object")
    ? Object.entries(thr).sort((a, b) => Number(a[0]) - Number(b[0])).map(([d, c]) => `${d}: ${c}`).join(", ")
    : String(thr);
  const growthRadiusMoviesSkip = document.getElementById("growthRadiusMoviesSkip");
  if (growthRadiusMoviesSkip) growthRadiusMoviesSkip.checked = storedOn(grm.skip_movies ?? _shipped("growth_radius_movies.skip_movies"));
  const growthRadiusPrefix = document.getElementById("growthRadiusPrefix");
  if (growthRadiusPrefix) growthRadiusPrefix.value = gra.output_prefix ?? _shipped("growth_radius_analysis.output_prefix");
  // The sweep in µm (schema 6). These inputs were labelled µm while they held px.
  const rrange = Array.isArray(gra.radius_range_um) ? gra.radius_range_um : _shippedList("growth_radius_analysis.radius_range_um");
  const growthRadiusRangeMin = document.getElementById("growthRadiusRangeMin");
  if (growthRadiusRangeMin) growthRadiusRangeMin.value = rrange[0] ?? "";
  const growthRadiusRangeMax = document.getElementById("growthRadiusRangeMax");
  if (growthRadiusRangeMax) growthRadiusRangeMax.value = rrange[1] ?? "";
  const growthRadiusStep = document.getElementById("growthRadiusStep");
  if (growthRadiusStep) growthRadiusStep.value = gra.radius_step_um ?? _shipped("growth_radius_analysis.radius_step_um");
  const growthRadiusTolerance = document.getElementById("growthRadiusTolerance");
  if (growthRadiusTolerance) growthRadiusTolerance.value = gra.density_radius_tolerance ?? _shipped("growth_radius_analysis.density_radius_tolerance");
  const growthRadiusSelectedSplits = document.getElementById("growthRadiusSelectedSplits");
  if (growthRadiusSelectedSplits) growthRadiusSelectedSplits.value = Array.isArray(gra.selected_splits) ? gra.selected_splits.join(", ") : "";
  const growthMinPeakCorrelation = document.getElementById("growthMinPeakCorrelation");
  if (growthMinPeakCorrelation) growthMinPeakCorrelation.value = gra.min_peak_correlation ?? _shipped("growth_radius_analysis.min_peak_correlation");
  const growthDistancesMicrons = document.getElementById("growthDistancesMicrons");
  if (growthDistancesMicrons) {
    // An explicitly EMPTY list means "no fixed distances wanted" and must
    // round-trip as empty, not silently reset: only a non-list takes the default.
    const _d = Array.isArray(gra.distances_microns) ? gra.distances_microns : _shippedList("growth_radius_analysis.distances_microns");
    growthDistancesMicrons.value = _d.join(", ");
  }
  _updateRadiusPreview();
  // Filled on every paint, not only after a save: a config opened with the
  // clash already in it says so at once. Only the notes computed for
  // THIS experiment: another's are blank here until its own arrive.
  _showPipelineNotes(state.pipelineNotesSource === configSourceKey(config)
    ? state.pipelineNotes : []);
  _renderPixelSizeInput(ga.pixel_size_um);
  _populateFactorSelects(config);
  const growthTimeMinFrames = document.getElementById("growthTimeMinFrames");
  if (growthTimeMinFrames) growthTimeMinFrames.value = gta.min_frames ?? _shipped("growth_time_analysis.min_frames");
  const growthTimeSelectedSplits = document.getElementById("growthTimeSelectedSplits");
  if (growthTimeSelectedSplits) growthTimeSelectedSplits.value = Array.isArray(gta.selected_splits) ? gta.selected_splits.join(", ") : "";
  const growthCalculateGrowth = document.getElementById("growthCalculateGrowth");
  if (growthCalculateGrowth) growthCalculateGrowth.checked = storedOn(ga.calculate_growth ?? _shipped("growth_analysis.calculate_growth"));
  const growthTruncateAtJump = document.getElementById("growthTruncateAtJump");
  if (growthTruncateAtJump) growthTruncateAtJump.checked = storedOn(ga.truncate_at_jump ?? _shipped("growth_analysis.truncate_at_jump"));
  const growthMinImageNumber = document.getElementById("growthMinImageNumber");
  if (growthMinImageNumber) growthMinImageNumber.value = ga.min_image_number ?? _shipped("growth_analysis.min_image_number");
  const growthMinCellsPerFrame = document.getElementById("growthMinCellsPerFrame");
  if (growthMinCellsPerFrame) growthMinCellsPerFrame.value = ga.min_cells_per_frame ?? _shipped("growth_analysis.min_cells_per_frame");
  for (const [id, text] of _exclusionListTexts(config)) {
    const el = document.getElementById(id);
    if (el) el.value = text;
  }
  const growthSelectedSplits = document.getElementById("growthSelectedSplits");
  if (growthSelectedSplits) growthSelectedSplits.value = Array.isArray(ga.selected_splits) ? ga.selected_splits.join(", ") : "";
  const growthTimeBetweenImages = document.getElementById("growthTimeBetweenImages");
  if (growthTimeBetweenImages) growthTimeBetweenImages.value = ga.time_between_images_min ?? _shipped("growth_analysis.time_between_images_min");
  const growthRsquaredThreshold = document.getElementById("growthRsquaredThreshold");
  if (growthRsquaredThreshold) growthRsquaredThreshold.value = ga.rsquared_threshold ?? _shipped("growth_analysis.rsquared_threshold");
  const growthMaxStepRate = document.getElementById("growthMaxStepRate");
  if (growthMaxStepRate) growthMaxStepRate.value = ga.max_step_growth_rate_per_hour ?? '';  // blank, never a restated number: an unparseable field makes the server fall
  // back to the ONE Python default, whereas a hand-rounded literal here is saved
  // back verbatim and silently degrades the constant.
  const cmp = config.compute || {};
  const computeBackend = document.getElementById("computeBackend");
  // A pre-v0.18.0 config still says "ray"; the runner reads that as "native", so
  // show the select what will actually run rather than an option that is gone.
  const savedBackend = cmp.backend || _shipped("compute.backend");
  setMenu(computeBackend, savedBackend === "ray" ? "native" : savedBackend);
  const computeMaxGpuJobs = document.getElementById("computeMaxGpuJobs");
  // A 0, a blank or a negative is unset to the runners and reads as the shipped
  // default, so show that: the server's number (state.defaults), never a copy here.
  if (computeMaxGpuJobs) {
    computeMaxGpuJobs.value = cmp.max_gpu_jobs > 0
      ? cmp.max_gpu_jobs
      : state.defaults?.compute?.max_gpu_jobs ?? "";
  }
  const computeGpuMemPerJobMb = document.getElementById("computeGpuMemPerJobMb");
  if (computeGpuMemPerJobMb) computeGpuMemPerJobMb.value = cmp.gpu_mem_per_job_mb ?? _shipped("compute.gpu_mem_per_job_mb");
  const computeGpuMemHeadroom = document.getElementById("computeGpuMemHeadroom");
  if (computeGpuMemHeadroom) computeGpuMemHeadroom.value = cmp.gpu_mem_headroom ?? _shipped("compute.gpu_mem_headroom");
  const computeRamHeadroomFrac = document.getElementById("computeRamHeadroomFrac");
  if (computeRamHeadroomFrac) computeRamHeadroomFrac.value = cmp.ram_headroom_frac ?? _shipped("compute.ram_headroom_frac");
  const computeRamReserveGb = document.getElementById("computeRamReserveGb");
  if (computeRamReserveGb) computeRamReserveGb.value = cmp.ram_reserve_gb ?? _shipped("compute.ram_reserve_gb");
  const computeMaxRetries = document.getElementById("computeMaxRetries");
  if (computeMaxRetries) computeMaxRetries.value = cmp.max_retries ?? _shipped("compute.max_retries");
  const computeRetryBackoffS = document.getElementById("computeRetryBackoffS");
  if (computeRetryBackoffS) computeRetryBackoffS.value = cmp.retry_backoff_s ?? _shipped("compute.retry_backoff_s");
  const computeBio2tiffMaxPositions = document.getElementById("computeBio2tiffMaxPositions");
  if (computeBio2tiffMaxPositions) computeBio2tiffMaxPositions.value = cmp.bio2tiff_max_positions ?? _shipped("compute.bio2tiff_max_positions");
  const computeBio2tiffReadBatch = document.getElementById("computeBio2tiffReadBatch");
  if (computeBio2tiffReadBatch) computeBio2tiffReadBatch.value = cmp.bio2tiff_read_batch ?? _shipped("compute.bio2tiff_read_batch");
  const computeMaxCpus = document.getElementById("computeMaxCpus");
  if (computeMaxCpus) computeMaxCpus.value = cmp.max_cpus ?? _shipped("compute.max_cpus");
  const computeMaxRamGb = document.getElementById("computeMaxRamGb");
  if (computeMaxRamGb) computeMaxRamGb.value = cmp.max_ram_gb ?? _shipped("compute.max_ram_gb");
  const computeMaxGpus = document.getElementById("computeMaxGpus");
  if (computeMaxGpus) computeMaxGpus.value = cmp.max_gpus ?? _shipped("compute.max_gpus");
  updateStageSummaries();
}

export function renderSettingsValidation(issues) {
  const el = document.getElementById("settingsValidation");
  if (!el) return;
  const coreStages = ["bio2tiff", "crop", "denoising", "segmentation", "tracking"];
  const stageTitles = { bio2tiff: "Bio2TIFF", crop: "Crop/Stab", denoising: "Denoising", segmentation: "Segmentation", tracking: "Tracking" };
  el.innerHTML = "<div style='font-size:12px;color:var(--text-muted);font-weight:700;letter-spacing:.04em;margin-bottom:6px;'>STAGE READINESS</div>";
  const grid = document.createElement("div");
  grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px;";
  for (const stage of coreStages) {
    const stageIssues = issues[stage] || [];
    const ok = stageIssues.length === 0;
    const card = document.createElement("div");
    card.style.cssText = "padding:8px 12px;border-radius:6px;border:1px solid var(--border);font-size:13px;background:var(--surface-2);";
    const n = stageIssues.length;
    // safe-html: `ok`/`n` are a boolean and a count; `stage` comes from the
    // literal `coreStages` list above, never from data.
    const badge = `<span class="status ${ok ? "ok" : "bad"}" style="float:right;font-size:11px;">${ok ? "ready" : `${n} issue${n === 1 ? "" : "s"}`}</span>`;
    card.innerHTML = `${badge}<strong>${stageTitles[stage] || stage}</strong>`;
    if (!ok) {
      const ul = document.createElement("ul");
      ul.style.cssText = "margin:6px 0 0;padding-left:14px;font-size:11px;color:var(--text-muted);list-style:disc;";
      for (const msg of stageIssues.slice(0, 3)) {
        const li = document.createElement("li");
        li.textContent = msg.replace(/^.*?: /, "");
        ul.appendChild(li);
      }
      card.appendChild(ul);
    }
    grid.appendChild(card);
  }
  el.appendChild(grid);
}

export function initSettings() {
  _initAccordions();
  // Keep collapsed-stage summaries live as the user edits (delegated, cheap).
  const _settingsRoot = document.getElementById("section-settings");
  if (_settingsRoot) {
    _settingsRoot.addEventListener("input", updateStageSummaries);
    _settingsRoot.addEventListener("change", updateStageSummaries);
  }
  const _settingsChannelsEl = document.getElementById("settingsChannels");
  if (_settingsChannelsEl) _settingsChannelsEl.addEventListener("change", () => {
    const checked = checkboxGroupValues("settingsChannels");
    for (const groupId of ["denoisingChannels", "segOmniChannels", "trackChannels", "lineageChannels", "growthMoviesChannels"]) {
      const prev = new Set(checkboxGroupValues(groupId));
      renderCheckboxGroup(groupId, checked, checked.filter(ch => prev.has(ch)));
    }
  });
  const _denoisingMethodEl = document.getElementById("denoisingMethod");
  if (_denoisingMethodEl) _denoisingMethodEl.addEventListener("change", evt => renderDenoisingParams(evt.target.value));

  document.getElementById("segIdentityRule")?.addEventListener("change", _updateGfpDerivationToggle);
  document.getElementById("segUseDenoised")?.addEventListener("change", _updateUseDenoisedWarning);
  document.getElementById("growthBrightnessMode")?.addEventListener("change", _updateBrightnessRangeHints);
  for (const id of ["growthBrightnessLo", "growthBrightnessHi"]) {
    document.getElementById(id)?.addEventListener("input", _updateBrightnessRangeHints);
  }

  ["growthRadiusPrefix", "growthRadiusRangeMin", "growthRadiusRangeMax", "growthRadiusStep"].forEach(id => {
    document.getElementById(id)?.addEventListener("input", _updateRadiusPreview);
  });

  document.getElementById("detectPixelSize")?.addEventListener("click", async () => {
    const btn = document.getElementById("detectPixelSize");
    if (btn) btn.textContent = "…";
    try {
      const res = await api("/api/pixel-size");
      const data = await res.json();
      // The server picks the one value (`detected_pixel_size_um`), as `configure` does.
      if (typeof data.pixel_size_um === "number" && data.pixel_size_um > 0) {
        _renderPixelSizeInput(data.pixel_size_um, { dirty: true });
        if (data.note) log(`Pixel size: ${data.note}`);
        debounce("pipeline", _savePipeline);
      } else {
        log(data.error || "Could not detect pixel size from metadata");
      }
    } finally {
      if (btn) btn.textContent = "Detect";
    }
  });

  initSegPreview(_buildPipelineBody);
  wirePipelineAutosave();
}

// The factor role bindings, sent ONLY when the select actually knows its value.
// These ids were missing from _buildPipelineBody entirely, and the server mapped
// an absent key to "" — so every Pipeline Settings save cleared
// analysis.factors, and the dropdowns could never set it either. A select with
// just its blank option has not loaded yet (or the experiment has no factors);
// sending its "" would clear a binding made elsewhere, so omit it and let the
// server's deep-merge keep what is stored.
function _factorFields() {
  const out = {};
  for (const id of ["factorGroupBy", "factorDose"]) {
    const el = document.getElementById(id);
    if (el && el.options.length > 1) out[id] = el.value;
  }
  // A free-text field, so there is no "not populated yet" state to guard against
  // the way the selects have — but an ABSENT element still must not send "",
  // which the server would store as a real (empty) list meaning "unknown".
  const splits = document.getElementById("doseSplits");
  if (splits) out.doseSplits = splits.value;
  return out;
}

function _exptTypeField() {
  const el = document.getElementById("growthExptConfig");
  if (!el) return {};
  if (el.dataset.detectedOnly === "1") return {};
  return { exptType: el.value ?? "" };
}

function _buildPipelineBody() {
    const { method: denoisingMethod, params: denoisingParams } = getDenoisingParams();
    // No fallback default anywhere below: a missing or blank box sends nothing
    // parseable, and the server's `_pn` saves config.store.default_config()'s
    // value. A number restated here went stale. A missing
    // tick box or select is left out (undefined), and the server reads its own
    // default for an absent key.
    return {
      ..._factorFields(),
      positions: _selectedPositionValues(),
      channels: checkboxGroupValues("settingsChannels"),
      denoisingChannels: checkboxGroupValues("denoisingChannels"),
      denoisingMethod, denoisingParams,
      segUseDenoised: document.getElementById("segUseDenoised")?.checked,
      segDeriveGFP: document.getElementById("segDeriveGFP")?.checked,
      segDeriveMCherry: document.getElementById("segDeriveMCherry")?.checked,
      segIdentityRule: document.getElementById("segIdentityRule")?.value,
      // Every number box is sent as typed (parseFloat, whole-number boxes too):
      // the save cuts a fraction to a whole number and says so under the heading,
      // where parseInt here cut 2.7 to 2 before the save could see it.
      segRatioThreshold: parseFloat(document.getElementById("segRatioThreshold")?.value ?? ""),
      segPlaneFloor: parseFloat(document.getElementById("segPlaneFloor")?.value ?? ""),
      segMinCorroborated: parseFloat(document.getElementById("segMinCorroborated")?.value ?? ""),
      trackMethod: document.getElementById("trackMethod")?.value,
      trackMaxDist: parseFloat(document.getElementById("trackMaxDist")?.value ?? ""),
      trackMaxAngle: parseFloat(document.getElementById("trackMaxAngle")?.value ?? ""),
      trackUseGpu: document.getElementById("trackUseGpu")?.checked,
      trackUseMomentum: document.getElementById("trackUseMomentum")?.checked,
      trackMomentumWeight: parseFloat(document.getElementById("trackMomentumWeight")?.value ?? ""),
      // Sent as the raw string: blank = OFF (the server must not fall back to the
      // default on blank). A missing box is left out, so the server saves its
      // default rather than reading a blank it was never typed.
      trackDivisionAreaBand: document.getElementById("trackDivisionAreaBand")?.value,
      trackMaxGpuJobs: parseFloat(document.getElementById("trackMaxGpuJobs")?.value ?? ""),
      segMaxGpuJobs: parseFloat(document.getElementById("segMaxGpuJobs")?.value ?? ""),
      segMaskThreshold: parseFloat(document.getElementById("segMaskThreshold")?.value ?? ""),
      segTile: document.getElementById("segTile")?.checked,
      segPresmoothSigma: parseFloat(document.getElementById("segPresmoothSigma")?.value ?? ""),
      segMinSize: parseFloat(document.getElementById("segMinSize")?.value ?? ""),
      segFlowThreshold: parseFloat(document.getElementById("segFlowThreshold")?.value ?? ""),
      segModelPhase: document.getElementById("segModelPhase")?.value,
      segModelFluorescence: document.getElementById("segModelFluorescence")?.value,
      segOmniChannels: checkboxGroupValues("segOmniChannels"),
      trackChannels: checkboxGroupValues("trackChannels"),
      lineageChannels: checkboxGroupValues("lineageChannels"),
      linSkipCellProps: document.getElementById("linSkipCellProps")?.checked,
      // Omitted while the select is merely SHOWING a metadata-derived preset: sending
      // it froze that detection into an explicit override in eight config sections on
      // any unrelated autosave, after which a corrected sheet no longer controlled the
      // run (the UI's display-only contract for a metadata-derived
      // preset). The server reads an absent key as "derive", which is
      // what the UI is displaying.
      ..._exptTypeField(),
      growthExperimentGroup: document.getElementById("growthExperimentGroup")?.value ?? "",
      growthSkipMovies: document.getElementById("growthSkipMovies")?.checked,
      growthUnfilteredMovies: document.getElementById("growthUnfilteredMovies")?.checked,
      growthSmoothingWindow: parseFloat(document.getElementById("growthSmoothingWindow")?.value ?? ""),
      growthSmoothingMethod: document.getElementById("growthSmoothingMethod")?.value,
      growthSmoothingMinObs: parseFloat(document.getElementById("growthSmoothingMinObs")?.value ?? ""),
      growthBrightnessMode: document.getElementById("growthBrightnessMode")?.value,
      growthBrightnessLo: parseFloat(document.getElementById("growthBrightnessLo")?.value ?? ""),
      growthBrightnessHi: parseFloat(document.getElementById("growthBrightnessHi")?.value ?? ""),
      growthBrightnessClampLo: parseFloat(document.getElementById("growthBrightnessClampLo")?.value ?? ""),
      growthBrightnessClampHi: parseFloat(document.getElementById("growthBrightnessClampHi")?.value ?? ""),
      growthMoviesChannels: checkboxGroupValues("growthMoviesChannels"),
      growthSigMetric: document.getElementById("growthSigMetric")?.value,
      growthSigAlpha: parseFloat(document.getElementById("growthSigAlpha")?.value ?? ""),
      growthSigDormant: parseFloat(document.getElementById("growthSigDormant")?.value ?? ""),
      singleCellFilamentPct: parseFloat(document.getElementById("singleCellFilamentPct")?.value ?? ""),
      singleCellLongCellUm: parseFloat(document.getElementById("singleCellLongCellUm")?.value ?? ""),
      singleCellIntensity: document.getElementById("singleCellIntensity")?.checked,
      growthDepthBinMicrons: parseFloat(document.getElementById("growthDepthBinMicrons")?.value ?? ""),
      chamberWidthMicrons: parseFloat(document.getElementById("chamberWidthMicrons")?.value ?? ""),
      chamberDepthMicrons: parseFloat(document.getElementById("chamberDepthMicrons")?.value ?? ""),
      interactionFrameStride: parseFloat(document.getElementById("interactionFrameStride")?.value ?? ""),
      interactionLambdaMin: parseFloat(document.getElementById("interactionLambdaMin")?.value ?? ""),
      interactionLambdaMax: parseFloat(document.getElementById("interactionLambdaMax")?.value ?? ""),
      dataQualityParitySampleFrames: parseFloat(document.getElementById("dataQualityParitySampleFrames")?.value ?? ""),
      dataQualityParityRelTol: parseFloat(document.getElementById("dataQualityParityRelTol")?.value ?? ""),
      dataQualityMontageNTracks: parseFloat(document.getElementById("dataQualityMontageNTracks")?.value ?? ""),
      dataQualityMinTrackFrames: parseFloat(document.getElementById("dataQualityMinTrackFrames")?.value ?? ""),
      dataQualityIdSwitchJumpFactor: parseFloat(document.getElementById("dataQualityIdSwitchJumpFactor")?.value ?? ""),
      dataQualityAreaRatioMax: parseFloat(document.getElementById("dataQualityAreaRatioMax")?.value ?? ""),
      lineageSelectionBins: parseFloat(document.getElementById("lineageSelectionBins")?.value ?? ""),
      lineageSelectionMinTracks: parseFloat(document.getElementById("lineageSelectionMinTracks")?.value ?? ""),
      lineageSelectionBoundaryMargin: parseFloat(document.getElementById("lineageSelectionBoundaryMargin")?.value ?? ""),
      lineageSelectionEndFrame: (document.getElementById("lineageSelectionEndFrame")?.value ?? ""),
      lineageSelectionIntensity: document.getElementById("lineageSelectionIntensity")?.checked,
      growthRadiusMoviesThreshold: (document.getElementById("growthRadiusMoviesThreshold")?.value ?? "").trim(),
      growthRadiusMoviesSkip: document.getElementById("growthRadiusMoviesSkip")?.checked,
      growthRadiusPrefix: document.getElementById("growthRadiusPrefix")?.value,
      growthRadiusRangeMin: parseFloat(document.getElementById("growthRadiusRangeMin")?.value ?? ""),
      growthRadiusRangeMax: parseFloat(document.getElementById("growthRadiusRangeMax")?.value ?? ""),
      growthRadiusStep: parseFloat(document.getElementById("growthRadiusStep")?.value ?? ""),
      growthRadiusTolerance: parseFloat(document.getElementById("growthRadiusTolerance")?.value ?? ""),
      growthMinPeakCorrelation: parseFloat(document.getElementById("growthMinPeakCorrelation")?.value ?? ""),
      // Absent (no control) is omitted, and the server keeps the stored list.
      growthDistancesMicrons: document.getElementById("growthDistancesMicrons")?.value,
      ..._pixelSizeField(),
      // Three controls that exist, are populated, and were NOT in this body, so
      // the server read the key as absent and wrote its schema default over the
      // user's value on every unrelated autosave. Blank is sent as
      // blank on purpose: the server's `_pn` maps an unparseable value to the
      // default, which is the documented meaning of clearing the field.
      growthMaxStepRate: document.getElementById("growthMaxStepRate")?.value ?? "",
      dataQualityQcPositions: parseFloat(document.getElementById("dataQualityQcPositions")?.value ?? ""),
      dataQualityQcPositionSeed: parseFloat(document.getElementById("dataQualityQcPositionSeed")?.value ?? ""),
      growthTimeMinFrames: parseFloat(document.getElementById("growthTimeMinFrames")?.value ?? ""),
      growthTimeSelectedSplits: document.getElementById("growthTimeSelectedSplits")?.value ?? "",
      growthCalculateGrowth: document.getElementById("growthCalculateGrowth")?.checked,
      // Absent is omitted: the server reads its own default (false), which a `?? true`
      // here contradicted.
      growthTruncateAtJump: document.getElementById("growthTruncateAtJump")?.checked,
      growthMinImageNumber: parseFloat(document.getElementById("growthMinImageNumber")?.value ?? ""),
      growthMinCellsPerFrame: parseFloat(document.getElementById("growthMinCellsPerFrame")?.value ?? ""),
      // Absent (no control) leaves the stored list alone; blank text clears it.
      growthExcludedPositions: document.getElementById("growthExcludedPositions")?.value,
      // acquisition.reporter_excluded_positions: the same contract.
      reporterExcludedPositions: document.getElementById("reporterExcludedPositions")?.value,
      // Same contract: absent leaves the stored list alone, blank clears it.
      growthSelectedSplits: document.getElementById("growthSelectedSplits")?.value,
      growthRadiusSelectedSplits: document.getElementById("growthRadiusSelectedSplits")?.value,
      growthTimeBetweenImages: parseFloat(document.getElementById("growthTimeBetweenImages")?.value ?? ""),
      growthRsquaredThreshold: parseFloat(document.getElementById("growthRsquaredThreshold")?.value ?? ""),
      computeBackend: document.getElementById("computeBackend")?.value,
      computeMaxGpuJobs: parseFloat(document.getElementById("computeMaxGpuJobs")?.value ?? ""),
      computeGpuMemPerJobMb: parseFloat(document.getElementById("computeGpuMemPerJobMb")?.value ?? ""),
      computeGpuMemHeadroom: parseFloat(document.getElementById("computeGpuMemHeadroom")?.value ?? ""),
      computeRamHeadroomFrac: parseFloat(document.getElementById("computeRamHeadroomFrac")?.value ?? ""),
      computeRamReserveGb: parseFloat(document.getElementById("computeRamReserveGb")?.value ?? ""),
      computeMaxRetries: parseFloat(document.getElementById("computeMaxRetries")?.value ?? ""),
      computeRetryBackoffS: parseFloat(document.getElementById("computeRetryBackoffS")?.value ?? ""),
      computeBio2tiffMaxPositions: parseFloat(document.getElementById("computeBio2tiffMaxPositions")?.value ?? ""),
      computeBio2tiffReadBatch: parseFloat(document.getElementById("computeBio2tiffReadBatch")?.value ?? ""),
      computeMaxCpus: parseFloat(document.getElementById("computeMaxCpus")?.value ?? ""),
      computeMaxRamGb: parseFloat(document.getElementById("computeMaxRamGb")?.value ?? ""),
      computeMaxGpus: parseFloat(document.getElementById("computeMaxGpus")?.value ?? ""),
    };
}

// Auto-save the pipeline settings, then re-run validation for live feedback.
// Silent config merge (no full re-render) so a section being edited isn't wiped.
// What a pipeline-settings save says the saved settings will do that the user
// may not expect, as one line. Empty when there is nothing to say.
export function pipelineSaveNote(data) {
  const notes = Array.isArray(data?.notes) ? data.notes : [];
  return notes.join(" ");
}
// The two declared position lists as their boxes draw them, by box id.
function _exclusionListTexts(config) {
  const lines = (list) => (Array.isArray(list) ? list : [])
    .map((e) => `${e?.position ?? ""}: ${e?.reason ?? ""}`).join("\n");
  const ga = config?.growth_analysis || {};
  const acq = config?.acquisition || {};
  return [
    ["growthExcludedPositions", lines(ga.excluded_positions)],
    ["reporterExcludedPositions", lines(acq.reporter_excluded_positions)],
  ];
}
// The numbers a pipeline-settings save clamped into their boxes' ranges, each
// with what was typed and what was stored, on the line under the
// section's heading; hidden when the save changed nothing.
function _showPipelineAdjusted(text) {
  showSaveAdjusted("pipelineSaveAdjusted", text);
  showSaveAdjusted("segWorkbenchAdjusted", text);
}
// Each note beside the boxes it is about: a stored model this machine cannot use
// under the model boxes, interface distances sharing one radius bundle under the
// distances.
function _showPipelineNotes(notes) {
  const aboutModels = note => note.includes("segmentation.omnipose.");
  for (const [id, models] of [["segModelNote", true], ["growthDistancesNote", false]]) {
    const el = document.getElementById(id);
    if (!el) continue;
    const text = pipelineSaveNote({ notes: notes.filter(n => aboutModels(n) === models) });
    el.textContent = text;
    el.style.display = text ? "" : "none";
  }
}

async function _savePipeline() {
  const body = _buildPipelineBody();
  // Set or cleared on every save: each save sends the whole section, so a note
  // left from an earlier save would outlive the edit that fixed it.
  // Kept in state too, so a later repaint shows this answer, not the one the
  // page opened with.
  const ok = await autoSave("pipeline", "/api/pipeline-settings", body,
    data => {
      state.pipelineNotes = Array.isArray(data?.notes) ? data.notes : [];
      state.pipelineNotesSource = configSourceKey(data?.config ?? state.currentConfig);
      _showPipelineNotes(state.pipelineNotes);
      _showPipelineAdjusted(saveAdjustedNote(data));
    });
  if (ok) {
    try {
      const vRes = await api("/api/validate", { method: "POST", body: {} });
      const vData = await vRes.json();
      if (vData.issues) renderSettingsValidation(vData.issues);
    } catch (_) { /* validation is advisory */ }
  }
}

async function _saveSplits() {
  let note = "";
  const ok = await autoSave("splits", "/api/splits", { splits: collectSplitRows() },
    data => { note = splitSaveNote(data); });
  // The section's own save never repaints the table, so a row the save left out
  // is still on screen: this line is what says so, until the next save.
  const status = document.getElementById("splitsStatus");
  if (status) status.textContent = ok ? note : "Save failed";
}

// Called at the end of initSettings: wire the whole Pipeline Settings section to
// auto-save on change. Splits live inside the same section but post to their own
// endpoint, so events originating in the splits table route to _saveSplits.
function wirePipelineAutosave() {
  const root = document.getElementById("section-settings");
  if (root) {
    const trigger = evt => {
      if (evt.target.closest && evt.target.closest("#splitsTableContainer")) debounce("splits", _saveSplits);
      else debounce("pipeline", _savePipeline);
    };
    root.addEventListener("input", trigger);
    root.addEventListener("change", trigger);
    // The Omnipose settings are on the Segmentation Workbench and saved with these.
    const workbench = document.getElementById("section-segmentation");
    for (const type of ["input", "change"]) workbench?.addEventListener(type, trigger);
  }
  document.getElementById("segWorkbenchLink")?.addEventListener("click", () =>
    document.querySelector('[data-section="segmentation"]')?.click());

  document.getElementById("validatePipeline").onclick = async () => {
    const res = await api("/api/validate", { method: "POST", body: {} });
    const data = await res.json();
    if (data.issues) renderSettingsValidation(data.issues);
    log(JSON.stringify(data, null, 2));
  };

  document.getElementById("splitsAddRow").onclick = () => {
    let tbody = document.querySelector("#splitsTableContainer tbody");
    if (!tbody) { renderSplitsTable([["", ""]]); tbody = document.querySelector("#splitsTableContainer tbody"); if (!tbody) return; tbody.innerHTML = ""; }
    tbody.appendChild(_splitRow("", "", null, true));
  };
  // Row add/remove fire no input event; catch the ✕ click (and the add) to save.
  document.getElementById("splitsAddRow")?.addEventListener("click", () => debounce("splits", _saveSplits, 700));
  document.getElementById("splitsTableContainer")?.addEventListener("click", evt => {
    if (evt.target.closest("button")) debounce("splits", _saveSplits, 700);
  });
}
