# Example dataset

A small microfluidics timelapse for trying FriendChip end to end: one chamber of a two-strain
co-culture, cut from a real experiment. It ships with a **complete** config, and the pipeline runs on
it with no setup step.

| File | Format | Scene (position) | Channels | Frames | Frame size | Size |
|---|---|---|---|---|---|---|
| `Example_Coculture_FriendChip.nd2` | Nikon ND2 | 1 (`XYPos:0`) | 3 (PH, FITC, mCherry) | 27, every 5 min (~2.2 h) | 1024×1024, 0.129617 µm/px | ~170 MB |

Committed beside this README:

- **`friendchip_config.json`**: the experiment's config, with every setting at its default but these:
  - the position (`Pos01`) and its crop and stabilisation rectangles;
  - the channel names (`FITC` → `Green`, `mCherry` → `Red`) and the selected channels (`Phase`,
    `Green`, `Red`);
  - the file's own pixel size (0.129617 µm/px, where the default is 0.13);
  - the export's contrast stretch (`acquisition.contrast_adjustment` on).
- **`Metadata.txt`**: the sample sheet, one row for the one position:

  ```
  Position;Species;Culture;Channel;Replicate
  01;Strain A + Strain B;Type A + Type B;Green + Red;1
  ```

A value packed with `" + "` is split per channel, in the order the `Channel` column names them:
Strain A / Type A is the `Green` channel, Strain B / Type B the `Red` one. See
[Experiment Factors](https://github.com/cxen/FriendChip/wiki/Experiment-Factors) for the full sheet
format.

The sheet does not say which strain depends on which. The growth analyses therefore write the
whole-chamber scope and the `interface_both_<R>um` scopes (both strains near their partner), but not
the default `interface_<R>um` scope, which needs those roles.

`mCherry` stays once in the config, as `raw` in `acquisition.channel_names`: it is the ND2's own name
for that channel. The exported channel and its folders are `Red`. Some setting names
(`segmentation.derive_gfp_from_phase`, …) also carry fluorophore words.

## Why this config is committed

`friendchip configure` creates every other experiment's config, and `friendchip_config.json` is
gitignored everywhere else. This one is committed because segmentation needs the crop
and stabilisation rectangles, which no command can derive from the file.

Its `source_directory` is `"."`. A relative `source_directory` is relative to the config **file**,
not to where you run a command, and the config works in any clone or copy of `examples/`. FriendChip
keeps the `"."` when it saves the config.

## Getting the data

The `.nd2` (~170 MB) is **not in git**. It is an asset of the `v1.0.0` GitHub release, and later
releases keep pointing at it. With this config, sheet and README it is also a citable dataset on
Zenodo: https://doi.org/10.5281/zenodo.22143075.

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

## Quickstart

The config is ready: skip `configure`. Copy the three demo files to a directory **outside the
checkout** and run the stages there, with the `pixi run` lines typed in the repository root. Every
output (`Tiff/`, `Segmentation_masks/`, `Tracking/`, `Growth_rates_analysis/`, …) lands beside the
copied dataset.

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

`reanalyse` runs every analysis downstream of `lineage` in dependency order. The main README's
[What it measures](../README.md#what-it-measures) links each analysis to its page.

To look at the settings or the rectangles, open the webapp on the copy:
`pixi run -e bioio friendchip configure --source-dir "$DEMO"`. It keeps the rectangles and the `"."`.
`configure --init-only` refuses there: it only creates a new config.

**Why a copy.** Every save stamps `last_updated` and the FriendChip version into the config
(`[INV-01]`), and the stages save theirs. A run on `examples/` itself therefore changes the tracked
`friendchip_config.json`; `git checkout examples/friendchip_config.json` restores it.
