/* movies.js — Movies tab */

import { setMenu, storedOn, api, log, escapeText, _shipped, availablePositions, renderPositionBoxes, chamberBoxValues, chambersByImage, availableChannels, renderEmptyState, noneDetected, elsewhereNote, setTerminalLines, _splitRow, wireAutosave, autoSave, debounce, saveAdjustedNote, showSaveAdjusted, fillSelect, optionEl, presetLabel, hasUnsavedEdits, asTyped } from './utils.js';
import { state } from './state.js';

// Auto-save the movies settings section. Used both by the debounced section
// listener and explicitly after programmatic changes (presets, grid builds, added
// rows) that don't fire input/change events.
function _saveMovies() { return autoSave("movies", "/api/movies/settings", getMoviesSettings(), _showMoviesAdjusted); }

// What a save clamped, cut or replaced, with what was typed and what was
// stored, on the line under the tab's heading. Every save sets or
// clears it, so a line never outlives the edit that fixed it.
function _showMoviesAdjusted(data) {
  showSaveAdjusted("moviesSaveAdjusted", saveAdjustedNote(data));
}

// The renderer's spellings and colours (schema v8); held to
// `_helpers/scope._get_channel_metadata` by PresetColoursHaveOneSourceTests.
const MOVIES_COLOR_PRESETS = {
  "default": { Phase: "#FFFFFF", GFP: "#00FF00", mCherry: "#FF0000" },  // identity-door: preset colour table
  "ProtAux": { Phase: "#FFFFFF", GFP: "#800080", mCherry: "#B3B300" },  // identity-door: preset colour table
  "AuxProt": { Phase: "#FFFFFF", GFP: "#B3B300", mCherry: "#800080" },  // identity-door: preset colour table
  "AuxAux":  { Phase: "#FFFFFF", GFP: "#4D4DB3", mCherry: "#B3B300" },  // identity-door: preset colour table
  "AuxAuxSwapped": { Phase: "#FFFFFF", GFP: "#B3B300", mCherry: "#4D4DB3" },  // identity-door: preset colour table
};

// The tab's pre-v8 words, for a config `migrate` has not rewritten yet — the
// lower-case keys of `config/store.py`'s LEGACY_SCALAR_VALUES row (held to it by
// ColourPresetVocabularyTests).
const _PRESET_ALIASES = { "p+a": "ProtAux", "a+a": "AuxAux", "custom": "default" };

function _canonicalPreset(name) {
  const raw = String(name || "default");
  const known = Object.keys(MOVIES_COLOR_PRESETS).find(k => k.toLowerCase() === raw.toLowerCase());
  return _PRESET_ALIASES[raw.toLowerCase()] || known || raw;
}

// Same colour, whatever CSS form it is written in (both through the browser's parser).
function _sameColour(a, b) {
  const x = parseCssColour(a), y = parseCssColour(b);
  return !!(x && y) && x.r === y.r && x.g === y.g && x.b === y.b && x.a === y.a;
}

// Maps stored tiff_source value → [sourceDropdown, processingDropdown]
const _TIFF_SOURCE_MAP = {
  "raw":                    ["tiff", "none"],
  "crop_stab":              ["tiff", "crop_stab"],
  "crop_stab_denoised":     ["tiff", "crop_stab_denoised"],
  "lif_no_crop_stab":       ["lif",  "none"],
  "lif":                    ["lif",  "crop_stab"],
  // Retired (schema v9): the raw file is never denoised; read as LIF + crop/stab.
  "lif_crop_stab_denoised": ["lif",  "crop_stab"],
};

// Maps [sourceDropdown, processingDropdown] → stored tiff_source value
const _TIFF_SOURCE_REVERSE = {
  "tiff:none":               "raw",
  "tiff:crop_stab":          "crop_stab",
  "tiff:crop_stab_denoised": "crop_stab_denoised",
  "lif:none":                "lif_no_crop_stab",
  "lif:crop_stab":           "lif",
};

// Denoising is a TIFF-only processing step: the LIF/ND2 source is
// the raw acquisition with crop/stab at most. Disable the option there, and move a
// stale selection to "+ Crop/Stab" so the saved value is one the renderer has.
function _updateProcessingOptions(srcType) {
  const procEl = document.getElementById("moviesProcessing");
  if (!procEl) return;
  const opt = procEl.querySelector('option[value="crop_stab_denoised"]');
  const lif = srcType === "lif";
  if (opt) opt.disabled = lif;
  if (lif && procEl.value === "crop_stab_denoised") procEl.value = "crop_stab";
}

// "phase" for a phase channel, else the channel's own name. It used to fold any
// green/YFP/CFP name onto the GFP slot and red/RFP onto mCherry, so a CFP and a
// YFP strain both took the prototroph's purple under ProtAux; the renderer
// looks a channel up by its NAME (`movies._preset_colour`), never by its colour
// family, and so does this.
function _moviesChannelKey(name) {
  const n = name.toLowerCase();
  if (n === "phase" || n === "bf" || n.includes("bright") || n.includes("trans")) return "phase";
  return name;
}

// A channel's colour in a {channel: colour} table, matched case-insensitively
// as the renderer matches it; Phase by its key.
function _colourIn(table, ch) {
  if (!table) return null;
  const want = _moviesChannelKey(ch) === "phase" ? "phase" : String(ch).toLowerCase();
  for (const [k, v] of Object.entries(table)) if (k.toLowerCase() === want && v) return v;
  return null;
}

// The colour the renderer gives a channel with no saved colour: the sheet's
// cell type when Metadata.txt declares one (any fluorophore, any Culture word,
// `detected.channel_colours`), else the effective preset's, else white.
function _defaultColour(config, ch) {
  const presetMap = MOVIES_COLOR_PRESETS[_effectiveMoviesPreset(config)] || MOVIES_COLOR_PRESETS["default"];
  return _colourIn((state.detected || {}).channel_colours, ch) || _colourIn(presetMap, ch) || "#FFFFFF";
}

// The preset the renderer would actually use: metadata-detected wins over the
// stored value, mirroring movies.py (see the populate comment).
function _effectiveMoviesPreset(config) {
  const detected = state.detected || {};
  return _canonicalPreset(detected.movies_colour_preset || config.movies?.colour_preset);
}

// The browser reads a colour into RGB for the swatch and for `_sameColour`. It
// does NOT decide whether a typed colour is accepted: it reads more than the
// renderer (`oklch()`, `color()`, `inherit`), so that is the server's answer
// (`_colourAccepted`). An invalid value leaves `style.color` empty;
// a valid one comes back from getComputedStyle as rgb()/rgba().
let _colourProbe = null;
function _probeEl() {
  if (!_colourProbe || !_colourProbe.isConnected) {
    _colourProbe = document.createElement("span");
    _colourProbe.style.display = "none";
    document.body.appendChild(_colourProbe);
  }
  return _colourProbe;
}

export function parseCssColour(value) {
  const text = String(value ?? "").trim();
  if (!text) return null;
  const el = _probeEl();
  el.style.color = "";
  el.style.color = text;
  if (!el.style.color) return null;
  const m = getComputedStyle(el).color.match(/rgba?\(([^)]+)\)/);
  if (!m) return null;
  const parts = m[1].split(/[,\s/]+/).filter(s => s.length).map(Number);
  if (parts.length < 3 || parts.slice(0, 3).some(Number.isNaN)) return null;
  const a = parts.length > 3 && !Number.isNaN(parts[3]) ? parts[3] : 1;
  return { r: parts[0], g: parts[1], b: parts[2], a };
}

// Whether the movies read a colour, as the server answered it: the renderer's
// own parser (`/api/movies/colours`), asked once per string.
const _moviesRead = new Map();

async function _askMoviesRead(colours) {
  const unknown = [...new Set(colours.map(c => String(c ?? "").trim()))]
    .filter(c => c && !_moviesRead.has(c));
  if (!unknown.length) return;
  try {
    const res = await api("/api/movies/colours", { method: "POST", body: { colours: unknown } });
    const data = res.ok ? await res.json() : {};
    for (const c of unknown) {
      const read = data?.readable?.[c];
      if (typeof read === "boolean") _moviesRead.set(c, read);
    }
  } catch (_) {
    // Unanswered: the browser's reading stands, and the save says what it whitens.
  }
}

// A typed colour the tab sends as typed: the server's verdict once it has
// answered, the browser's until then (the save whitens, and says, whatever
// slips through that window).
function _colourAccepted(value) {
  const text = String(value ?? "").trim();
  if (!text) return false;
  const read = _moviesRead.get(text);
  return read !== undefined ? read : parseCssColour(text) !== null;
}

