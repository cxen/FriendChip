/* utils.js — shared pure utilities */

import { state } from './state.js';  // safe: state.js imports nothing (no cycle)

export const token = new URLSearchParams(location.search).get("token") || "";

// A shipped default, from /api/state's `defaults` (config.store.default_config()),
// never a number restated in a page script: a copy goes stale. "" when
// absent, so an input shows blank rather than "undefined". Paths are literal
// strings at each call, held to default_config() by the maintainers' test suite
// (settings.js; optflow.js; movies.js).
export function _shipped(path) {
  let value = state.defaults;
  for (const key of path.split(".")) value = value?.[key];
  return value ?? "";
}
export function _shippedList(path) {
  const value = _shipped(path);
  return Array.isArray(value) ? value : [];
}

/** Which experiment a config is: its source directory, "" when it names none.
 *  The one spelling of the key setConfig tells an experiment switch by, and
 *  that the per-experiment notes are tagged with. */
export function configSourceKey(config) {
  return config?.paths?.source_directory || config?.experiment?.source_directory || "";
}

/** A number box's value as the save should see it: `null` when blank, a
 *  number when it reads as one (12.5 stays 12.5), else the trimmed text, so the
 *  save refuses or names what was typed. A parseInt here cut 12.5 to 12 and
 *  "12abc" to 12, and the save never saw either. */
export function asTyped(raw) {
  const text = String(raw ?? "").trim();
  if (text === "") return null;
  const n = Number(text);
  return Number.isFinite(n) ? n : text;
}

export async function api(path, options = {}) {
  const opts = Object.assign({ headers: {} }, options);
  opts.headers["Content-Type"] = "application/json";
  opts.headers["Authorization"] = `Bearer ${token}`;
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
  }
  return fetch(path, opts);
}

/* One Lucide glyph from the UI sprite (static/icons/ui-icons.svg). */
export function iconSvg(name) {
  // safe-html: `name` is a sprite id, passed as a literal at every call site.
  return `<svg class="icon" aria-hidden="true"><use href="/static/icons/ui-icons.svg#${name}"></use></svg>`;
}

/* The latest message from any action. The full text lands in #messages (the
 * log drawer under the header); the header status pill shows its first line and
 * opens the drawer on click. It used to be a <pre> pinned under every section,
 * including ones that never produce a message. */
export function log(message) {
  const el = document.getElementById("messages");
  if (el) el.textContent = message;
  const pill = document.getElementById("statusPill");
  const text = document.getElementById("statusPillText");
  if (!pill || !text) return;
  const msg = String(message ?? "");
  if (!msg.trim()) { pill.hidden = true; return; }
  text.textContent = msg.split("\n")[0];
  pill.title = msg.length > 120 ? msg.slice(0, 117) + "…" : msg;
  pill.classList.toggle("is-error", /\b(error|failed|refused|cannot|could not|invalid)\b/i.test(msg));
  pill.classList.toggle("is-ok", /\b(saved|complete|completed|done)\b/i.test(msg));
  pill.hidden = false;
}
export function logAdvanced(message) {
  const el = document.getElementById("advancedMessages");
  if (el) el.textContent = message;
}
export function parseConfig() { return JSON.parse(document.getElementById("json").value); }

