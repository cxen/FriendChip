/* app.js — FriendChip webapp entry point */

import { api, token, log, appendTerminalLine, applyJobProgress, renderEmptyState, forgetUnsavedEdits, configSourceKey, keepNumbersInRange } from './js/utils.js';
import { state } from './js/state.js';
import {
  initSetup,
  setBio2TiffSelectionFromConfig, populateExperimentInfo, populateAcquisition,
  refreshBio2TiffRunStatus, refreshBio2TiffFiles,
  setInitialBrowserPath, updateBio2TiffRunControls, syncChannelChecks,
  refreshCropProgress, forgetBio2TiffSelections,
} from './js/setup.js';
import { initTiffImport, forgetTiffImport } from './js/tiff-import.js';
import { refreshCropPositions, initCrop, forgetCropState } from './js/crop.js';
import { populatePipelineSettings, initSettings, markPipelineSettingsStale, refreshStalePipelineSettings } from './js/settings.js';
import { forgetSegPreview } from './js/segmentation-preview.js';
import { populateMoviesTab, updateMoviesRunControls, refreshMoviesRunStatus, initMovies, markMoviesStale, refreshStaleMovies, refreshMoviesOnShow } from './js/movies.js';
import { populateOpticalFlow, populateGrowthOf, initOptFlow } from './js/optflow.js';
import { populateNotifications, initSimpleTabs, forgetHpcFields } from './js/simple-tabs.js';
import { initTrackingViewer } from './js/tracking-viewer.js';
import { initCladogram } from './js/cladogram.js';
import { initStaging, refreshStagingStatus } from './js/staging.js';
import { configHealthText, configHealthShown, configHealthAwaitsASave } from './js/config-health.js';

/* ── Theme ──────────────────────────────────────────────────────────────────── */
/* Every background/border transition in the app fires at once on a theme flip,
 * and the switch smears. So: no transitions for one frame — inject a kill rule,
 * force a reflow so the new theme paints without them, drop the rule next frame. */
function applyTheme(theme) {
  const resolved = theme === "light" ? "light" : "dark";
  const kill = document.createElement("style");
  kill.textContent = "*, *::before, *::after { transition: none !important; }";
  document.head.appendChild(kill);
  document.documentElement.dataset.theme = resolved;
  document.getElementById("themeToggle").checked = resolved === "light";
  localStorage.setItem("friendchip-theme", resolved);
  void document.documentElement.offsetHeight;   // reflow: commit the flip transition-free
  requestAnimationFrame(() => requestAnimationFrame(() => kill.remove()));
}
applyTheme(localStorage.getItem("friendchip-theme") || "dark");
document.getElementById("themeToggle").onchange = evt => applyTheme(evt.target.checked ? "light" : "dark");

/* ── Navigation ─────────────────────────────────────────────────────────────── */
function showTab(name, force = false) {
  const item = document.querySelector(`[data-section="${name}"]`);
  if (!force && item && item.disabled) return;
  state.activeTab = name;
  document.querySelectorAll(".nav-item").forEach(btn =>
    btn.classList.toggle("active", btn.dataset.section === name));
  document.querySelectorAll(".section").forEach(sec =>
    sec.classList.toggle("active", sec.id === "section-" + name));
  // Every door into Settings (nav, stepper, Finish Crop) passes here, so a
  // config another section wrote since the last paint is shown.
  if (name === "settings") refreshStalePipelineSettings();
  if (name === "movies") refreshMoviesOnShow();   // the same, for Movies
  renderStepper();
}
document.querySelectorAll(".nav-item").forEach(item =>
  item.addEventListener("click", () => showTab(item.dataset.section)));