// Marks a colour field by the server's answer, and moves the swatch to a colour
// it accepts (a bare `ff0000` the renderer reads but the browser does not leaves
// the swatch alone). `resave`: the answer turned a colour the browser passed into
// one the save will not send as typed, or back, so the section is saved again.
async function _checkColourField(text, swatch, { resave = false } = {}) {
  const typed = text.value.trim();
  const before = _colourAccepted(typed);
  await _askMoviesRead([typed]);
  if (text.value.trim() !== typed) return;  // typed on since: that edit asks for itself
  const accepted = _colourAccepted(typed);
  text.style.borderColor = accepted ? "" : "var(--bad)";
  const c = accepted ? parseCssColour(typed) : null;
  if (c) swatch.value = _hex6(c).toLowerCase();
  if (resave && accepted !== before) debounce("movies", _saveMovies);
}

function _hex6(c) {
  const h = n => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");
  return `#${h(c.r)}${h(c.g)}${h(c.b)}`.toUpperCase();
}

// The swatch is <input type="color">, which the HTML spec gives no alpha — so it
// carries the RGB and the text field carries the whole value. Re-picking a hue
// must not throw away an alpha the text field already had.
function _withAlpha(hex6, alpha) {
  if (alpha >= 1) return hex6;
  const a = Math.max(0, Math.min(255, Math.round(alpha * 255)));
  return (hex6 + a.toString(16).padStart(2, "0")).toUpperCase();
}

function _channelEls(ch) {
  const sel = `[data-channel="${CSS.escape(ch)}"]`;
  return {
    swatch: document.querySelector(`.movies-ch-colour${sel}`),
    text: document.querySelector(`.movies-ch-colour-text${sel}`),
    natural: document.querySelector(`.movies-ch-natural${sel}`),
    opacity: document.querySelector(`.movies-ch-opacity${sel}`),
    readout: document.querySelector(`.movies-ch-opacity-value${sel}`),
    displayMin: document.querySelector(`.movies-ch-display-min${sel}`),
    displayMax: document.querySelector(`.movies-ch-display-max${sel}`),
    smooth: document.querySelector(`.movies-ch-smooth${sel}`),
    paint: document.querySelector(`.movies-ch-paint${sel}`),
    paintBackground: document.querySelector(`.movies-ch-paint-background${sel}`),
    rangeUnit: document.querySelector(`.movies-ch-range-unit${sel}`),
  };
}

// The backgrounds a cell paint subtracts, in `REPORTER_BACKGROUNDS`' order (the
// first is the default). The list once lacked local, so a saved local came back
// as gap and was saved over; a value it lacks is now shown as stored (`setMenu`).
const PAINT_BACKGROUNDS = ["gap", "outside", "local", "band"];
// What a percentile range starts at when the unit is switched with the fields
// empty: the bright tail, leaving the dim bulk dark. The histogram under the row
// is how to see whether the cut lands between the two.
const PERCENTILE_PROPOSAL = [99, 99.9];

// A number field's value, or null when blank or unreadable. 0 is a real value.
function _numberOrNull(el) {
  if (!el || el.value.trim() === "") return null;
  const n = Number(el.value);
  return Number.isFinite(n) ? n : null;
}

// The fixed display range and the blur, for a fluorescence channel. Blank min and
// max = each frame stretched between its own darkest and brightest pixels (the
// default); a set pair maps those raw counts to black and full colour on EVERY
// frame, so the background stays black and a dark channel stays dark.
function _buildLevelControls(ch, {
  displayMin, displayMax, smoothPx, paint = "image", paintBackground = "gap",
  rangeUnit = "counts",
}) {
  const group = document.createElement("span");
  group.className = "movies-ch-levels";
  group.title = "Display range: at or below the min is black, at or above the max is "
    + "full colour, the same on every frame and position. In counts, or in "
    + "percentiles of the experiment's readings. Blank = each frame stretched on its "
    + "own. The preview shows the experiment's readings under the row.";
  const mk = (cls, value, label, step) => {
    const el = document.createElement("input");
    el.type = "number"; el.step = step; el.className = cls; el.dataset.channel = ch;
    el.placeholder = "auto";
    el.value = typeof value === "number" ? String(value) : "";
    el.setAttribute("aria-label", `${ch} ${label}`);
    return el;
  };
  const lo = mk("movies-ch-display-min", displayMin, "display minimum", "any");
  const hi = mk("movies-ch-display-max", displayMax, "display maximum", "any");
  const smooth = mk("movies-ch-smooth", smoothPx > 0 ? smoothPx : null, "blur (px)", "0.5");
  smooth.min = "0"; smooth.max = "20"; smooth.placeholder = "0";
  smooth.title = "Blur in pixels before display, to calm a dim channel's speckle. 0 = none.";
  // A half-set or inverted range cannot be drawn (the movie falls back to the
  // per-frame stretch and says so); mark it rather than correct it mid-typing.
  // A percentile outside 0-100 is marked too (the save refuses it).
  let unitSel = null;
  const check = () => {
    const a = _numberOrNull(lo), b = _numberOrNull(hi);
    const pct = unitSel !== null && unitSel.value === "percentile";
    const outside = v => pct && v !== null && (v < 0 || v > 100);
    const bad = (a === null) !== (b === null) || (a !== null && b !== null && b <= a)
      || outside(a) || outside(b);
    for (const el of [lo, hi]) el.style.borderColor = bad ? "var(--bad)" : "";
  };
  lo.addEventListener("input", check);
  hi.addEventListener("input", check);
  check();
  const word = (t) => { const s = document.createElement("span"); s.className = "label-hint"; s.textContent = t; return s; };
  // Paint: the image's pixels, or each tracked cell filled with its reporter mean
  // minus a background from the lineage table (expression mode only; the movie
  // and the preview say why when a channel cannot be painted so). The range is
  // then in counts ABOVE that background, and the blur does not apply.
  const mkSelect = (cls, value, options, label) => {
    const el = document.createElement("select");
    el.className = cls; el.dataset.channel = ch;
    el.setAttribute("aria-label", `${ch} ${label}`);
    for (const [v, text] of options) el.appendChild(optionEl(v, text));
    setMenu(el, value || options[0][0]);
    return el;
  };
  const paintSel = mkSelect("movies-ch-paint", paint,
    [["image", "image"], ["cell", "cells"]], "paint");
  paintSel.title = "image: the frame's pixels. cells: each tracked cell filled with its "
    + "reporter mean minus the chosen background (expression mode, after lineage); "
    + "the range is then in counts above that background.";
  const bgSel = mkSelect("movies-ch-paint-background",
    paintBackground,
    PAINT_BACKGROUNDS.map(v => [v, `${v} bg`]), "paint background");
  bgSel.title = "The background subtracted from each cell's mean: gap (between the "
    + "cells, in the chamber, one per frame), outside (beyond the crop rectangle), "
    + "local (the cell-free pixels around each cell), or band (the cell-free pixels at "
    + "the cell's depth, across the chamber). Named on the frame.";
  // What the two numbers are in: counts (raw, or above the paint
  // background for cells), or percentiles of the experiment's readings, which the
  // movie resolves to counts once per run. The preview draws those readings under
  // the row with the min and max marked, and says the counts they came to.
  unitSel = mkSelect("movies-ch-range-unit", rangeUnit,
    [["counts", "counts"], ["percentile", "pct"]], "range unit");
  unitSel.title = "What the range is in: counts, or percentiles (0-100) of the "
    + "experiment's readings, turned into counts once per movie run. A good start in "
    + "percentiles is 99 to 99.9; read the histogram under the row.";
  // The unit and its meaning, said where the numbers are typed.
  const applyUnit = () => {
    const cells = paintSel.value === "cell";
    const pct = unitSel.value === "percentile";
    const bg = bgSel.value;
    const what = pct ? "percentile, 0-100"
      : cells ? `counts above the ${bg} background` : "raw counts";
    lo.placeholder = pct ? "99" : (cells ? "set" : "auto");
    hi.placeholder = pct ? "99.9" : (cells ? "set" : "auto");
    for (const [el, end] of [[lo, "min"], [hi, "max"]]) {
      el.title = `Display ${end}, ${what}.`;
      el.setAttribute("aria-label", `${ch} display ${end} (${what})`);
      if (pct) { el.min = "0"; el.max = "100"; }
      else { el.removeAttribute("min"); el.removeAttribute("max"); }
    }
    check();
  };
  const applyPaint = () => {
    const cells = paintSel.value === "cell";
    bgSel.style.display = cells ? "" : "none";
    smooth.disabled = cells;
    smooth.style.opacity = cells ? "0.45" : "";
    applyUnit();
  };
  unitSel.addEventListener("change", () => {
    const blank = _numberOrNull(lo) === null && _numberOrNull(hi) === null;
    const proposed = _numberOrNull(lo) === PERCENTILE_PROPOSAL[0]
      && _numberOrNull(hi) === PERCENTILE_PROPOSAL[1];
    if (unitSel.value === "percentile" && blank) {
      lo.value = String(PERCENTILE_PROPOSAL[0]);
      hi.value = String(PERCENTILE_PROPOSAL[1]);
    } else if (unitSel.value === "counts" && proposed) {
      // The untouched proposal means nothing in counts: cleared, not reinterpreted.
      lo.value = ""; hi.value = "";
    }
    applyUnit();
  });
  paintSel.addEventListener("change", applyPaint);
  bgSel.addEventListener("change", applyUnit);
  applyPaint();
  group.append(word("range"), lo, word("–"), hi, unitSel, word("blur"), smooth,
    word("px"), word("paint"), paintSel, bgSel);
  return group;
}

