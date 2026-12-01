/* tracking-datasets.js — the Position → Channel → Split cascade over tracking
 * datasets, shared by the Tracking Viewer and the Lineage Cladogram.
 *
 * Each view had its own copy, and they drifted: the stale-dataset fix
 * (Scan must WALK the tree, not return the cached walk) reached the
 * viewer's copy and not the cladogram's, so the cladogram's Reload answered
 * from the cache for the life of the server. One copy, so the next fix reaches both
 *. Selection STATE stays per view: each view owns its datasets and
 * decides what a resolved dataset means through `onResolve`.
 */

import { $, api, fillSelect } from './utils.js';

// Channels in the order the position's overlay draws them (its cell-type order,
// the prototroph first — any fluorophores), the overlay after
// them, anything else by name.
function channelRank(datasets, base) {
  if (base.includes("+")) return 100;
  for (const d of datasets) {
    const i = d.is_composite && d.channels ? d.channels.indexOf(base) : -1;
    if (i >= 0) return i;
  }
  return 50;
}

/** Fetch the tracking datasets, re-walking the tree.
 *
 * Every caller is a boot or an explicit Scan/Reload, which is exactly when a
 * cached walk is wrong; the per-frame endpoints keep the server cache. */
export async function scanTrackingDatasets() {
  const res = await api("/api/tracking/state?rescan=1");
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Failed to scan.");
  return data;
}

function unique(values) { return [...new Set(values)]; }

/** The cascade over three selects, by element id.
 *
 * `getDatasets()` returns the view's current list; `onResolve(ds)` receives the
 * dataset the three selects name, or null when none does. `preferred` (a
 * dataset) restores a selection level by level where it still exists. */
export function datasetCascade(ids, getDatasets, onResolve) {
  function resolve() {
    const pos = $(ids.pos).value;
    const ch = $(ids.channel).value;
    const sp = $(ids.split).value;
    onResolve(getDatasets().find(
      d => d.pos === pos && d.channel_base === ch && (d.split || "") === sp
    ) || null);
  }

  function updateSplits(preferred) {
    const pos = $(ids.pos).value;
    const ch = $(ids.channel).value;
    const splits = unique(
      getDatasets().filter(d => d.pos === pos && d.channel_base === ch).map(d => d.split || "")
    ).sort();
    const sel = $(ids.split);
    fillSelect(sel, splits, v => v || "—");
    sel.disabled = splits.length <= 1 && splits[0] === "";
    if (preferred && splits.includes(preferred.split || "")) sel.value = preferred.split || "";
    resolve();
  }

  function updateChannels(preferred) {
    const pos = $(ids.pos).value;
    const here = getDatasets().filter(d => d.pos === pos);
    const channels = unique(here.map(d => d.channel_base))
      .sort((a, b) => channelRank(here, a) - channelRank(here, b) || a.localeCompare(b));
    fillSelect($(ids.channel), channels);
    if (preferred && channels.includes(preferred.channel_base)) $(ids.channel).value = preferred.channel_base;
    updateSplits(preferred);
  }

  function build(preferred) {
    const positions = unique(getDatasets().map(d => d.pos)).sort();
    fillSelect($(ids.pos), positions);
    if (preferred && positions.includes(preferred.pos)) $(ids.pos).value = preferred.pos;
    updateChannels(preferred);
  }

  function clear() {
    [ids.pos, ids.channel, ids.split].forEach(id => { $(id).replaceChildren(); });
  }

  return { build, updateChannels, updateSplits, resolve, clear };
}