function updateTabLocks() {
  const cropItem = document.getElementById("nav-crop");
  const settingsItem = document.getElementById("nav-settings");
  const moviesItem = document.getElementById("nav-movies");
  // A locked button says why: the full reason in `title` (the only
  // place it shows below 1100 px, where .nav-sub is hidden), a short form in the
  // visible .nav-sub. Unlocked: empty title and the normal sub text.
  const exp = state.bio2tiffProgress || {};
  const crp = state.cropProgress || {};
  const exportSub = exp.expected
    ? `Locked: ${exp.completed || 0} of ${exp.expected} TIFFs`
    : "Locked: TIFFs not ready";
  const lockExport = "Locked until every expected TIFF is present"
    + (exp.message ? " \u2014 " + exp.message : ".");
  const lockCrop = "Locked until every position has both rectangles"
    + (crp.message ? " \u2014 " + crp.message : ".");
  const apply = (item, subId, locked, subText, title, normalSub) => {
    if (!item) return;
    item.disabled = locked;
    item.title = locked ? title : "";
    const sub = document.getElementById(subId);
    if (sub) sub.textContent = locked ? subText : normalSub;
  };
  const cropSub = state.cropReady ? "Complete" : (crp.percent ? crp.percent + "%" : "");
  apply(cropItem, "nav-sub-crop", !state.bio2tiffReady, exportSub, lockExport, cropSub);
  apply(settingsItem, "nav-sub-settings", !state.cropReady, "Locked: rectangles missing", lockCrop, "");
  apply(moviesItem, "nav-sub-movies", !state.bio2tiffReady, exportSub, lockExport, "");
  renderStepper();
}

/* ── Workflow stepper ────────────────────────────────────────────────────────
 * The nav's own gating, drawn. There is deliberately no second source of truth:
 * a step is "done" by the SAME flag that unlocks the next nav item
 * (state.bio2tiffReady, state.cropReady), and the Settings step by the same
 * readiness issues the Validate button shows. The Run node hands over the
 * run_pipeline.sh command, because that is where the pipeline actually runs. */
const STEP_ORDER = ["setup", "crop", "settings", "movies"];
function stepDone(name) {
  if (name === "setup") return state.bio2tiffReady;
  if (name === "crop") return state.cropReady;
  if (name === "settings") return state.cropReady && state.settingsReady;
  return false;                              // Preview is optional; never "done"
}
function renderStepper() {
  const stepper = document.getElementById("stepper");
  if (!stepper) return;
  const active = state.activeTab;
  stepper.classList.toggle("visible", STEP_ORDER.includes(active));
  const activeIdx = STEP_ORDER.indexOf(active);
  stepper.querySelectorAll(".step").forEach(btn => {
    const name = btn.dataset.step;
    const navItem = document.querySelector(`[data-section="${name}"]`);
    const locked = !!(navItem && navItem.disabled);
    const done = stepDone(name);
    btn.classList.toggle("done", done && name !== active);
    btn.classList.toggle("current", name === active);
    btn.disabled = locked;
    btn.title = locked ? "Complete the previous step first" : "";
    const num = btn.querySelector(".step-num");
    if (num) {
      const idx = STEP_ORDER.indexOf(name) + 1;
      num.innerHTML = locked ? _icon("lock") : (done && name !== active ? _icon("check") : String(idx));
    }
  });
  const run = document.getElementById("stepRun");
  if (run) {
    const ready = stepDone("setup") && stepDone("crop") && stepDone("settings");
    run.classList.toggle("ready", ready);
    run.title = ready
      ? "Run the pipeline from a terminal — every stage runs in its own environment"
      : "Finish Export, Crop / Stab and Settings first";
  }
  void activeIdx;
}
function _icon(name) {
  // safe-html: `name` is a sprite id, a literal at every call site.
  return `<svg class="icon" aria-hidden="true"><use href="/static/icons/ui-icons.svg#${name}"></use></svg>`;
}
document.querySelectorAll("#stepper .step").forEach(btn =>
  btn.addEventListener("click", () => showTab(btn.dataset.step)));

/* Empty-state buttons (data-goto) land on the step that produces the missing
 * data; "run" opens Settings and flashes the Run node so the command is seen. */