// The fill is a CSS variable rather than the native accent track: Chrome stops
// the accent at the thumb's CENTRE, so a slider at its maximum shows a sliver of
// empty track and does not read as 100%.
function _setRangeFill(el) {
  const lo = Number(el.min || 0), hi = Number(el.max || 100);
  const pct = hi > lo ? ((Number(el.value) - lo) / (hi - lo)) * 100 : 0;
  el.style.setProperty("--fill", `${pct}%`);
}

function _buildChannelRow(ch, {
  enabled, colour, opacity, natural, edited = false,
  displayMin = null, displayMax = null, smoothPx = 0, isPhase = false,
  paint = "image", paintBackground = "gap", rangeUnit = "counts",
}) {
  const row = document.createElement("div");
  row.className = "movies-ch-row";
  // The preview finds the row to draw the channel's readings under.
  row.dataset.channel = ch;

  const lbl = document.createElement("label");
  // No inline width: the name column is a track of the shared grid, so the
  // swatches and sliders line up down the list instead of stepping with the
  // length of the channel name.
  lbl.className = "check-option movies-ch-name";
  const cb = document.createElement("input");
  cb.type = "checkbox"; cb.dataset.channel = ch; cb.checked = enabled;
  cb.className = "movies-ch-enable";
  lbl.appendChild(cb);
  lbl.appendChild(document.createTextNode(ch));

  const parsed = parseCssColour(colour) || { r: 255, g: 255, b: 255, a: 1 };
  const swatch = document.createElement("input");
  swatch.type = "color"; swatch.value = _hex6(parsed).toLowerCase();
  swatch.dataset.channel = ch; swatch.className = "movies-ch-colour";

  // Authoritative: the swatch cannot express alpha, so the typed value is the
  // one that is saved. Any CSS form the renderer reads is accepted here.
  const text = document.createElement("input");
  text.type = "text"; text.value = colour;
  text.dataset.channel = ch; text.className = "movies-ch-colour-text";
  // Saved only when the USER chose it: an unedited channel takes
  // its position's preset at render time, so a mixed or AuxProt plate is drawn per
  // position instead of in one saved table.
  text.dataset.edited = edited ? "1" : "";
  text.spellcheck = false;
  text.setAttribute("aria-label", `${ch} colour`);
  text.title = "A colour the movies read: #RGB, #RRGGBB, #RRGGBBAA, rgb()/rgba(), hsl()/hsla(), hwb(), "
    + "or a colour name. One they cannot read (oklch(), color()) is marked, and the swatch's colour is saved.";

  // No tint AND no boost: the channel's own greyscale. Not expressible as a
  // colour, because `boost_factor` is global — which is exactly why it is a
  // separate control rather than "just set it to white".
  const naturalLbl = document.createElement("label");
  naturalLbl.className = "check-option movies-ch-cell-natural";
  naturalLbl.title = "Draw this channel as it is: no colour tint, and the global Boost factor left off.";
  const naturalCb = document.createElement("input");
  naturalCb.type = "checkbox"; naturalCb.dataset.channel = ch;
  naturalCb.className = "movies-ch-natural"; naturalCb.checked = !!natural;
  naturalLbl.appendChild(naturalCb);
  naturalLbl.appendChild(document.createTextNode("natural"));

  const slider = document.createElement("input");
  slider.type = "range"; slider.min = "0"; slider.max = "100"; slider.step = "1";
  slider.value = String(Math.round(opacity * 100));
  slider.dataset.channel = ch; slider.className = "movies-ch-opacity fc-range";
  slider.setAttribute("aria-label", `${ch} opacity`);
  slider.title = "Per-channel opacity. Multiplies any alpha the colour itself carries.";
  _setRangeFill(slider);

  const readout = document.createElement("span");
  readout.dataset.channel = ch; readout.className = "movies-ch-opacity-value";
  readout.textContent = `${slider.value}%`;

  // The swatch only ever sets the RGB half; whatever alpha the text field holds
  // survives a re-pick.
  swatch.addEventListener("input", () => {
    const current = parseCssColour(text.value);
    text.value = _withAlpha(swatch.value.toUpperCase(), current ? current.a : 1);
    text.style.borderColor = "";
    text.dataset.edited = "1";
  });
  text.addEventListener("input", () => {
    text.dataset.edited = "1";
    // An unreadable colour is marked, not corrected: silently rewriting what
    // someone is halfway through typing is how a field fights its user. Marked
    // at once by what is known, then by the server's answer.
    text.style.borderColor = _colourAccepted(text.value) ? "" : "var(--bad)";
    _checkColourField(text, swatch, { resave: true });
  });
  slider.addEventListener("input", () => {
    readout.textContent = `${slider.value}%`;
    _setRangeFill(slider);
  });

  // A natural channel ignores its colour, so the two colour controls are disabled
  // rather than left live and lying about what will be drawn.
  const applyNatural = () => {
    const on = naturalCb.checked;
    swatch.disabled = on;
    text.disabled = on;
    for (const el of [swatch, text]) el.style.opacity = on ? "0.45" : "";
  };
  naturalCb.addEventListener("change", applyNatural);
  applyNatural();

  // Every child of the row is one CELL of the shared column grid (app.css,
  // `.movies-ch-grid`): a control appended straight to the row lands in
  // whatever column is free, which is how the range and paint controls ended up
  // wrapping under the name. A new control goes INSIDE a cell; a new
  // cell needs a rule in app.css (held by a layout test in the maintainers' suite).
  const cell = (cls, ...els) => {
    const c = document.createElement("span");
    c.className = cls;
    c.append(...els);
    return c;
  };
  row.append(lbl, cell("movies-ch-cell-colour", swatch, text), naturalLbl,
    cell("movies-ch-cell-opacity", slider, readout));
  // Phase keeps its own contrast stretch: the range and blur are for fluorescence.
  if (!isPhase) {
    row.append(_buildLevelControls(ch, {
      displayMin, displayMax, smoothPx, paint, paintBackground, rangeUnit,
    }));
  }
  // The config paints these controls, never the browser. On a reload (or a
  // session restore) Chromium restores saved form state into them AFTER this
  // render: every swatch came back #e8e6e3 while its text field kept the
  // preset's colour, until a preset button repainted it.
  for (const el of row.querySelectorAll("input")) el.autocomplete = "off";
  return row;
}

function renderMoviesChannels(config) {
  const allChannels = availableChannels(config);
  const saved = config.movies?.channels || {};
  // A channel with no saved colour defaults to the effective PRESET's colour,
  // not white — white swatches on a P+A config were the UI describing a run
  // that would not happen (the renderer resolves the preset itself).
  const container = document.getElementById("moviesChannelRows");
  if (!container) return;
  container.innerHTML = "";
  if (!allChannels.length) {
    // The note is an element, not a bare text node: the container is a grid,
    // and a text node would be squeezed into its first (name) column.
    const note = elsewhereNote(config);
    if (note) container.appendChild(Object.assign(document.createElement("p"), { className: "field-help", textContent: note }));
    else renderEmptyState(container, { text: noneDetected("channels"), goto: "setup" });
    return;
  }
  for (const ch of allChannels) {
    const savedCh = saved[ch] || {};
    const key = _moviesChannelKey(ch);
    const enabledByDefault = key !== "phase";
    // A stored true only: `!== false` drew the string "false" as on.
    const enabled = storedOn(savedCh.enabled ?? enabledByDefault);
    const presetColour = _defaultColour(config, ch);
    // A saved colour keeps the user's own spelling — `rgba(…)` and `white` are
    // as valid here as a hex triple, so it is NOT upper-cased on the way in.
    const colour = savedCh.colour || presetColour;
    // A saved colour equal to the preset's is not a choice: it was written by a tab
    // that saved every channel, and keeping it would freeze one table over every
    // position's own preset.
    const edited = !!savedCh.colour && !_sameColour(savedCh.colour, presetColour);
    // 0 is a real opacity, so the default is applied on ABSENCE, not falsiness.
    const opacity = typeof savedCh.opacity === "number" ? savedCh.opacity : 1;
    const natural = storedOn(savedCh.natural);
    container.appendChild(_buildChannelRow(ch, {
      enabled, colour, opacity, natural, edited,
      displayMin: typeof savedCh.display_min === "number" ? savedCh.display_min : null,
      displayMax: typeof savedCh.display_max === "number" ? savedCh.display_max : null,
      smoothPx: typeof savedCh.smooth_px === "number" ? savedCh.smooth_px : 0,
      isPhase: key === "phase",
      paint: savedCh.paint,
      paintBackground: savedCh.paint_background,
      rangeUnit: savedCh.range_unit,
    }));
  }
  // Cosmetic: a check that cannot run leaves the rows as drawn.
  _checkSavedColours(container).catch(() => {});
}