export function escapeText(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** document.getElementById — one definition, imported where it is used. */
export const $ = (id) => document.getElementById(id);

/** One <option>, built as a node. Every option in this app is built here:
 * values are position / channel / file / factor names read off disk or the
 * sheet, and markup would let a quote or angle bracket in one break out
 *. Nodes cannot be parsed as markup at all. */
/* A number box keeps to its own `min` and `max` (user, 2026-12-26): what is typed past
 * the largest allowed value snaps back to it at once, and what is left below the
 * smallest when the box is left. Not below while typing: "1" is on the way to "15".
 * Listens first, so whoever saves the box reads the value that is shown. */
export function keepNumbersInRange(root = document) {
  const snap = evt => {
    const box = evt.target;
    if (!(box instanceof HTMLInputElement) || box.type !== "number" || box.value === "") return;
    const value = Number(box.value), low = Number(box.min), high = Number(box.max);
    if (box.max !== "" && value > high) box.value = box.max;
    else if (evt.type === "change" && box.min !== "" && value < low) box.value = box.min;
  };
  for (const type of ["input", "change"]) root.addEventListener(type, snap, true);
}

export function optionEl(value, label = value) {
  const opt = document.createElement("option");
  opt.value = value;
  opt.textContent = label;
  return opt;
}

/** Ask before something that cannot be taken back, in the page's own dialog. True only
 * when the button named `action` was pressed; Escape and Cancel are no. */
export function askFirst(question, action) {
  const dialog = $("askDialog");
  $("askQuestion").textContent = question;
  $("askYes").textContent = action;
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise(resolve => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
  });
}

/** Replace a select's options with one per value. */
export function fillSelect(sel, values, labelFn) {
  sel.replaceChildren(...values.map(v => optionEl(v, labelFn ? labelFn(v) : v)));
}

/** Paint a menu with the value the config holds: the one door for a <select>
 * that shows a config key. A value the menu does not offer gets an
 * option of its own, marked as stored; assigned bare, it left the menu blank, and
 * the section's next save stored the default over it. An option added for an
 * earlier value goes first, since the page is reused across experiments. A
 * spelling that differs from an option only in case is that option, as the
 * stages read an enumerated key; `exact` turns that off, for a menu of names. */
export function setMenu(sel, value, { exact = false } = {}) {
  if (!sel) return;
  const text = String(value ?? "").trim();
  for (const opt of [...sel.options]) if (opt.dataset.stored) opt.remove();
  const offered = [...sel.options].map(o => o.value);
  const same = offered.includes(text) ? text
    : exact ? undefined : offered.find(v => v.toLowerCase() === text.toLowerCase());
  if (same === undefined && text) {
    const opt = optionEl(text, `${text} (stored, not on this list)`);
    opt.dataset.stored = "1";
    sel.appendChild(opt);
  }
  sel.value = same ?? text;
}

/* Whether a stored switch is drawn on: `true`, or the string "true" in any
 * case. A switch hand-edited to the string "true" is a file the stages refuse
 * (a switch must be a JSON true or false), but what it means is evident: drawn
 * ticked, the next save writes a JSON true and repairs it. Drawn off, that save
 * wrote false, the opposite of what was typed. "false" and anything
 * else are off. The one test a page module may apply to a stored
 * switch before ticking its box. */
export function storedOn(value) {
  if (typeof value === "string") return value.trim().toLowerCase() === "true";
  return value === true;
}

export function selectedPositionNames(config) {
  const selected = config.positions?.selected || [];
  return Array.isArray(selected) ? selected : [];
}
export function selectedChannelNames(config) {
  const selected = config.channels?.selected || [];
  return Array.isArray(selected) ? selected : [];
}
export function availablePositions(config) {
  const detected = config.positions?.mark_and_find_groups_detected || {};
  const selection = config.positions?.mark_and_find_groups_selection || {};
  const indices = new Set();
  for (const [groupId, meta] of Object.entries(selection)) {
    const range = meta?.position_range;
    if (!Array.isArray(range) || range.length !== 2) continue;
    const start = parseInt(range[0]), end = parseInt(range[1]);
    const detectedGroup = detected[groupId];
    if (Array.isArray(detectedGroup)) {
      for (const pos of detectedGroup) {
        const idx = parseInt(pos);
        if (idx >= start && idx <= end) indices.add(idx);
      }
    } else {
      for (let i = start; i <= end; i++) indices.add(i);
    }
  }
  if (indices.size) return [...indices].sort((a, b) => a - b).map(i => `Pos${String(i).padStart(2, "0")}`);
  return selectedPositionNames(config);
}
/* Each image cut into chambers, with its chambers' names in order: the crop
 * entries naming it as their `source` (an image's chambers). An
 * entry with no source is a position of its own and is left out. */