document.addEventListener("click", evt => {
  const btn = evt.target.closest("[data-goto]");
  if (!btn) return;
  const target = btn.dataset.goto;
  if (target === "run") {
    showTab(state.cropReady ? "settings" : (state.bio2tiffReady ? "crop" : "setup"), true);
    const run = document.getElementById("stepRun");
    if (run) {
      run.classList.remove("flash");
      void run.offsetWidth;
      run.classList.add("flash");
      run.scrollIntoView({ block: "nearest" });
    }
    return;
  }
  showTab(target, true);
});

/* Copy-to-clipboard for the path chip and the run command. */
async function _copyText(btn, text) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
  } catch (_) {
    // Clipboard API needs a secure context; over plain http on a lab box, fall
    // back to a selection the user can copy with the keyboard.
    const range = document.createRange();
    range.selectNodeContents(btn.previousElementSibling || btn.parentElement);
    const sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(range);
    return;
  }
  const prior = btn.innerHTML;
  btn.classList.add("copied");
  btn.innerHTML = _icon("check");
  setTimeout(() => { btn.classList.remove("copied"); btn.innerHTML = prior; }, 1400);
}
document.getElementById("copyPath")?.addEventListener("click", evt =>
  _copyText(evt.currentTarget, document.getElementById("path")?.textContent || ""));
document.getElementById("copyRunCmd")?.addEventListener("click", evt =>
  _copyText(evt.currentTarget, document.getElementById("runCmd")?.textContent || ""));

/* Header status pill ↔ log drawer. */
const _drawer = document.getElementById("logDrawer");
document.getElementById("statusPill")?.addEventListener("click", evt => {
  if (!_drawer) return;
  _drawer.hidden = !_drawer.hidden;
  evt.currentTarget.setAttribute("aria-expanded", String(!_drawer.hidden));
});
document.addEventListener("click", evt => {
  if (!_drawer || _drawer.hidden) return;
  if (evt.target.closest("#logDrawer, #statusPill")) return;
  _drawer.hidden = true;
  document.getElementById("statusPill")?.setAttribute("aria-expanded", "false");
});

/* ── Sidebar stage status ───────────────────────────────────────────────────── */
function _relativeTime(iso) {
  if (!iso) return "";
  const diff = Date.now() - new Date(iso).getTime();
  if (isNaN(diff)) return "";
  const s = Math.floor(diff / 1000);
  if (s < 60) return s + "s ago";
  const m = Math.floor(s / 60);
  if (m < 60) return m + "m ago";
  const h = Math.floor(m / 60);
  if (h < 24) return h + "h ago";
  return Math.floor(h / 24) + "d ago";
}

/* A validation issue that means "not configured / nothing upstream yet" is not
 * a problem — every stage carries one on a fresh experiment. Anything else the
 * validator says (a source directory that does not exist, …) is. */
const _NOT_YET_ISSUE = /^(Required upstream output is missing|Missing required setting)/;

/* Fold one stage's signals into { tone, word, detail } — tone is the dot
 * colour AND the class on the word, so colour is never the only carrier.
 *   bad     — rc != 0, a run that never finished, or a real config error
 *   warn    — partial (rc=0 with verification gaps) or running
 *   ok      — ran and verified
 *   ready   — configured, not run (hollow green ring, no word)
 *   none    — not configured yet (neutral, no word) */
function _stageState(status, stageIssues, report) {
  const st = report?.status;
  const short = m => (m ? ` — ${m.length > 64 ? m.slice(0, 61) + "…" : m}` : "");
  if (st === "failed") return { tone: "bad", word: "failed", detail: short(report.message) };
  if (st === "never finished") return { tone: "bad", word: "never finished", detail: short(report.message) || " — killed or interrupted; see friendchip status" };
  if (st === "partial") return { tone: "warn", word: "partial", detail: short(report.message) };
  if (st === "running") return { tone: "running", word: "running", detail: "" };
  if (st === "unknown") return { tone: "warn", word: "unknown", detail: " — started elsewhere; not finished as far as this box can tell" };
  const problems = (stageIssues || []).filter(m => !_NOT_YET_ISSUE.test(m));
  if (problems.length) return { tone: "bad", word: "config error", detail: short(problems[0]) };
  if (st === "ok") return { tone: "ok", word: "done", detail: report.updated_at ? ` · ${_relativeTime(report.updated_at)}` : "" };
  if (status?.complete) return { tone: "ready", word: "", detail: "" };
  return { tone: "none", word: "", detail: "" };
}