// A saved colour the movies cannot read (a hand-edited config) is marked on
// paint, one request for every row; nothing is saved for it.
async function _checkSavedColours(container) {
  const texts = Array.from(container.querySelectorAll(".movies-ch-colour-text"));
  await _askMoviesRead(texts.map(t => t.value));
  for (const text of texts) {
    const swatch = Array.from(container.querySelectorAll(".movies-ch-colour"))
      .find(s => s.dataset.channel === text.dataset.channel);
    if (swatch) _checkColourField(text, swatch);
  }
}

function _setPresetProvenance(detected, stored, effective) {
  // Say where the active preset came from. A detected value that looked like a
  // saved choice would be its own small lie — and the user has to be able to see
  // that overriding it only takes effect where the sheet says nothing.
  const el = document.getElementById("moviesPresetProvenance");
  if (!el) return;
  if (detected.movies_expression) {
    // Reporter experiment: the renderer leaves the sheet's role colours out.
    el.textContent = "Fluorescence is expression: each channel in its fluorophore "
      + "colour unless you colour it.";
    el.style.display = "";
    return;
  }
  if (!detected.movies_colour_preset) {
    // A vocabulary no preset names: the sheet still colours every channel.
    const named = Object.keys(detected.channel_colours || {});
    el.textContent = named.length
      ? `Colours from ${detected.source} for ${named.join(", ")}.`
      : "";
    el.style.display = named.length ? "" : "none";
    return;
  }
  const overridden = stored !== effective && stored !== "default";
  el.textContent = overridden
    ? `${presetLabel(effective)}, from ${detected.source}; overrides the saved `
      + `${presetLabel(stored)} where the sheet says.`
    : `${presetLabel(effective)}, from ${detected.source} (not saved).`;
  el.style.display = "";
}

function applyMoviesPreset(preset) {
  preset = _canonicalPreset(preset);
  const presetMap = MOVIES_COLOR_PRESETS[preset] || MOVIES_COLOR_PRESETS["default"];
  document.querySelectorAll(".movies-ch-colour").forEach(picker => {
    const ch = picker.dataset.channel || "";
    const resolved = _colourIn(presetMap, ch);
    if (!resolved) return;
    picker.value = resolved.toLowerCase();
    // Looked up by data-channel, never by DOM adjacency: the row grew a slider
    // between the swatch and its label, and `nextElementSibling` would have
    // written the colour into it without failing.
    const { text } = _channelEls(ch);
    // A preset's colour is the preset's, not a choice: not saved.
    if (text) { text.value = resolved.toUpperCase(); text.style.borderColor = ""; text.dataset.edited = ""; }
  });
  document.querySelectorAll(".movies-preset").forEach(btn =>
    btn.classList.toggle("active", btn.dataset.preset === preset));
}

function getMoviesChannels() {
  const channels = {};
  document.querySelectorAll(".movies-ch-enable").forEach(cb => {
    const ch = cb.dataset.channel;
    if (!ch) return;
    const {
      text, swatch, natural, opacity, displayMin, displayMax, smooth, paint, paintBackground,
      rangeUnit,
    } = _channelEls(ch);
    // The text field is authoritative — it is the only one that can hold alpha.
    // An unreadable value falls back to the swatch rather than to white, so a
    // half-typed colour cannot silently reset a channel someone had set.
    let colour = text ? text.value.trim() : "";
    if (!_colourAccepted(colour)) {
      colour = swatch ? swatch.value.toUpperCase() : "#FFFFFF";
    }
    channels[ch] = {
      enabled: cb.checked,
      // Only a colour the user chose; the preset's colour is resolved per position
      // at render time.
      colour: text && text.dataset.edited === "1" ? colour : null,
      opacity: opacity ? Math.max(0, Math.min(1, Number(opacity.value) / 100)) : 1,
      natural: !!(natural && natural.checked),
      // Null when blank (a phase row has no fields): the per-frame stretch.
      display_min: _numberOrNull(displayMin),
      display_max: _numberOrNull(displayMax),
      smooth_px: _numberOrNull(smooth) ?? 0,
      // `image` unless the row says cells (a phase row has no paint control).
      paint: paint ? paint.value : "image",
      paint_background: paintBackground ? paintBackground.value : "gap",
      // What display_min / display_max are in (counts unless the row says pct).
      range_unit: rangeUnit ? rangeUnit.value : "counts",
    };
  });
  return channels;
}

function _updateLifSectionVisibility(sourceType) {
  const isLif = sourceType === "lif";
  const lifSec = document.getElementById("lifMoviesSection");
  const tiffSec = document.getElementById("tiffFrameRangeSection");
  if (lifSec) lifSec.style.display = isLif ? "" : "none";
  if (tiffSec) tiffSec.style.display = isLif ? "none" : "";
}

async function _prefillLifFrameRange() {
  const lfsEl = document.getElementById("lifFrameStart");
  const lfeEl = document.getElementById("lifFrameEnd");
  if (!lfsEl || !lfeEl || lfeEl.value) return;
  try {
    const res = await api("/api/movies/lif-frame-count");
    const data = await res.json();
    if (data.n_frames && data.n_frames > 0) {
      if (!lfsEl.value) lfsEl.value = 1;
      lfeEl.value = data.n_frames;
    }
  } catch (_) { /* ignore — leave inputs empty */ }
}

function renderTimelapseLabelsTable(splits) {
  const container = document.getElementById("timelapseLabelsTable");
  if (!container) return;
  container.innerHTML = "";
  if (!splits.length) return;
  const table = document.createElement("table");
  table.className = "range-table"; table.style.maxWidth = "420px";
  table.innerHTML = "<thead><tr><th>Condition</th><th>Starts at frame</th><th></th></tr></thead>";
  const tbody = document.createElement("tbody");
  for (const [name, startFrame] of splits) tbody.appendChild(_splitRow(name, startFrame));
  table.appendChild(tbody);
  container.appendChild(table);
}

// The shared `_splitRow` helper's delete button only removes the <tr>, and
// `wireAutosave` listens for input/change — neither of which a `row.remove()`
// emits. So deleting a saved LIF timelapse label updated the table and nothing
// else, and the label came back on reload. settings.js works around
// the same helper at its own call site; this is the Movies half.
function _wireLabelRowRemoval(container, save) {
  if (!container || container.dataset.removeWired === "1") return;
  container.dataset.removeWired = "1";
  container.addEventListener("click", (ev) => {
    if (ev.target?.closest("button")) setTimeout(save, 0);
  });
}

/** One timelapse label row as the save sends it, `null` when its start is blank.
 *  The start goes as typed (`asTyped`): a 12.5, a 0 or a word reaches the save,
 *  which drops the label and says so, where a parseInt sent 12.5 as 12 and the
 *  page dropped a 0 without a word. */
export function timelapseLabelRow(nameRaw, startRaw) {
  const startFrame = asTyped(startRaw);
  if (startFrame === null) return null;
  return { name: String(nameRaw ?? "").trim() || null, startFrame };
}

function collectTimelapseLabelRows() {
  const rows = document.querySelectorAll("#timelapseLabelsTable tbody tr");
  const splits = [];
  for (const row of rows) {
    const inputs = row.querySelectorAll("input");
    const sent = timelapseLabelRow(inputs[0]?.value, inputs[1]?.value);
    if (sent) splits.push(sent);
  }
  return splits.length ? splits : null;
}

function _updateMultipanelVisibility(layout) {
  const section = document.getElementById("multipanelGridSection");
  if (section) section.style.display = layout === "multipanel" ? "" : "none";
}

// The images on the Movies tab cut into chambers, with their chambers' names,
// as last drawn.
let _moviesImageChambers = {};

/* What a grid slot can show: each exported image, an image cut into chambers
 * replaced by its chambers: a slot naming that image was a blank panel
 *. A source that applies no crop draws a chamber's slot as its whole
 * image, once per grid, and the run says so (`_movie_slots`). */
function gridPositions(config) {
  const chambers = chambersByImage(config);
  return availablePositions(config).flatMap(p => chambers[p] || [p]);
}

function renderMultipanelGrid(rows, cols, config, assignments) {
  const container = document.getElementById("multipanelGridView");
  if (!container) return;
  container.style.gridTemplateColumns = `repeat(${cols}, minmax(90px, 160px))`;
  container.innerHTML = "";
  const availPos = gridPositions(config);
  const chambered = chambersByImage(config);
  const total = rows * cols;
  for (let i = 0; i < total; i++) {
    const sel = document.createElement("select");
    sel.className = "multipanel-slot";
    sel.dataset.slot = String(i);
    sel.append(optionEl("", "— empty —"), ...availPos.map(p => optionEl(p)));
    const stored = (assignments && assignments[i]) ? String(assignments[i]) : "";
    // A stored name with no option keeps one, or the select reads "" and the
    // next save empties the slot; an image cut into chambers draws uncut
    // (`_uncut_slot_images`), and says so.
    if (stored && !availPos.includes(stored)) {
      sel.append(optionEl(stored, chambered[stored]
        ? `${stored} (cut into chambers: drawn uncut)` : stored));
    }
    sel.value = stored;
    container.appendChild(sel);
  }
}