export function chambersByImage(config) {
  const out = {};
  const entries = config?.crop_stabilisation?.positions || {};
  for (const [name, entry] of Object.entries(entries)) {
    const source = entry && typeof entry === "object" ? entry.source : null;
    if (typeof source === "string" && source) (out[source] ||= []).push(name);
  }
  for (const names of Object.values(out)) names.sort();
  return out;
}
/* The boxes a position group draws: `available` (the acquisition's images), then
 * each name `stored` holds that has no box among them: a chamber written by its
 * own name (PosNN-kk) or any other hand-written name. A group's save sends its
 * ticked boxes, so a stored name with no box was dropped by every save of the
 * section; now the boxes show what the save sends. A name is drawn
 * after the image whose name it extends with "-" (a chamber after its image),
 * else last. Display order only: no name is parsed here. */
export function positionOptions(available, stored) {
  const out = [...available];
  for (const raw of Array.isArray(stored) ? stored : []) {
    const name = String(raw ?? "").trim();
    if (!name || out.includes(name)) continue;
    const image = available.find(opt => name.startsWith(opt + "-"));
    if (image === undefined) { out.push(name); continue; }
    let at = out.indexOf(image) + 1;
    while (at < out.length && out[at].startsWith(image + "-") && out[at] < name) at++;
    out.splice(at, 0, name);
  }
  return out;
}
/* Draw a position group with a box for each chamber of an image cut into
 * chambers, after its image (the Movies tab's too),
 * and tie the image's box to its chambers' (`wireChamberBoxes`). `ticked` are
 * the names drawn ticked: a chamber of a ticked image is ticked with it.
 * `stored` are the names the group's list holds, each given a box. Returns the
 * images drawn with their chambers, for `chamberBoxValues`. */
export function renderPositionBoxes(containerId, config, available, ticked, stored, emptyMessage, goto) {
  const imageChambers = Object.fromEntries(
    Object.entries(chambersByImage(config)).filter(([image]) => available.includes(image)));
  const tickedChambers = Object.entries(imageChambers)
    .filter(([image]) => ticked.includes(image)).flatMap(([, names]) => names);
  renderCheckboxGroup(containerId,
    positionOptions(available, [...Object.values(imageChambers).flat(), ...stored]),
    [...ticked, ...tickedChambers], emptyMessage, goto);
  wireChamberBoxes(containerId, imageChambers);
  return imageChambers;
}

/* Tie each image's box to its chambers' boxes: ticking or unticking the image
 * ticks or unticks them all, and the image is ticked exactly when every one of
 * its chambers is. A chamber's own box picks it alone. */
export function wireChamberBoxes(containerId, imageChambers) {
  const group = document.getElementById(containerId);
  if (!group) return;
  const boxes = new Map([...group.querySelectorAll("input[type='checkbox']")].map(cb => [cb.value, cb]));
  for (const [image, names] of Object.entries(imageChambers)) {
    const imageBox = boxes.get(image);
    const own = names.map(name => boxes.get(name)).filter(Boolean);
    if (!imageBox || !own.length) continue;
    const sync = () => { imageBox.checked = own.every(cb => cb.checked); };
    imageBox.addEventListener("change", () => { for (const cb of own) cb.checked = imageBox.checked; });
    for (const cb of own) cb.addEventListener("change", sync);
    sync();
  }
}

/* The positions a group's save sends: its ticked boxes, less a chamber whose
 * image's box is ticked, since the image's name already selects its chambers
 * (`with_chambers`), a chamber added later included. */
export function chamberBoxValues(containerId, imageChambers) {
  const picked = checkboxGroupValues(containerId);
  const implied = new Set(Object.entries(imageChambers)
    .filter(([image]) => picked.includes(image)).flatMap(([, names]) => names));
  return picked.filter(name => !implied.has(name));
}
export function availableChannels(config) {
  const detected = config.bio2tiff?.detected_channels;
  if (Array.isArray(detected) && detected.length) return detected;
  return selectedChannelNames(config);
}