// [INV-26] data_quality's montage look: `montageReview` is the
// same review_state `friendchip status` prints; null until data_quality succeeded.
const _MONTAGE_HINT =
  "The experiment is not done until someone has looked at data_quality's montage strips. "
  + "Record the look: friendchip montage-review --config <experiment>/friendchip_config.json "
  + "--sheet, one verdict per strip, then --record.";

function _montageState(review) {
  if (!review) return null;
  const when = review.reviewed_at ? ` · ${_relativeTime(review.reviewed_at)}` : "";
  switch (review.state) {
    case "not_reviewed": {
      const n = review.n_strips;
      return { tone: "warn", owed: true, title: _MONTAGE_HINT,
               word: `not reviewed — ${n} ${n === 1 ? "strip" : "strips"} to look at` };
    }
    case "stale":
      return { tone: "warn", owed: true, title: _MONTAGE_HINT,
               word: `review covers another draw — data_quality re-ran${when}` };
    case "reviewed":
      return { tone: "ok", owed: false, title: "",
               word: `reviewed${review.reviewer ? " by " + review.reviewer : ""}${when}` };
    case "checked":
      return { tone: "ok", owed: false, title: "",
               word: "checked (drawn before the review record)" };
    default:
      return null;
  }
}

// A sub-row under data_quality, built as nodes like the stage rows (its text is
// derived from a record on disk: data, never markup).
function _montageRow(montage) {
  const row = document.createElement("div");
  row.className = "stage stage-sub";
  if (montage.title) row.title = montage.title;
  const dot = document.createElement("span");
  dot.className = `stage-row-dot ${montage.tone}`;
  const nameEl = document.createElement("strong");
  nameEl.textContent = "montage review";
  const wordEl = document.createElement("span");
  wordEl.className = `stage-word ${montage.tone}`;
  wordEl.textContent = montage.word;
  row.append(dot, nameEl, wordEl);
  return row;
}