function collectMultipanelAssignments() {
  return [...document.querySelectorAll(".multipanel-slot")].map(s => s.value);
}

function getMoviesSettings() {
  // No shipped default restated here: a missing control is left out (undefined)
  // or sent blank, and the settings patch saves its own default.
  const useSplitRanges = document.getElementById("moviesUseSplitRanges")?.checked;
  const frameStart = document.getElementById("moviesFrameStart")?.value;
  const frameEnd = document.getElementById("moviesFrameEnd")?.value;
  // No button pressed: the config holds a preset none of them is, sent back as stored.
  const activePreset = document.querySelector(".movies-preset.active")?.dataset.preset
    ?? state.currentConfig?.movies?.colour_preset;
  const layout = document.getElementById("moviesLayout")?.value;
  const srcType = document.getElementById("moviesSource")?.value || "tiff";
  const procMode = document.getElementById("moviesProcessing")?.value || "none";
  const tiffSource = _TIFF_SOURCE_REVERSE[`${srcType}:${procMode}`] ?? srcType;
  const settings = {
    // Sent as typed, so the save can say what it cuts (12.5 saves 12, and says
    // so). A blank or missing box is NaN, sent as null, which the
    // patch saves as its default.
    fps: parseFloat(document.getElementById("moviesFps")?.value ?? ""),
    quality: parseFloat(document.getElementById("moviesQuality")?.value ?? ""),
    boostFactor: parseFloat(document.getElementById("moviesBoostFactor")?.value ?? ""),
    layout, tiffSource, colourPreset: activePreset, useSplitRanges,
    darkBackground: document.getElementById("moviesDarkBackground")?.checked,
    gpuEncode: document.getElementById("moviesGpuEncode")?.value,
    // The frame boxes go as typed too, so the save refuses a 12.5 that was cut
    // to 12 here before.
    frameRangeStart: useSplitRanges === false ? asTyped(frameStart) : null,
    frameRangeEnd: useSplitRanges === false ? asTyped(frameEnd) : null,
    positions: chamberBoxValues("moviesPositions", _moviesImageChambers),
    channels: getMoviesChannels(),
  };
  if (srcType === "lif") {
    const lfs = document.getElementById("lifFrameStart")?.value;
    const lfe = document.getElementById("lifFrameEnd")?.value;
    settings.lifFrameRangeStart = asTyped(lfs);
    settings.lifFrameRangeEnd = asTyped(lfe);
  }
  // Both render paths (TIFF and LIF) consume the condition overlay, so this is
  // collected unconditionally — it used to sit inside the `lif` branch, which is
  // why a TIFF-source movie could never save one.
  settings.timelapseLabels = collectTimelapseLabelRows();
  if (layout === "multipanel") {
    settings.multipanelRows = asTyped(document.getElementById("multipanelRows")?.value || "2");
    settings.multipanelCols = asTyped(document.getElementById("multipanelCols")?.value || "2");
    settings.multipanelAssignments = collectMultipanelAssignments();
  }
  return settings;
}

export function updateMoviesRunControls() {
  const running = state.moviesRunState === "running";
  ["testMovies", "runMovies"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = running;
  });
  const terminal = document.getElementById("moviesTerminal");
  const hasContent = terminal && terminal.childElementCount > 0;
  if (terminal) terminal.style.display = (running || hasContent) ? "block" : "none";
  const statusEl = document.getElementById("moviesRunStatus");
  if (statusEl) statusEl.classList.toggle("with-terminal", running || hasContent);
}

export async function refreshMoviesRunStatus() {
  const res = await api("/api/movies/run-status");
  const data = await res.json();
  state.moviesRunState = data.state || "idle";
  const statusEl = document.getElementById("moviesRunStatus");
  if (statusEl) statusEl.textContent = data.message || "";
  if (data.log && data.log.length) {
    setTerminalLines("moviesTerminal", data.log);
    const terminal = document.getElementById("moviesTerminal");
    if (terminal) terminal.style.display = "block";
  }
  updateMoviesRunControls();
}

async function startMoviesRun(test = false) {
  const body = getMoviesSettings();
  const res = await api("/api/movies/settings", { method: "POST", body });
  const data = await res.json();
  if (data.config) state.mergeConfig?.(data.config, "movies");
  if (res.ok) _showMoviesAdjusted(data);
  if (!res.ok) {
    // A refused save starts no run; say why, or the button looks dead.
    const why = data.error || data.message || res.statusText || "The movies settings were not saved.";
    const statusEl = document.getElementById("moviesRunStatus");
    if (statusEl) statusEl.textContent = why;
    log(why);
    return;
  }
  state.moviesRunState = "running";
  updateMoviesRunControls();
  const endpoint = test ? "/api/movies/test" : "/api/movies/run";
  const runRes = await api(endpoint, { method: "POST", body: {} });
  const runData = await runRes.json();
  // startMoviesRun set "running" before the POST, so a terminal state here can only
  // have come from the movies-state event of a run that finished before this
  // response arrived. The response describes the start; the event is newer. Read
  // the final status instead of overwriting it with "Running".
  if (state.moviesRunState === "succeeded" || state.moviesRunState === "failed") {
    await refreshMoviesRunStatus().catch(() => {});
  } else {
    state.moviesRunState = runData.state || "idle";
    const statusEl = document.getElementById("moviesRunStatus");
    if (statusEl) statusEl.textContent = runData.message || "";
    if (runData.log && runData.log.length) {
      setTerminalLines("moviesTerminal", runData.log);
      const terminal = document.getElementById("moviesTerminal");
      if (terminal) terminal.style.display = "block";
    }
    updateMoviesRunControls();
  }
  if (!runRes.ok) log(runData.message || JSON.stringify(runData, null, 2));
  else log(runData.message || "Movies run started.");
}

/* ── Staleness ───────────────────────────────────────────────────────────────
 * Same contract as Pipeline Settings'. This tab is painted from the
 * config only on a load, and other sections write that config through the silent
 * `mergeConfig`. On a fresh experiment the load comes before the export, so the
 * channel rows, the position list and the preview's positions stayed empty until
 * the webapp was restarted. A merge by another section marks the tab
 * stale; showing it repaints, unless it holds an edit the server has not
 * acknowledged. */
let _moviesStaleBy = null;

export function markMoviesStale(byKey) {
  if (byKey === "movies") return;
  _moviesStaleBy = byKey || "(unkeyed merge)";
}

export function refreshStaleMovies(config = state.currentConfig) {
  if (!_moviesStaleBy || hasUnsavedEdits("movies")) return false;
  console.info("[friendchip] repainted Movies", { after: _moviesStaleBy });
  populateMoviesTab(config);
  return true;
}

export function refreshMoviesOnShow(config = state.currentConfig) {
  if (refreshStaleMovies(config)) return true;
  // The preview's positions are the exported Tiff/Pos* folders, and an export
  // creates them without writing the config — so they are re-listed on every
  // showing, stale or not. One cheap request.
  loadMoviesPreviewPositions(config).then(() => requestMoviesPreview({ immediate: true }));
  return false;
}

