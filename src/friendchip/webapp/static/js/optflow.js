/* optflow.js — Optical Flow + OF Growth Rates tabs */

import { setMenu, storedOn, wireAutosave, _shipped, _shippedList } from './utils.js';

// Every default below is the served one (`_shipped`, /api/state's
// default_config()); the page keeps no copy. The three keys that
// ship None (denoised_method, roi, frame_interval_seconds) paint blank.

export function populateOpticalFlow(config) {
  const of = config.optical_flow || {};
  const enabled = document.getElementById("ofEnabled");
  const maskTypes = document.getElementById("ofMaskTypes");
  const pairing = document.getElementById("ofPairingMode");
  const denoised = document.getElementById("ofDenoisedMethod");
  const saveViz = document.getElementById("ofSaveVisualizations");
  if (enabled) enabled.checked = storedOn(of.enabled ?? _shipped("optical_flow.enabled"));
  if (maskTypes) {
    const types = of.mask_types ?? _shippedList("optical_flow.mask_types");
    maskTypes.value = Array.isArray(types) ? types.join(", ") : String(types);
  }
  setMenu(pairing, of.pairing_mode || _shipped("optical_flow.pairing_mode"));
  if (denoised) denoised.value = of.denoised_method || "";
  if (saveViz) saveViz.checked = storedOn(of.save_visualizations ?? _shipped("optical_flow.save_visualizations"));
}

export function populateGrowthOf(config) {
  const gr = config.growth_of || {};
  const enabled = document.getElementById("grOfEnabled");
  const analysisType = document.getElementById("grOfAnalysisType");
  const roi = document.getElementById("grOfRoi");
  const hSlices = document.getElementById("grOfHSlices");
  const vSlices = document.getElementById("grOfVSlices");
  const margin = document.getElementById("grOfMargin");
  const fluxLine = document.getElementById("grOfFluxLine");
  const fi = document.getElementById("grOfFrameInterval");
  const kind = gr.analysis_type || _shipped("growth_of.analysis_type");
  if (enabled) enabled.checked = storedOn(gr.enabled ?? _shipped("growth_of.enabled"));
  setMenu(analysisType, kind);
  if (roi) roi.value = Array.isArray(gr.roi) ? JSON.stringify(gr.roi) : "";
  if (hSlices) hSlices.value = gr.h_slices ?? _shipped("growth_of.h_slices");
  if (vSlices) vSlices.value = gr.v_slices ?? _shipped("growth_of.v_slices");
  if (margin) margin.value = gr.margin ?? _shipped("growth_of.margin");
  if (fluxLine) fluxLine.value = gr.flux_line_depth_frac ?? _shipped("growth_of.flux_line_depth_frac");
  if (fi) fi.value = gr.frame_interval_seconds || "";
  _updateGrowthOfRoiVisibility(analysisType?.value ?? kind);
}

function _updateGrowthOfRoiVisibility(type) {
  const single = document.getElementById("grOfSingleRoiSection");
  const multi = document.getElementById("grOfMultiRoiSection");
  if (single) single.style.display = type === "single" ? "" : "none";
  if (multi) multi.style.display = type === "multi" ? "" : "none";
}

// No fallback default in either body: a missing box or select is left out
// (undefined) and a blank number is unparseable, so the settings patch saves
// its own default (config.store.default_config()), as Pipeline Settings does.
function _buildOpticalFlowBody() {
  return {
    enabled: document.getElementById("ofEnabled")?.checked,
    maskTypes: document.getElementById("ofMaskTypes")?.value?.trim(),
    pairingMode: document.getElementById("ofPairingMode")?.value,
    denoisedMethod: document.getElementById("ofDenoisedMethod")?.value?.trim() || "",
    saveVisualizations: document.getElementById("ofSaveVisualizations")?.checked,
  };
}

function _buildGrowthOfBody() {
  return {
    enabled: document.getElementById("grOfEnabled")?.checked,
    analysisType: document.getElementById("grOfAnalysisType")?.value,
    roi: document.getElementById("grOfRoi")?.value?.trim() || "",
    hSlices: parseInt(document.getElementById("grOfHSlices")?.value ?? "", 10),
    vSlices: parseInt(document.getElementById("grOfVSlices")?.value ?? "", 10),
    margin: parseInt(document.getElementById("grOfMargin")?.value ?? "", 10),
    fluxLineDepthFrac: parseFloat(document.getElementById("grOfFluxLine")?.value ?? ""),
    frameIntervalSeconds: document.getElementById("grOfFrameInterval")?.value?.trim() || "",
  };
}

export function initOptFlow() {
  document.getElementById("grOfAnalysisType")?.addEventListener("change", evt =>
    _updateGrowthOfRoiVisibility(evt.target.value));

  // One section, two blocks saving to two endpoints: each block is its own
  // container, so an edit in one never re-saves the other.
  wireAutosave("ofFlowSettings", "opticalflow", "/api/optical-flow/settings", _buildOpticalFlowBody);
  wireAutosave("ofGrowthSettings", "growthof", "/api/growth-of/settings", _buildGrowthOfBody);
}