function renderStages(statuses, issues, checkpoints, reportRows, montageReview) {
  const montage = _montageState(montageReview);
  const reports = {};
  for (const row of reportRows || []) if (row && row.stage) reports[row.stage] = row;
  const stageBox = document.getElementById("stages");
  const dotsBox = document.getElementById("stageDots");
  const overall = document.getElementById("stageOverall");
  if (!stageBox) return;
  stageBox.innerHTML = "";
  if (dotsBox) dotsBox.innerHTML = "";
  const targets = {
    bio2tiff: "setup",
    crop_stabilisation: "crop",
    crop_stabilization: "crop",
    segmentation: "settings",
    tracking: "settings",
    growth_analysis: "settings",
    movies: "movies",
    optical_flow: "optical-flow",
    growth_of: "optical-flow",
  };
  // The two webapp-side stages first, then pipeline order (the report rows
  // come back in it), then anything else the registry knows.
  const pre = ["bio2tiff", "denoising"].filter(n => n in (statuses || {}));
  const names = [...pre, ...Object.keys(reports).filter(n => !pre.includes(n))];
  for (const n of Object.keys(statuses || {})) if (!names.includes(n)) names.push(n);
  const counts = { bad: 0, warn: 0, running: 0, ok: 0, ready: 0, none: 0 };
  const firstProblem = [];
  for (const name of names) {
    const status = (statuses || {})[name] || {};
    const { tone, word, detail } = _stageState(status, (issues || {})[name], reports[name]);
    counts[tone] += 1;
    const title = status.title || reports[name]?.stage || name;
    const label = title.replace(/_/g, " ");
    if (tone === "bad" && firstProblem.length < 1) firstProblem.push(`${label}: ${word}`);
    if (dotsBox) {
      const d = document.createElement("span");
      d.className = `stage-dot ${tone}`;
      d.title = `${label}${word ? " — " + word : (tone === "ready" ? " — configured" : "")}`;
      dotsBox.appendChild(d);
      if (name === "data_quality" && montage) {
        const m = document.createElement("span");
        m.className = `stage-dot ${montage.tone}`;
        m.title = `montage review — ${montage.word}`;
        dotsBox.appendChild(m);
      }
    }
    const row = document.createElement("div");
    row.className = "stage";
    const cls = tone === "running" ? "warn" : tone;
    // Built as NODES, not as an innerHTML string. `label` and `detail` both originate
    // in a stage report read off the experiment directory — the stage name is the
    // report payload's own `stage` field and the detail is its `message` — so they are
    // DATA that happens to arrive after authentication, never markup. Interpolated, a
    // message containing angle brackets was at best corrupted and at worst parsed as
    // DOM in the authenticated origin. textContent also spares the `title`
    // attribute its quoting problem, which a template string cannot express safely at
    // all.
    const dot = document.createElement("span");
    dot.className = `stage-row-dot ${tone}`;
    // Not `name`: a const of that name in this body shadows the loop variable
    // for the WHOLE body, so every `[name]` read above it threw (TDZ).
    const nameEl = document.createElement("strong");
    nameEl.title = label;
    nameEl.textContent = label;
    const wordEl = document.createElement("span");
    wordEl.className = `stage-word ${cls}`;
    wordEl.textContent = `${word}${detail}`;
    row.append(dot, nameEl, wordEl);
    if (!word) row.title = tone === "ready" ? "Configured, not run yet" : "Not configured yet";
    if (targets[name]) {
      row.dataset.target = targets[name];
      row.onclick = () => showTab(targets[name]);
    }
    stageBox.appendChild(row);
    if (name === "data_quality" && montage) stageBox.appendChild(_montageRow(montage));
  }
  if (overall) {
    const ran = counts.ok + counts.warn + counts.bad + counts.running;
    let text, cls = "";
    if (counts.bad) { text = `${counts.bad} ${counts.bad === 1 ? "problem" : "problems"} — ${firstProblem[0] || ""}`; cls = "bad"; }
    else if (counts.running) { text = "Running"; cls = "warn"; }
    else if (counts.warn) { text = `${counts.warn} partial`; cls = "warn"; }
    else if (ran && montage?.owed) { text = "Montage not reviewed"; cls = "warn"; }
    else if (ran) { text = counts.ok === names.length ? "All stages done" : `${counts.ok} of ${names.length} done`; cls = "ok"; }
    else if (counts.ready) { text = counts.ready === names.length ? "Configured, not run" : `${counts.ready} of ${names.length} configured`; }
    else { text = "Not run"; }
    overall.textContent = text;
    overall.className = `stage-overall ${cls}`.trim();
    // Echo on the stepper's Run node — a run's state, read where the run is launched.
    const word = document.getElementById("stepRunWord");
    if (word) {
      word.textContent = text === "Not run" ? "" : `· ${text}`;
      word.className = `step-run-word ${cls}`.trim();
      word.title = word.textContent ? text : "";  // a narrow window cuts it short
    }
  }
  // The Settings step is "done" when no core stage has a real config problem —
  // the same test the Validate button's readiness grid shows.
  const core = ["bio2tiff", "crop", "denoising", "segmentation", "tracking"];
  state.settingsReady = core.every(n => ((issues || {})[n] || []).every(m => _NOT_YET_ISSUE.test(m)));
  renderStepper();
}

/* ── setConfig ──────────────────────────────────────────────────────────────── */
let _lastSourceKey = null;