export function populateMoviesTab(config) {
  _moviesStaleBy = null;
  // What an earlier save changed is in the boxes now; another experiment's
  // line would name its keys here.
  showSaveAdjusted("moviesSaveAdjusted", "");
  renderMoviesChannels(config);
  // Positions come from the config, so they are refreshed with it; the first
  // draw is deferred to the end of this function, once the controls it reads
  // have been populated.
  loadMoviesPreviewPositions(config).then(() => requestMoviesPreview({ immediate: true }));
  const mv = config.movies || {};
  // A value the config leaves unset paints the served default (`_shipped`,
  // /api/state's default_config()); the tab keeps no copy.
  const fpsEl = document.getElementById("moviesFps"); if (fpsEl) fpsEl.value = mv.fps ?? _shipped("movies.fps");
  const qualEl = document.getElementById("moviesQuality"); if (qualEl) qualEl.value = mv.quality ?? _shipped("movies.quality");
  const boostEl = document.getElementById("moviesBoostFactor"); if (boostEl) boostEl.value = mv.boost_factor ?? _shipped("movies.boost_factor");
  const storedLayout = mv.layout || _shipped("movies.layout");
  const layoutEl = document.getElementById("moviesLayout");
  setMenu(layoutEl, storedLayout);
  const layout = layoutEl?.value ?? storedLayout;
  const gpuEncEl = document.getElementById("moviesGpuEncode"); setMenu(gpuEncEl, mv.gpu_encode || _shipped("movies.gpu_encode"));
  // One key, two menus. A value that is no pair of theirs stands whole in the
  // Source menu, and the save sends it back from there.
  const tiffSource = String(mv.tiff_source || _shipped("movies.tiff_source")).trim();
  const [srcType, procMode] = _TIFF_SOURCE_MAP[tiffSource.toLowerCase()] || [tiffSource, "none"];
  setMenu(document.getElementById("moviesSource"), srcType);
  setMenu(document.getElementById("moviesProcessing"), procMode);
  _updateProcessingOptions(srcType);
  _updateLifSectionVisibility(srcType);
  const useSplit = storedOn(mv.use_split_ranges ?? _shipped("movies.use_split_ranges"));
  const useSplitEl = document.getElementById("moviesUseSplitRanges"); if (useSplitEl) useSplitEl.checked = useSplit;
  const darkBgEl = document.getElementById("moviesDarkBackground"); if (darkBgEl) darkBgEl.checked = storedOn(mv.dark_background ?? _shipped("movies.dark_background"));
  const frameRangeFields = document.getElementById("moviesFrameRangeFields");
  if (frameRangeFields) frameRangeFields.style.display = useSplit ? "none" : "flex";
  // ASSIGNED EITHER WAY. These only used to be written when the incoming range
  // was an array, and the DOM is reused across experiments — so B, whose
  // `frame_range` is null (all frames), inherited A's [50,100] in the text
  // fields, `getMoviesSettings` sent it on the next edit or Run, and the patch
  // persisted a truncation nobody asked for.
  const _mvRange = Array.isArray(mv.frame_range) ? mv.frame_range : [];
  const startEl = document.getElementById("moviesFrameStart"); if (startEl) startEl.value = _mvRange[0] || "";
  const endEl = document.getElementById("moviesFrameEnd"); if (endEl) endEl.value = _mvRange[1] || "";
  if (mv.lif_frame_range && Array.isArray(mv.lif_frame_range)) {
    const lsEl = document.getElementById("lifFrameStart"); if (lsEl) lsEl.value = mv.lif_frame_range[0] || "";
    const leEl = document.getElementById("lifFrameEnd"); if (leEl) leEl.value = mv.lif_frame_range[1] || "";
  } else if (srcType === "lif") {
    // No frame range saved yet — fetch actual frame count from the source file
    setTimeout(_prefillLifFrameRange, 0);
  }
  const rawLabels = Array.isArray(mv.timelapse_labels) && mv.timelapse_labels.length
    ? mv.timelapse_labels
    : (Array.isArray(mv.lif_splits) ? mv.lif_splits : []);
  renderTimelapseLabelsTable(rawLabels.map(s => [s.name ?? "", s.start_frame ?? ""]));
  // The EFFECTIVE preset, not the stored one. movies.py resolves a per-position
  // preset from Metadata.txt and gives it PRIORITY over movies.colour_preset, so
  // on a P+A experiment the renderer draws purple/yellow whatever this says.
  // Showing the stored "default" there was the UI describing a run that would
  // not happen. `colour_preset` defaults to the literal "default",
  // so a saved value cannot be told from an untouched one — which is exactly why
  // the metadata wins here too, mirroring the renderer rather than guessing.
  const detected = state.detected || {};
  const stored = _canonicalPreset(mv.colour_preset);
  const preset = _canonicalPreset(detected.movies_colour_preset || stored);
  document.querySelectorAll(".movies-preset").forEach(btn => btn.classList.toggle("active", btn.dataset.preset === preset));
  _setPresetProvenance(detected, stored, preset);
  const allPositions = availablePositions(config);
  const savedPositions = Array.isArray(mv.positions) && mv.positions.length ? mv.positions : [];
  // A box for each chamber of an image cut into chambers, as on Pipeline
  // Settings. Only what the list holds is ticked: empty here is
  // the pipeline's selection, not every position.
  _moviesImageChambers = renderPositionBoxes(
    "moviesPositions", config, allPositions, savedPositions, savedPositions);
  _updateMultipanelVisibility(layout);
  if (layout === "multipanel") {
    const rows = mv.multipanel_rows || 2;
    const cols = mv.multipanel_cols || 2;
    const rowsEl = document.getElementById("multipanelRows"); if (rowsEl) rowsEl.value = rows;
    const colsEl = document.getElementById("multipanelCols"); if (colsEl) colsEl.value = cols;
    const assignments = Array.isArray(mv.multipanel_assignments) ? mv.multipanel_assignments : null;
    renderMultipanelGrid(rows, cols, config, assignments);
  }
}

// ── Preview panel ────────────────────────────────────────────────────────────
// The panel exists so a colour, an opacity and a boost can be chosen by LOOKING
// rather than by rendering a movie and waiting. It therefore has one obligation:
// to show what the renderer will draw. The server composites it through the
// renderer's own doors for that reason — nothing here reimplements compositing,
// and the only thing this file decides is WHEN to ask.
//
// Cost, measured 2026-09-18 over CIFS: 287 ms for the first
// frame of a position, 5-7 ms for any change to colour / opacity / boost, 40 ms
// to move to another frame. The debounce below is sized for the first of those,
// not the second.

const PREVIEW_DEBOUNCE_MS = 140;
let _previewTimer = null;
let _previewSeq = 0;          // the response of a superseded request is discarded

function _previewEls() {
  return {
    field: document.getElementById("moviesPreviewField"),
    img: document.getElementById("moviesPreviewImage"),
    placeholder: document.getElementById("moviesPreviewPlaceholder"),
    pos: document.getElementById("moviesPreviewPosition"),
    channels: document.getElementById("moviesPreviewChannels"),
    notes: document.getElementById("moviesPreviewNotes"),
  };
}

function _setPreviewMessage(text) {
  const { img, placeholder } = _previewEls();
  _drawRangeHistograms([]);  // no preview: no readings shown for it either
  if (img) img.style.display = "none";
  if (placeholder) { placeholder.textContent = text; placeholder.style.display = ""; }
}

// Why the last listing of the preview's positions failed; empty once one worked.
let _previewPositionsError = "";
export async function loadMoviesPreviewPositions(config) {
  const { pos } = _previewEls();
  if (!pos) return;
  const previous = pos.value;
  try {
    const res = await api("/api/movies/preview-positions");
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || data.message || `HTTP ${res.status}`);
    const list = data.positions || [];
    const labels = data.labels || {};
    fillSelect(pos, list, name => labels[name] || name);
    if (previous && list.includes(previous)) pos.value = previous;
    _previewPositionsError = "";
  } catch (err) {
    // Leave whatever is there; the refresh button retries. An empty select then
    // says the listing failed, not "No positions detected yet".
    _previewPositionsError = (err && err.message) || String(err);
  }
}

export function requestMoviesPreview({ immediate = false } = {}) {
  if (_previewTimer) clearTimeout(_previewTimer);
  const run = () => { _previewTimer = null; _fetchMoviesPreview(); };
  if (immediate) run();
  else _previewTimer = setTimeout(run, PREVIEW_DEBOUNCE_MS);
}

async function _fetchMoviesPreview() {
  const { img, placeholder, pos, channels, notes } = _previewEls();
  if (!img || !pos) return;
  const position = pos.value;
  // A filled select always has one picked: nothing picked is nothing to pick.
  if (!position) {
    _setPreviewMessage(_previewPositionsError
      ? `Could not list the positions: ${_previewPositionsError}. The refresh button tries again.`
      : noneDetected("positions"));
    return;
  }
  const seq = ++_previewSeq;
  if (placeholder && img.style.display === "none") placeholder.textContent = "Rendering…";
  let res, data;
  try {
    res = await api("/api/movies/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        position,
        // No frame is asked for: the server draws one from the middle of the
        // range the selected channels share. A frame picker is a control the
        // reader has to operate before the panel answers the question they
        // actually have, which is what the COLOURS look like.
        // The LIVE settings, not the saved config: the section autosaves 600 ms
        // after the last edit, so previewing what is on disk would lag by a beat.
        settings: getMoviesSettings(),
      }),
    });
    data = await res.json();
  } catch (err) {
    if (seq === _previewSeq) _setPreviewMessage(`Preview failed: ${err}`);
    return;
  }
  // A late reply from a superseded request would redraw the wrong settings.
  if (seq !== _previewSeq) return;
  if (!res.ok) { _setPreviewMessage(data.error || "Preview unavailable."); return; }

  img.src = data.image;
  img.style.display = "";
  if (placeholder) placeholder.style.display = "none";

  if (channels) {
    // Say what the renderer RESOLVED, not what the rows above were set to: the
    // phase-off default and the metadata-detected preset both decide here, and
    // until now the only way to discover them was to render a movie.
    const parts = (data.channels || []).map(
      c => `${c.name} ${c.natural ? "natural" : c.colour}${c.paint === "cell" ? " (cells)" : ""}`);
    // This frame's raw counts, in the units the display range is typed in.
    // A channel painted per cell reports its cells' readings above the background
    // instead, the units its range is then set in, and the cells with none.
    const counts = (data.counts || []).map(c => (c.background
      ? `${c.name} cells, mean − ${c.background} background: 1% ${c.p1} · median `
        + `${c.median} · 99.9% ${c.p99_9}`
        + (c.unread ? ` (${c.unread} without a reading, grey)` : "")
      : `${c.name} counts: 1% ${c.p1} · median ${c.median} · 99.9% ${c.p99_9}`));
    channels.textContent = parts.length
      ? `Frame ${data.frame} · ${parts.join(" · ")}`
        + (counts.length ? `. ${counts.join("; ")}.` : "")
      : "";
    channels.style.display = parts.length ? "" : "none";
  }
  _drawRangeHistograms(data.ranges || []);
  if (notes) {
    notes.textContent = (data.notes || []).join(" ");
    notes.style.display = (data.notes || []).length ? "" : "none";
  }
}