/* The working directory this (ORIGIN) config points at, if any. Mirrors
 * webapp/staging.py::staged_elsewhere — exactly one of the two staging keys is
 * ever set, so a working_directory on a config that is not ITSELF staged means
 * "you are looking at the wrong copy of this experiment".
 *
 * Read from the config rather than /api/staging/state so any populate* function
 * can answer it synchronously from what it was already handed. */
export function stagedElsewhere(config) {
  const paths = config?.paths || {};
  if (paths.origin_directory) return "";   // this IS the working copy
  return paths.working_directory || "";
}

/* The one sentence EVERY empty state in this app shows when the config it is
 * rendering is an origin whose work is staged elsewhere. Returns undefined
 * otherwise, so each caller keeps its own "genuinely empty" wording.
 *
 * Defaults to the live config so an event handler that was never handed one
 * (a re-render on change, a table rebuilt after a fetch) still answers — the
 * per-call-site version of this note was passed at three of eight sites and
 * missed the rest, which is the whole reason it lives here now.
 */
export function elsewhereNote(config) {
  const target = stagedElsewhere(config === undefined ? state.currentConfig : config);
  return target
    ? `Not set here — this experiment is being worked on in ${target}.`
    : undefined;
}

/* An empty state is a sentence AND a way out: `goto` names the Workflow step
 * (or "run" for the pipeline command) that produces the missing data, and the
 * button navigates there. A bare "nothing here" sentence says what is
 * missing and leaves you to guess where to go. `kind: "error"` colours it.
 * Clicks are handled once, by delegation, in app.js (data-goto). */
export function renderEmptyState(el, { text, goto, actionLabel, kind } = {}) {
  if (!el) return;
  el.innerHTML = "";
  const box = document.createElement("div");
  box.className = "empty-state" + (kind === "error" ? " is-error" : "");
  const p = document.createElement("p");
  p.textContent = text || "";
  box.appendChild(p);
  if (goto) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "link";
    btn.dataset.goto = goto;
    btn.innerHTML = `${escapeText(actionLabel || GOTO_LABELS[goto] || "Go")}${iconSvg("arrow-right")}`;
    box.appendChild(btn);
  }
  el.appendChild(box);
  return box;
}
// A colour preset's name as the page shows it — the key itself ("ProtAux") is
// internal. Same words as the preset options in index.html.
export const PRESET_LABELS = {
  default: "Roles not declared",
  ProtAux: "Prototroph-GFP + Auxotroph-mCherry",  // identity-door: preset label
  AuxProt: "Prototroph-mCherry + Auxotroph-GFP",  // identity-door: preset label
  AuxAux: "Auxotroph-mCherry + Auxotroph-GFP",  // identity-door: preset label
  AuxAuxSwapped: "Auxotroph-GFP + Auxotroph-mCherry",  // identity-door: preset label
};
export const presetLabel = (key) => PRESET_LABELS[key] || key;

/* Why a position or channel list is empty, and both ways to fill it: they are never
 * read from a Tiff/ tree placed by hand, which says nothing of the size or interval.
 * On an experiment worked on in another copy, the list is empty for that reason. */
export const noneDetected = what => elsewhereNote() ||
  `No ${what} detected yet \u2014 they come from the Bio2TIFF page: scan the raw file there, or import a folder of TIFFs.`;

export const GOTO_LABELS = {
  setup: "Go to Bio2TIFF",
  crop: "Go to Crop / Stab",
  settings: "Go to Pipeline Settings",
  run: "Show the run command",
};