function setConfig(config) {
  // An experiment SWITCH, not a refresh of the same one. Several modules cache
  // per-experiment state keyed by something two experiments share — crop state by
  // position NAME, the Movies frame inputs by DOM id, the HPC fields by nothing at all
  // — and none of them was ever told the subject had changed. So B could display A's
  // crop image and rectangles and then POST them against B's config,
  // inherit A's movie frame range, or generate SLURM scripts carrying A's
  // cluster path.
  const sourceKey = configSourceKey(config);
  if (_lastSourceKey !== null && _lastSourceKey !== sourceKey) {
    forgetCropState();
    forgetBio2TiffSelections();
    forgetTiffImport();
    forgetUnsavedEdits();
    forgetHpcFields();
    forgetSegPreview();
  }
  _lastSourceKey = sourceKey;
  state.currentConfig = config;
  document.getElementById("json").value = JSON.stringify(config, null, 2);
  const sourcePath = config.paths?.source_directory || config.experiment?.source_directory || "";
  document.getElementById("path").textContent = sourcePath;
  const title = document.getElementById("experimentTitle");
  if (title) {
    const stem = sourcePath.replace(/[\/\\]+$/, "").split(/[\/\\]/).pop() || "";
    title.textContent = (config.experiment?.name || "").trim() || stem;
    title.title = title.textContent;
  }
  document.getElementById("sourcePath").value = sourcePath;
  document.getElementById("sourceStatus").textContent = sourcePath
    ? `Config: ${sourcePath}/friendchip_config.json`
    : "No experiment source selected";
  populateExperimentInfo(config);
  populateAcquisition(config);
  setBio2TiffSelectionFromConfig(config);
  populatePipelineSettings(config);
  populateMoviesTab(config);
  populateOpticalFlow(config);
  populateGrowthOf(config);
  populateNotifications(config);
  // One line per full repopulate + a snapshot at window.__friendchip_last_populate:
  // the "Pipeline Settings is empty" report (3× by 2026-08-31) has never survived
  // long enough to diagnose, because restarting the webapp repaints it. If it
  // happens again: open the console, copy the [friendchip] lines and the snapshot.
  const snap = {
    at: new Date().toISOString(),
    source: config.paths?.source_directory || "",
    origin_directory: config.paths?.origin_directory || "",
    working_directory: config.paths?.working_directory || "",
    positions: (config.positions?.selected || []).length,
    channels: (config.channels?.selected || []).length,
    splits: (config.splits?.split_ranges || []).length,
    groups_detected: Object.keys(config.positions?.mark_and_find_groups_detected || {}).length,
  };
  window.__friendchip_last_populate = snap;
  console.info("[friendchip] populated all sections", snap);
}

/* ── mergeConfig ────────────────────────────────────────────────────────────────
 * Silent config update after an auto-save: refresh the in-memory config and the
 * raw-JSON mirror, but do NOT re-run the populate* functions. Re-populating would
 * overwrite whatever section the user is currently editing (the old per-section
 * Save clobber). The server already deep-merged the section's patch, so the DOM
 * is authoritative for the edited section and the config for everything else.
 * "Everything else" still has to be repainted at some point, or it keeps showing
 * the config from before the save. Pipeline Settings and Movies are marked stale
 * here and repaint on their next showing, but only if they hold no unacknowledged
 * edit (`refreshStalePipelineSettings`, `refreshStaleMovies`). */
function mergeConfig(config, key) {
  state.currentConfig = config;
  const jsonEl = document.getElementById("json");
  if (jsonEl) jsonEl.value = JSON.stringify(config, null, 2);
  // Silent for the section that saved. Another section's view of this config is
  // now stale, and it repaints when it is next shown.
  markPipelineSettingsStale(key);
  markMoviesStale(key);
  if (key !== "channels") syncChannelChecks(config);
  if (state.activeTab === "settings") refreshStalePipelineSettings();
  if (state.activeTab === "movies") refreshStaleMovies();
  // A save may have written a quoted switch as a real bool: the banner's line
  // naming it goes without a reload.
  if (configHealthAwaitsASave(_shownHealth)) refreshConfigHealth();
}