// ── The experiment's readings under each channel row ─────────────
// The preview returns, per fluorescence channel with a range, the readings the
// movie's range is set against, across every position of the experiment: a
// histogram on a log axis (bar height the square root of the count, so the bright
// tail stays visible beside the dim bulk) with the min and max drawn as lines and
// the counts they map named. A fixed percentile cannot know which cells are off;
// this is how to see whether the cut lands between the dark bulk and the tail.

const HIST_W = 320, HIST_PLOT_H = 34, HIST_AXIS_H = 12, HIST_GRAB = 10;

// ── Dragging the range on the histogram ──────────────────────────
// The axis is log10 of the positive readings, edges[0] to edges[last]. A line's
// position is a count; in percentile mode the field holds the percentile of that
// count among the experiment's readings, read off the server's quantile table
// (`quantiles[i]` is the reading at i / (n - 1) * 100 %).

export function histAxis(r) {
  const edges = r.edges || [];
  const l0 = Math.log10(edges[0]), l1 = Math.log10(edges[edges.length - 1]);
  return { l0, span: l1 > l0 ? l1 - l0 : 1 };
}
export function countAtX(r, xv) {
  const { l0, span } = histAxis(r);
  return 10 ** (l0 + (Math.max(0, Math.min(HIST_W, xv)) / HIST_W) * span);
}
export function xAtCount(r, v) {
  const { l0, span } = histAxis(r);
  if (!(v > 0)) return 0;
  return Math.max(0, Math.min(HIST_W, ((Math.log10(v) - l0) / span) * HIST_W));
}
/** The percentile of `v` among the readings the quantile table `q` describes. */
export function percentileAtCount(q, v) {
  const n = q.length;
  if (n < 2) return NaN;
  if (v <= q[0]) return 0;
  if (v >= q[n - 1]) return 100;
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (q[mid] <= v) lo = mid; else hi = mid; }
  const frac = q[hi] > q[lo] ? (v - q[lo]) / (q[hi] - q[lo]) : 0;
  return ((lo + frac) / (n - 1)) * 100;
}
/** The reading at percentile `p` of the quantile table `q`. */
export function countAtPercentile(q, p) {
  const n = q.length;
  if (n < 2) return NaN;
  const pos = (Math.max(0, Math.min(100, p)) / 100) * (n - 1);
  const i = Math.min(n - 2, Math.floor(pos));
  return q[i] + (q[i + 1] - q[i]) * (pos - i);
}
const _round1 = v => Math.round(v * 10) / 10;

/** Make one channel's histogram editable: drag or click a line, arrow keys on a
 * focused line, a readout on hover. Edits the row's Range fields; the save and the
 * preview redraw follow on release (an `input` + `change` on the field), never
 * mid-drag, since a redraw replaces this histogram. */