export function renderCheckboxGroup(containerId, options, selected, emptyMessage, goto) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.innerHTML = "";
  if (!options.length) {
    // Diagnosis breadcrumb for the recurring "Pipeline Settings is empty"
    // report (3rd on 2026-08-31, never yet reproduced): an empty render says
    // WHICH config produced it, so a screenshot of the console answers the
    // question a restart destroys. console-only — rendering is unchanged.
    const paths = state.currentConfig?.paths || {};
    console.warn(`[friendchip] empty group ${containerId}`, {
      source: paths.source_directory || "",
      origin_directory: paths.origin_directory || "",
      working_directory: paths.working_directory || "",
      options: 0,
      note: elsewhereNote() || "(genuinely empty)",
    });
    // An origin staged elsewhere is not empty — it is the wrong copy; that note
    // wins over any caller's wording, with or without a way out.
    if (elsewhereNote() || !goto) { el.textContent = elsewhereNote() || emptyMessage || "No options detected yet."; return; }
    renderEmptyState(el, { text: emptyMessage || "Nothing detected yet.", goto });
    return;
  }
  const sel = new Set(selected);
  for (const opt of options) {
    const lbl = document.createElement("label");
    lbl.className = "check-option";
    const cb = document.createElement("input");
    cb.type = "checkbox"; cb.value = opt; cb.checked = sel.has(opt);
    lbl.appendChild(cb);
    lbl.appendChild(document.createTextNode(opt));
    el.appendChild(lbl);
  }
}
export function checkboxGroupValues(containerId) {
  const el = document.getElementById(containerId);
  if (!el) return [];
  return [...el.querySelectorAll("input[type='checkbox']:checked")].map(cb => cb.value);
}

function _appendTermLine(el, raw, style) {
  const { time, msg } = _parseTermLine(raw);
  const div = document.createElement("div");
  div.className = "term-line term-" + (style || "info");
  if (time) {
    const ts = document.createElement("span");
    ts.className = "term-time";
    ts.textContent = time;
    div.appendChild(ts);
  }
  const msgSpan = document.createElement("span");
  msgSpan.className = "term-msg";
  msgSpan.textContent = msg;
  div.appendChild(msgSpan);
  el.appendChild(div);
}
export function _parseTermLine(raw) {
  const match = raw.match(/^(\d{4}-\d{2}-\d{2}T[\d:.Z]+)\s+(.*)/s);
  if (match) return { time: match[1].slice(11, 19), msg: match[2] };
  return { time: null, msg: raw };
}
export function setTerminalLines(terminalId, lines) {
  const el = document.getElementById(terminalId);
  if (!el) return;
  el.innerHTML = "";
  for (const line of lines) _appendTermLine(el, line, "info");
  el.scrollTop = el.scrollHeight;
}
export function appendTerminalLine(terminalId, line, style) {
  const el = document.getElementById(terminalId);
  if (!el) return;
  const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 20;
  _appendTermLine(el, line, style || "info");
  if (atBottom) el.scrollTop = el.scrollHeight;
}
export function updateProgress(fillId, labelId, data) {
  const fill = document.getElementById(fillId);
  const label = document.getElementById(labelId);
  if (!fill || !label) return;
  const percent = Math.max(0, Math.min(100, Number(data.percent || 0)));
  fill.style.width = percent + "%";
  fill.classList.toggle("complete", !!data.ready);
  label.textContent = percent + "%";
}

// Live per-job progress from a running stage (SSE "<stage>-progress"). Visual
// only: unlike updateProgress it must not touch the readiness flags that gate tab
// locks, because "this run has done 9 of 20 positions" is a different question
// from "has everything been exported". A null snapshot means no dispatch is
// running, so the row hides again.
export function applyJobProgress(rowId, fillId, labelId, snap) {
  const row = document.getElementById(rowId);
  const fill = document.getElementById(fillId);
  const label = document.getElementById(labelId);
  if (!row || !fill || !label) return;
  if (!snap || !snap.total) {
    row.style.display = "none";
    return;
  }
  const percent = Math.max(0, Math.min(100, Number(snap.percent || 0)));
  const finished = Number(snap.done || 0) + Number(snap.failed || 0);
  row.style.display = "grid";
  fill.style.width = percent + "%";
  fill.classList.toggle("complete", finished >= snap.total && !snap.failed);
  fill.classList.toggle("has-failures", !!snap.failed);
  label.textContent = `${percent}% · ${finished}/${snap.total}` +
    (snap.failed ? ` · ${snap.failed} failed` : "");
}