/* ── refresh ────────────────────────────────────────────────────────────────── */
async function refresh() {
  const res = await api("/api/state");
  let data = {};
  try { data = await res.json(); } catch (_) {}
  // A refused or failed read must SAY so, not fall through into the success
  // path. `setConfig(undefined)` throws on its first `config.paths`, and the
  // stack trace it leaves in the message strip replaces the server's actual
  // reason — which for a 403 is "forbidden" (an expired or missing token) and
  // for a 400 is the validation message the user needs. Adding `?.` here would
  // be worse than the throw: the panels would then populate from nothing and
  // show values that were never loaded.
  if (!res.ok || !data.config) {
    const why = data.error || data.message || res.statusText || "unknown error";
    log(`Could not load the experiment state: ${why}`);
    if (res.status === 403) {
      log("The session token is missing or expired — reopen the URL the CLI printed.");
    }
    return;
  }
  // Before setConfig: the section populators read state.detected while they
  // render, so it has to be in place first.
  state.detected = data.detected || {};
  state.defaults = data.defaults || {};
  state.denoisingParamDefaults = data.denoisingParamDefaults || {};
  state.denoisingMethodAliases = data.denoisingMethodAliases || {};
  state.pipelineNotes = data.pipelineNotes || [];
  state.pipelineNotesSource = configSourceKey(data.config);
  setConfig(data.config);
  const runCmd = document.getElementById("runCmd");
  if (runCmd) runCmd.textContent = data.pipelineScript ? `bash ${data.pipelineScript}` : "";
  renderStages(data.statuses, data.issues, data.checkpoints || {}, data.reports || [], data.montageReview || null);
  setInitialBrowserPath(data.sourceDirectory || "");
  await Promise.all([
    refreshBio2TiffFiles(),
    // This function owns the crop refresh; the status call must not repeat it.
    refreshBio2TiffRunStatus(true, { refreshCrop: false }),
    refreshCropPositions(),
    refreshCropProgress(),
    refreshConfigHealth(),
  ]);
}

/* ── Config staleness ────────────────────────────────────────────────────────
   config_health/migrate_config were CLI-only, so a webapp-only user never
   learned their config predated the installed FriendChip and silently got
   runner-inline defaults for every key added since. Advisory + dismissible:
   missing keys are defaults, not breakage, so this must never block the UI. */
// The last answer drawn, so a save asks again only while the banner names a
// quoted switch that save may have repaired.
let _shownHealth = null;
async function refreshConfigHealth() {
  const banner = document.getElementById("configHealthBanner");
  if (!banner) return;
  let health;
  try {
    health = await (await api("/api/config/health")).json();
  } catch (_) { return; }          // advisory — a failed check shows nothing
  if (!configHealthShown(health)) {
    _shownHealth = null;
    banner.classList.add("hidden");
    return;
  }
  _shownHealth = health;
  document.getElementById("configHealthText").textContent = configHealthText(health);
  // Update config keeps a quoted value as it is: offered only for what it fixes.
  const migrate = document.getElementById("configMigrateBtn");
  if (migrate) migrate.style.display = health.stale ? "" : "none";
  banner.classList.remove("hidden");
}

document.getElementById("configHealthDismiss")?.addEventListener("click", () => {
  _shownHealth = null;             // dismissed stays dismissed until a reload
  document.getElementById("configHealthBanner")?.classList.add("hidden");
});

document.getElementById("configMigrateBtn")?.addEventListener("click", async () => {
  const btn = document.getElementById("configMigrateBtn");
  // Confirm before writing: migrate rewrites the config file that holds
  // hand-picked crop/stab ROIs. (Defaults merge underneath, so no value is
  // lost, and a .json.old copy is kept — but the user should still say yes.)
  if (!window.confirm(
    "Add missing keys to this experiment's config and refresh run_pipeline.sh?\n\n" +
    "Your existing values all win over the defaults, and the previous config " +
    "is kept as friendchip_config.json.old."
  )) return;
  btn.disabled = true;
  try {
    const res = await api("/api/config/migrate", { method: "POST" });
    const data = await res.json();
    if (data.error) { log(data.error); return; }
    log(`Config migrated: ${data.added?.length || 0} key(s) added.`);
    await refresh();                // re-populate every section from the new config
  } catch (err) {
    log(String(err));
  } finally {
    btn.disabled = false;
  }
});

