# Example dataset

A small, self-contained microfluidics timelapse for trying FriendChip end to end
and as a test fixture: one chamber of a two-strain co-culture, cut from a real
experiment. It ships with a **complete** config, so the pipeline runs on it with no
setup step.

| File | Format | Scene (position) | Channels | Frames | Frame size | Size |
|---|---|---|---|---|---|---|
| `Example_Coculture_FriendChip.nd2` | Nikon ND2 | 1 (`XYPos:0`) | 3 (PH, FITC, mCherry) | 27, every 5 min (~2.2 h) | 1024×1024, 0.129617 µm/px | ~170 MB |

Committed beside this README:

- **`friendchip_config.json`** — the experiment's config, complete: the position and
  frame range, the channel names (`FITC` → `Green`, `mCherry` → `Red`), the
  selected channels (`Phase`, `Green`, `Red`), the crop and stabilisation
  rectangles for `Pos01`, the file's own pixel size (0.129617 µm/px, where the
  default is 0.13), the export's contrast stretch (`acquisition.contrast_adjustment`
  on), and every other setting at its default.
- **`Metadata.txt`** — the sample sheet, one row for the one position:

  ```
  Position;Species;Culture;Channel;Replicate
  01;Strain A + Strain B;Type A + Type B;Green + Red;1
  ```

  A value packed with `" + "` is split per channel, in the order the `Channel`
  column names them: Strain A / Type A is the `Green` channel, Strain B / Type B
  the `Red` one. The words are neutral on purpose — the demo shows the tool, not
  the lab's experiment — so the sheet declares no cell-type roles (which strain
  depends on which), and the growth analyses write the whole-chamber scope and the
  `interface_both_<R>um` scopes (both strains near their partner) but not the
  default `interface_<R>um` scope, which needs those roles. See
  [Experiment Factors](https://github.com/cxen/FriendChip/wiki/Experiment-Factors)
  for the full sheet format.

The config still holds `mCherry` once, in `acquisition.channel_names`: it is the
ND2's own name for that channel (the `raw` key bio2tiff matches), so it cannot be
renamed there; the exported channel and its folders are `Red`. Some of
FriendChip's own setting names (`segmentation.derive_gfp_from_phase`, …) also
still carry fluorophore words.

## Why this config is committed

Every other experiment's config is created by `friendchip configure`, and
`friendchip_config.json` stays gitignored repo-wide. This one is the exception because the crop and stabilisation rectangles are eyeball facts that
no command can derive from the file, and segmentation needs them.

It can be committed because its `source_directory` is `"."`: a relative
`source_directory` in a config file names a directory relative to **that file**,
not to wherever you run a command from. So the config means "this directory" in
any clone, and the [INV-02] guard (a config lives at
`<source_directory>/friendchip_config.json`) holds wherever `examples/` is.
FriendChip keeps the `"."` when it saves the config, so a copy of `examples/`
works too, before or after a run.

## Getting the data

The `.nd2` is **not committed to git** — at ~170 MB it would bloat every clone,
and it isn't needed to install the package. It is published as an asset on a
GitHub release (`v1.0.0`), and with this config, sheet and README as a citable
dataset on Zenodo: https://doi.org/10.5281/zenodo.22143075.

Download it into this directory with the GitHub CLI:

```bash
gh release download v1.0.0 -R cxen/FriendChip \
  -p 'Example_Coculture_FriendChip.nd2' -D examples/
```

or with curl:

```bash
curl -L -o examples/Example_Coculture_FriendChip.nd2 \
  https://github.com/cxen/FriendChip/releases/download/v1.0.0/Example_Coculture_FriendChip.nd2
```

The file is an asset of the `v1.0.0` release; later releases keep pointing at it.

## Quickstart

The config is ready, so there is no `configure` step. Copy the three demo files
to a working directory **outside the checkout** and run the stages there, each in
its own environment (the `pixi run` lines from the repository root). Every output
(`Tiff/`, `Segmentation_masks/`, `Tracking/`, `Growth_rates_analysis/`, …) lands
beside the copied dataset, never in the repository.

```bash
DEMO=~/friendchip-demo                  # any directory outside the checkout
mkdir -p "$DEMO"
cp examples/Example_Coculture_FriendChip.nd2 examples/Metadata.txt \
   examples/friendchip_config.json "$DEMO"/
CFG=$DEMO/friendchip_config.json
pixi run -e bioio     friendchip bio2tiff     --config $CFG
pixi run -e omnipose  friendchip segmentation --config $CFG
pixi run -e tracking  friendchip tracking     --config $CFG
pixi run -e tracking  friendchip lineage      --config $CFG
pixi run -e bioio     friendchip reanalyse    --config $CFG --skip-movies
pixi run -e bioio     friendchip status       --config $CFG
```

`reanalyse` runs every analysis downstream of `lineage` in dependency order; see
the main README's *Quick start* for what each stage writes.

To look at the settings or the rectangles, open the webapp on the copy:
`pixi run -e bioio friendchip configure --source-dir "$DEMO"`. It keeps the
rectangles and the `"."`. (`configure --init-only` refuses there, by design: it
only ever creates a NEW config.)

**Why a copy.** Every save of a config stamps `last_updated` and the FriendChip
version into it (`[INV-01]`), and the stages save theirs, so a run on
`examples/` itself rewrites the tracked `friendchip_config.json` and the checkout
shows it as modified. The copy takes those stamps instead. If you did run in
place, `git checkout examples/friendchip_config.json` restores the shipped file.