/* ── Auto-save ─────────────────────────────────────────────────────────────────
 * Sections persist themselves on change (debounced) instead of via a per-section
 * Save button, so editing one section can never lose another's unsaved input.
 * The server deep-merges each section's patch ([INV-08]), so per-section posts
 * compose safely; the client just must NOT re-render every section on the
 * response (that was the old clobber). autoSave() therefore does a *silent*
 * merge via state.mergeConfig — it refreshes the raw-JSON mirror but leaves the
 * DOM inputs the user is editing untouched. Both a per-section and a global
 * indicator reflect Saving…/Saved ✓/failed. */
const _saveTimers = new Map();
// Keys whose DOM holds an edit the server has not yet acknowledged: scheduled,
// in flight, or failed. A section repainted from the config while its key is in
// here would lose that edit, so `hasUnsavedEdits` is the gate.
const _unsaved = new Set();
const _savePending = new Map();

export function debounce(key, fn, ms = 600) {
  clearTimeout(_saveTimers.get(key));
  _unsaved.add(key);
  _savePending.set(key, fn);
  _saveTimers.set(key, setTimeout(() => {
    _saveTimers.delete(key);
    _savePending.delete(key);
    fn();
  }, ms));
}

/* Run a scheduled save NOW and wait for it. For anything that reads the config
 * straight after: a run started inside the debounce window otherwise ran on the
 * settings from before the last edit. */
export async function flushSave(key) {
  const fn = _savePending.get(key);
  if (!fn) return;
  clearTimeout(_saveTimers.get(key));
  _saveTimers.delete(key);
  _savePending.delete(key);
  await fn();
}

export function hasUnsavedEdits(...keys) {
  return keys.some(k => _unsaved.has(k));
}

/* An experiment switch repaints every section from the new config, which
 * discards the old DOM edits, so a failed save's mark would otherwise block
 * Pipeline Settings from repainting for the new experiment. A save still
 * scheduled keeps its mark. */
export function forgetUnsavedEdits() {
  for (const k of [..._unsaved]) if (!_saveTimers.has(k)) _unsaved.delete(k);
}

function _setStatusEl(el, status, detail) {
  if (!el) return;
  clearTimeout(el._clearTimer);   // a pending "Saved ✓" fade must not wipe a newer status
  el.classList.remove("saving", "saved", "error");
  if (status === "saving") { el.classList.add("saving"); el.textContent = "Saving…"; el.title = ""; }
  // "Saved ✓" clears itself, so the next save is visible as Saving… → Saved ✓ again
  // rather than a permanent tick that never changes.
  else if (status === "saved") {
    el.classList.add("saved"); el.textContent = "Saved ✓"; el.title = "";
    el._clearTimer = setTimeout(() => _setStatusEl(el, ""), 2000);
  }
  else if (status === "error") { el.classList.add("error"); el.textContent = "Save failed"; el.title = detail || ""; }
  else { el.textContent = ""; el.title = ""; }
}

export function setSaveStatus(key, status, detail) {
  _setStatusEl(document.getElementById("saveStatus-" + key), status, detail);
  _setStatusEl(document.getElementById("globalSaveStatus"), status, detail);
}

// The values a save changed, each with what was typed and what was stored: the
// `adjusted` list of a Pipeline Settings or Movies save.
// The line under the section's heading shows it in the element `id`, hidden
// when the save changed nothing.
/** The label of the box that saves a config key, as the page shows it, or "" where no
 * box does: the text before the hint in the label holding the key's "?" button. */