function _wireRangeHistogram(box, r) {
  const svg = box.querySelector(".movies-hist-svg");
  const els = _channelEls(r.name);
  if (!svg || !els.displayMin || !els.displayMax || !(r.edges || []).length) return;
  const q = r.quantiles || [];
  const pct = r.unit === "percentile";
  if (pct && q.length < 2) return;  // nothing to read a percentile off
  const hover = box.querySelector(".movies-hist-hover");
  const ends = { min: r.min, max: r.max };   // counts
  const field = end => (end === "min" ? els.displayMin : els.displayMax);
  const svgX = evt => {
    const b = svg.getBoundingClientRect();
    return b.width ? ((evt.clientX - b.left) / b.width) * HIST_W : 0;
  };
  const place = (end, count) => {
    const xv = xAtCount(r, count);
    for (const el of svg.querySelectorAll(`[data-end="${end}"]`)) {
      if (el.classList.contains("movies-hist-mark")) { el.setAttribute("x1", xv); el.setAttribute("x2", xv); }
      else if (el.classList.contains("movies-hist-label")) {
        el.setAttribute("x", xv + (end === "min" ? -3 : 3));
        el.textContent = `${end} ${_fmtCount(count)}`;
      } else if (el.classList.contains("movies-hist-handle")) {
        el.setAttribute("x", xv - HIST_GRAB / 2);
        el.setAttribute("aria-valuenow", String(_round1(count)));
      }
    }
  };
  // Set one end to `count` (kept on its side of the other), mirrored into its field.
  const set = (end, count) => {
    const other = ends[end === "min" ? "max" : "min"];
    let value;
    if (pct) {
      let p = _round1(percentileAtCount(q, count));
      const op = percentileAtCount(q, other);
      if (Number.isFinite(op)) p = end === "min" ? Math.min(p, _round1(op) - 0.1) : Math.max(p, _round1(op) + 0.1);
      p = Math.max(0, Math.min(100, p));
      value = p; count = countAtPercentile(q, p);
    } else {
      if (typeof other === "number") count = end === "min" ? Math.min(count, other * 0.99) : Math.max(count, other * 1.01);
      value = count >= 10 ? Math.round(count) : Number(count.toPrecision(2));
      count = value;
    }
    ends[end] = count;
    field(end).value = String(value);
    place(end, count);
  };
  const commit = end => {
    const f = field(end);
    f.dispatchEvent(new Event("input", { bubbles: true }));
    f.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const nearer = xv => {
    const dMin = typeof ends.min === "number" ? Math.abs(xAtCount(r, ends.min) - xv) : Infinity;
    const dMax = typeof ends.max === "number" ? Math.abs(xAtCount(r, ends.max) - xv) : Infinity;
    return dMin <= dMax ? "min" : "max";
  };
  let dragging = null;
  svg.addEventListener("pointerdown", evt => {
    evt.preventDefault();
    const xv = svgX(evt);
    dragging = evt.target?.dataset?.end || nearer(xv);
    svg.setPointerCapture?.(evt.pointerId);
    set(dragging, countAtX(r, xv));
  });
  svg.addEventListener("pointermove", evt => {
    const xv = svgX(evt);
    const count = countAtX(r, xv);
    if (hover) {
      const below = q.length > 1 ? `, ${_round1(percentileAtCount(q, count))}% of readings below` : "";
      hover.textContent = `${_fmtCount(count)} counts${below}`;
    }
    if (dragging) set(dragging, count);
  });
  const release = () => { if (dragging) { const end = dragging; dragging = null; commit(end); } };
  svg.addEventListener("pointerup", release);
  svg.addEventListener("pointercancel", release);
  svg.addEventListener("pointerleave", () => { if (hover && !dragging) hover.textContent = ""; });
  for (const handle of svg.querySelectorAll(".movies-hist-handle")) {
    handle.addEventListener("keydown", evt => {
      if (evt.key !== "ArrowLeft" && evt.key !== "ArrowRight") return;
      evt.preventDefault();
      const end = handle.dataset.end;
      const dir = evt.key === "ArrowRight" ? 1 : -1;
      if (pct) {
        const p = percentileAtCount(q, ends[end]) + dir * (evt.shiftKey ? 1 : 0.1);
        set(end, countAtPercentile(q, p));
      } else {
        const xv = xAtCount(r, ends[end]) + dir * HIST_W * (evt.shiftKey ? 0.1 : 0.01);
        set(end, countAtX(r, xv));
      }
      commit(end);
    });
  }
}

function _fmtCount(v) {
  if (!Number.isFinite(v)) return "?";
  return Math.abs(v) >= 10 ? Math.round(v).toLocaleString("en-US") : String(Number(v.toPrecision(2)));
}

function _ordinal(p) {
  if (!Number.isInteger(p)) return `${p}th`;
  const t = p % 100, u = p % 10;
  return `${p}${t >= 11 && t <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[u] || "th")}`;
}

// The histogram of one channel's readings as an inline SVG, or "" with no
// positive reading. Pure, so a test can read it.
export function rangeHistogramSvg(r) {
  const edges = r.edges || [], bins = r.bins || [];
  if (edges.length < 2 || !bins.length) return "";
  const l0 = Math.log10(edges[0]), l1 = Math.log10(edges[edges.length - 1]);
  const span = l1 > l0 ? l1 - l0 : 1;
  const x = v => Math.max(0, Math.min(HIST_W, ((Math.log10(v) - l0) / span) * HIST_W));
  const peak = Math.max(1, ...bins);
  const H = HIST_PLOT_H + HIST_AXIS_H;
  // Every number goes in through Number() (one decimal), every word through
  // escapeText(): the readings come from the server, the channel name from a config.
  const n1 = v => Number(Number(v).toFixed(1));
  const parts = [];
  bins.forEach((count, i) => {
    if (!count) return;
    const x0 = x(edges[i]), x1 = x(edges[i + 1]);
    const h = Math.max(1, Math.sqrt(count / peak) * HIST_PLOT_H);
    parts.push(`<rect class="movies-hist-bar" x="${Number(n1(x0))}" y="${Number(n1(HIST_PLOT_H - h))}" `
      + `width="${Number(n1(Math.max(0.5, x1 - x0 - 0.5)))}" height="${Number(n1(h))}"></rect>`);
  });
  parts.push(`<line class="movies-hist-axis" x1="0" y1="${Number(HIST_PLOT_H)}" x2="${Number(HIST_W)}" y2="${Number(HIST_PLOT_H)}"></line>`);
  for (let k = Math.ceil(l0); k <= Math.floor(l1); k++) {
    const xv = x(10 ** k);
    const anchor = xv < 12 ? "start" : xv > HIST_W - 12 ? "end" : "middle";
    parts.push(`<text class="movies-hist-tick" x="${Number(n1(xv))}" y="${Number(H - 1)}" `
      + `text-anchor="${escapeText(anchor)}">${escapeText(_fmtCount(10 ** k))}</text>`);
  }
  for (const [end, v] of [["min", r.min], ["max", r.max]]) {
    if (typeof v !== "number" || !Number.isFinite(v)) continue;
    const xv = v > 0 ? x(v) : 0;
    const anchor = end === "min" ? "end" : "start";
    const dx = end === "min" ? -3 : 3;
    parts.push(`<line class="movies-hist-mark" data-end="${escapeText(end)}" x1="${Number(n1(xv))}" y1="0" x2="${Number(n1(xv))}" y2="${Number(HIST_PLOT_H)}"></line>`);
    parts.push(`<text class="movies-hist-label" data-end="${escapeText(end)}" x="${Number(n1(xv + dx))}" y="9" `
      + `text-anchor="${escapeText(anchor)}">${escapeText(end)} ${escapeText(_fmtCount(v))}</text>`);
    // A wide transparent grab area over the line, focusable for the arrow keys.
    parts.push(`<rect class="movies-hist-handle" data-end="${escapeText(end)}" x="${Number(n1(xv - HIST_GRAB / 2))}" y="0" `
      + `width="${Number(HIST_GRAB)}" height="${Number(HIST_PLOT_H)}" tabindex="0" role="slider" `
      + `aria-label="${escapeText(`${r.name} display ${end}`)}" aria-valuenow="${Number(n1(v))}"></rect>`);
  }
  const label = `${r.name}: the experiment's readings, log scale, with the display range marked`;
  // safe-html: `parts` holds only the fragments built above, each escaped or Number()ed.
  return `<svg class="movies-hist-svg" viewBox="0 0 ${Number(HIST_W)} ${Number(H)}" role="img" aria-label="${escapeText(label)}">${parts.join("")}</svg>`;
}

// One line under the histogram: what the readings are, and the counts the range maps.
export function rangeCaption(r) {
  const what = r.paint === "cell"
    ? `cell readings (mean − ${r.background} background)`
    : "pixels sampled (raw counts)";
  let text = `${r.name}: ${Number(r.readings || 0).toLocaleString("en-US")} ${what} over the experiment's positions`;
  if (r.nonpositive) text += `, ${Number(r.nonpositive).toLocaleString("en-US")} at or below 0 (off the log axis)`;
  if (r.unit === "percentile") {
    const [a, b] = r.percentiles || [];
    text += (typeof r.min === "number" && typeof r.max === "number")
      ? `. Range ${_fmtCount(r.min)} to ${_fmtCount(r.max)} counts: the ${_ordinal(a)} to ${_ordinal(b)} percentiles.`
      : `. The percentiles could not be resolved: ${r.reason || "no readings"}.`;
  } else if (typeof r.min === "number" && typeof r.max === "number") {
    text += `. Range ${_fmtCount(r.min)} to ${_fmtCount(r.max)} counts, as typed.`;
  }
  return text;
}

function _drawRangeHistograms(ranges) {
  const container = document.getElementById("moviesChannelRows");
  if (!container || !container.children) return;
  for (const old of [...container.children].filter(c => c.className === "movies-ch-hist")) old.remove();
  for (const r of ranges) {
    const row = [...container.children].find(
      c => c.className === "movies-ch-row" && c.dataset && c.dataset.channel === r.name);
    if (!row) continue;
    const box = document.createElement("div");
    box.className = "movies-ch-hist";
    box.dataset.channel = r.name;
    box.innerHTML = rangeHistogramSvg(r)
      + `<p class="field-help movies-hist-hover" aria-live="polite"></p>`
      + `<p class="field-help movies-hist-caption">${escapeText(rangeCaption(r))}</p>`;
    if (row.nextSibling) container.insertBefore(box, row.nextSibling);
    else container.appendChild(box);
    _wireRangeHistogram(box, r);
  }
}

function initMoviesPreview() {
  const { pos, field } = _previewEls();
  if (!field) return;
  if (pos) pos.addEventListener("change", () => requestMoviesPreview({ immediate: true }));
  const refresh = document.getElementById("moviesPreviewRefresh");
  // A failed or empty listing is asked again first, so the button the failure
  // message names does retry it.
  if (refresh) refresh.addEventListener("click", async () => {
    if (pos && !pos.value) await loadMoviesPreviewPositions(state.currentConfig);
    requestMoviesPreview({ immediate: true });
  });
  // Any edit in the Movies section redraws. The listener is on the SECTION, the
  // same delegation wireAutosave uses, so a control added later is covered too —
  // except the preview's own controls, which drive it themselves.
  const section = document.getElementById("section-movies");
  if (section) {
    const onEdit = (e) => {
      if (field.contains(e.target)) return;
      requestMoviesPreview();
    };
    section.addEventListener("input", onEdit);
    section.addEventListener("change", onEdit);
  }
  _setPreviewMessage("Pick a position to preview.");
}

export function initMovies() {
  // Debounced auto-save for any input/change in the movies settings section.
  wireAutosave("section-movies", "movies", "/api/movies/settings", getMoviesSettings,
    { onSaved: _showMoviesAdjusted });

  document.querySelectorAll(".movies-preset").forEach(btn =>
    btn.addEventListener("click", () => { applyMoviesPreset(btn.dataset.preset); _saveMovies(); }));
  document.getElementById("moviesUseSplitRanges").addEventListener("change", evt => {
    const frameRangeFields = document.getElementById("moviesFrameRangeFields");
    if (frameRangeFields) frameRangeFields.style.display = evt.target.checked ? "none" : "flex";
  });
  document.getElementById("moviesSource").addEventListener("change", async evt => {
    const sourceType = evt.target.value;
    _updateProcessingOptions(sourceType);
    _updateLifSectionVisibility(sourceType);
    if (sourceType === "lif") await _prefillLifFrameRange();
  });
  _wireLabelRowRemoval(
    document.getElementById("timelapseLabelsTable"), _saveMovies,
  );
  document.getElementById("addTimelapseLabel").onclick = () => {
    let tbody = document.querySelector("#timelapseLabelsTable tbody");
    if (!tbody) { renderTimelapseLabelsTable([[""," "]]); tbody = document.querySelector("#timelapseLabelsTable tbody"); if (!tbody) return; tbody.innerHTML = ""; }
    tbody.appendChild(_splitRow("", ""));
  };
  document.getElementById("moviesLayout")?.addEventListener("change", evt => {
    _updateMultipanelVisibility(evt.target.value);
    if (evt.target.value === "multipanel") {
      const rows = parseInt(document.getElementById("multipanelRows")?.value || "2", 10);
      const cols = parseInt(document.getElementById("multipanelCols")?.value || "2", 10);
      renderMultipanelGrid(rows, cols, state.currentConfig, null);
    }
  });
  document.getElementById("buildMultipanelGrid")?.addEventListener("click", () => {
    const rows = parseInt(document.getElementById("multipanelRows")?.value || "2", 10);
    const cols = parseInt(document.getElementById("multipanelCols")?.value || "2", 10);
    const existing = collectMultipanelAssignments();
    renderMultipanelGrid(rows, cols, state.currentConfig, existing);
    _saveMovies();
  });
  document.getElementById("testMovies").onclick = async () => { await startMoviesRun(true); };
  document.getElementById("runMovies").onclick = async () => { await startMoviesRun(false); };
  initMoviesPreview();
}
