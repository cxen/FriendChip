/* state.js — shared mutable application state
 *
 * All modules import this single object.  Primitive flags are mutated in-place
 * so changes are visible across modules without re-importing.
 *
 * Callback slots (setConfig, refresh, showTab, updateTabLocks,
 * refreshCropPositions) are populated by app.js immediately after import,
 * before any user interaction can trigger a call.
 */
export const state = {
  currentConfig: {},
  // Metadata-derived DISPLAY defaults from /api/state. A sibling of the config,
  // never merged into it: writing a derived value into friendchip_config.json
  // freezes it, and a later Metadata.txt correction would then be ignored while
  // the frozen copy outranked the sheet at render time.
  detected: {},
  // Shipped defaults the page shows for a value the runners read as unset, from
  // /api/state: the server's numbers, so the page restates none of them.
  defaults: {},
  // Each denoising method's shipped parameters, from /api/state.
  denoisingParamDefaults: {},
  denoisingMethodAliases: {},
  // What the stored pipeline settings will do that the user may not expect, for
  // the line under Interface distances: from /api/state, then from each pipeline
  // save's answer, so a repaint shows the latest.
  pipelineNotes: [],
  // The experiment (`configSourceKey`) those notes were computed for. A paint of
  // any other experiment shows no note: opening one paints it before refresh()
  // brings its own notes, and a refresh that fails must not leave the previous
  // experiment's note under these distances.
  pipelineNotesSource: null,
  bio2tiffReady: false,
  bio2tiffRunState: "idle",
  cropReady: false,
  // The last progress payloads, kept so the locked nav buttons can say why.
  bio2tiffProgress: null,
  cropProgress: null,
  // Settings step of the stepper: no core stage has a real config problem
  // (derived in app.js renderStages from the same issues the Validate grid shows).
  settingsReady: false,
  moviesRunState: "idle",
  // The staging status from /api/staging/status (staging.js) — declared here so
  // a reader elsewhere finds it rather than an undeclared property.
  staging: null,
  activeTab: "setup",

  // Populated by app.js after all modules are loaded
  setConfig: /** @type {Function|null} */ (null),
  // Silent config update after an auto-save: refreshes state.currentConfig +
  // the raw-JSON mirror WITHOUT re-populating any section's inputs (so a
  // sibling section's unsaved edits survive). Takes the saving section's key so
  // the OTHER sections are marked stale. See utils.js autoSave().
  mergeConfig: /** @type {Function|null} */ (null),
  refresh: /** @type {Function|null} */ (null),
  showTab: /** @type {Function|null} */ (null),
  updateTabLocks: /** @type {Function|null} */ (null),
  refreshCropPositions: /** @type {Function|null} */ (null),
};