export function boxLabel(key) {
  const plain = key.replace(/\[\d+\]$/, "");
  const button = [...(document.querySelectorAll(".param-icon[data-config-key]") || [])]
    .find(b => b.dataset.configKey.split(/\s+/).includes(plain));
  const text = [...(button?.closest("label")?.childNodes || [])]
    .find(n => n.nodeType === 3 && n.textContent.trim());
  return text ? text.textContent.trim() : "";
}
// The server's line starts with the config key; the reader looks for the box.
function withBoxLabel(line) {
  const key = /^([a-z0-9_]+(?:\.[a-z0-9_]+)+(?:\[\d+\])?): /.exec(line)?.[1];
  const label = key ? boxLabel(key) : "";
  return label ? `${label} (${key})${line.slice(key.length)}` : line;
}
export function saveAdjustedNote(data) {
  const adjusted = (Array.isArray(data?.adjusted) ? data.adjusted : []).map(withBoxLabel);
  return adjusted.length ? "Changed on save: " + adjusted.join("; ") + "." : "";
}
export function showSaveAdjusted(id, text) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  el.style.display = text ? "" : "none";
}

export async function autoSave(key, endpoint, body, onSaved = null) {
  if (body == null) return false;  // buildBody signalled nothing valid to save
  setSaveStatus(key, "saving");
  try {
    const res = await api(endpoint, { method: "POST", body });
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (res.ok) {
      // Acknowledged — unless a newer edit was scheduled while this one flew.
      if (!_saveTimers.has(key)) _unsaved.delete(key);
      // The key tells mergeConfig WHICH section wrote, so the others can be
      // marked stale (their DOM predates this config).
      if (data.config) state.mergeConfig?.(data.config, key);
      onSaved?.(data);
      setSaveStatus(key, "saved");
      return true;
    }
    setSaveStatus(key, "error", data.message || data.error || res.statusText);
    return false;
  } catch (err) {
    setSaveStatus(key, "error", String(err));
    return false;
  }
}

// Any input/change inside `containerId` schedules a debounced save of
// buildBody() to `endpoint`. buildBody may return null to skip a save;
// `onSaved` gets each acknowledged save's answer, as autoSave's does.
export function wireAutosave(containerId, key, endpoint, buildBody, { ms = 600, onSaved = null } = {}) {
  const el = document.getElementById(containerId);
  if (!el) return;
  const trigger = () => debounce(key, () => autoSave(key, endpoint, buildBody(), onSaved), ms);
  el.addEventListener("input", trigger);
  el.addEventListener("change", trigger);
}

// Shared by settings.js (timelapse splits) and movies.js (LIF splits)
export function _splitRow(name, startFrame, endFrame, withEnd = false) {
  const tr = document.createElement("tr");
  const escapedName = String(name || "").replace(/"/g, "&quot;");
  const escapedFrame = String(startFrame !== undefined ? startFrame : "");
  // safe-html: the name has its quotes escaped just above (it sits in a quoted
  // attribute, where a quote is the only break-out) and the frames are strings
  // of digits.
  const nameCell = `<td><input type="text" value="${escapedName}" placeholder="e.g. Control" style="width:120px;"></td>`;
  // safe-html: escapedFrame is String(Number|"") — digits or empty.
  const startCell = `<td><input type="number" value="${escapedFrame}" min="1" step="1" placeholder="1" style="width:80px;"></td>`;
  // Optional end-frame cell: blank = "auto" (contiguous to the next split's start).
  // Set it to leave a gap between splits (e.g. baseline 1-26, starved 75-382).
  const endCell = withEnd
    ? `<td><input type="number" value="${String(endFrame ?? "")}" min="1" step="1" placeholder="auto" style="width:80px;"></td>`
    : "";
  tr.innerHTML = nameCell + startCell + endCell + `<td><button type="button" class="icon-btn" aria-label="Remove split" title="Remove">${iconSvg("x")}</button></td>`;
  tr.querySelector("button").onclick = () => tr.parentElement && tr.remove();
  return tr;
}