/* ── SSE: live log streaming ─────────────────────────────────────────────────── */
function initSSE() {
  const evtSource = new EventSource(`/api/events?token=${encodeURIComponent(token)}`);

  evtSource.addEventListener("bio2tiff-log", (evt) => {
    try {
      const data = JSON.parse(evt.data);
      appendTerminalLine("bio2tiffTerminal", data.line, data.style);
    } catch (_) {}
  });

  evtSource.addEventListener("bio2tiff-state", (evt) => {
    try {
      const data = JSON.parse(evt.data);
      state.bio2tiffRunState = data.state || "idle";
      updateBio2TiffRunControls();
      if (data.state === "succeeded" || data.state === "failed") {
        refreshBio2TiffRunStatus(true).catch(() => {});
      }
    } catch (_) {}
  });

  // Live per-job progress from the running stage (positions done, plus the
  // running position's own frame counter) — replaces the old manual
  // "Refresh TIFF Progress" button, which was the only way to move the bar.
  evtSource.addEventListener("bio2tiff-progress", (evt) => {
    try {
      applyJobProgress(
        "bio2tiffJobProgressRow", "bio2tiffJobProgressFill",
        "bio2tiffJobProgressLabel", JSON.parse(evt.data),
      );
    } catch (_) {}
  });

  evtSource.addEventListener("movies-progress", (evt) => {
    try {
      applyJobProgress(
        "moviesJobProgressRow", "moviesJobProgressFill",
        "moviesJobProgressLabel", JSON.parse(evt.data),
      );
    } catch (_) {}
  });

  evtSource.addEventListener("movies-log", (evt) => {
    try {
      const data = JSON.parse(evt.data);
      appendTerminalLine("moviesTerminal", data.line, data.style);
      const terminal = document.getElementById("moviesTerminal");
      if (terminal) terminal.style.display = "block";
    } catch (_) {}
  });

  evtSource.addEventListener("movies-state", (evt) => {
    try {
      const data = JSON.parse(evt.data);
      state.moviesRunState = data.state || "idle";
      updateMoviesRunControls();
      // A terminal state stops the polling fallback, so read the final message
      // now; a run faster than the poll otherwise left "Running movies".
      if (data.state === "succeeded" || data.state === "failed") {
        refreshMoviesRunStatus().catch(() => {});
      }
    } catch (_) {}
  });

  evtSource.onerror = () => {};
}

/* ── Populate state callbacks ───────────────────────────────────────────────── */
state.setConfig = setConfig;
state.mergeConfig = mergeConfig;
state.refresh = refresh;
state.showTab = showTab;
state.updateTabLocks = updateTabLocks;
state.refreshCropPositions = refreshCropPositions;

/* ── Polling fallback ───────────────────────────────────────────────────────── */
setInterval(() => {
  if (state.moviesRunState === "running") refreshMoviesRunStatus().catch(() => {});
}, 5000);

/* ── Init all modules ───────────────────────────────────────────────────────── */
const _strip = document.getElementById("stageStrip");
if (_strip) {
  try { _strip.open = localStorage.getItem("friendchip-stage-strip") === "open"; } catch (_) {}
  _strip.addEventListener("toggle", () => {
    try { localStorage.setItem("friendchip-stage-strip", _strip.open ? "open" : "closed"); } catch (_) {}
  });
}
keepNumbersInRange();
initSetup();
// The scan this page cached is preferred over the config on the next save, so an
// import drops it before the page is drawn from the config it wrote.
initTiffImport(() => { forgetBio2TiffSelections(); return refresh(); });
initStaging();
refreshStagingStatus();
initCrop();
initSettings();
initMovies();
initOptFlow();
initSimpleTabs();
initTrackingViewer();
initCladogram();
initSSE();

refresh().catch(err => log(String(err)));
