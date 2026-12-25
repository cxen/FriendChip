# Command: `study`

A **study** is the set of experiments that belong together: the same strain pair, whichever microscope
each date was imaged on. Raw data is often filed per instrument (`<share>/<instrument>/<pair>/<date>/`),
and a command that walks one directory tree then finds only part of a pair. A study joins the trees with
a **registry**, a file that lists where the experiments are.

## When to use it

- The dates of one strain pair are filed under more than one instrument, and you want the
  cross-experiment outputs to see them all. `aggregate` and `growth-database` both build from a study.
- You want a list of which experiments belong together, with a written reason for each one left out.
- You want to know whether a study's aggregate or database still matches what is on disk.

## Do this

1. Dry-run `study sync` over the instrument directories, read its report, then run it with `--apply` to
   write one registry per pair.
2. Add an exclusion, with its reason, for any date that does not belong (*The registry* below).
3. Build the outputs with `aggregate --study` and `growth-database --study`.
4. Run `study status` before you read an output.

```bash
# one study per pair, from both microscope trees — dry run first
pixi run -e bioio friendchip study sync \
    --studies-root "<share>/Studies" \
    --instruments "<share>/scope*"
pixi run -e bioio friendchip study sync --studies-root … --instruments … --apply

# build the outputs from a study
pixi run -e bioio friendchip aggregate       --study "<share>/Studies/StrainA+StrainB"
pixi run -e bioio friendchip growth-database --study "<share>/Studies/StrainA+StrainB"

# are they still built from what is on disk?
pixi run -e bioio friendchip study status "<share>/Studies/StrainA+StrainB"
```

Runs in **`bioio`**.

## How to judge

- **`study status`** gives each output one verdict: `CURRENT`, `STALE`, `UNREGISTERED` or `ABSENT`
  (*`study status`* below). Rebuild a `STALE` or `UNREGISTERED` output with `--study`. The command exits 1
  when any output has one of those two verdicts. `CURRENT` does not cover every column of the aggregate.
- **`members bind DIFFERENT grouping factors`** from `study sync`: `aggregate` will refuse the study.
  Exclude one side with a reason, or split the study (*When one pair folder holds two grouping axes*
  below).
- **`source could not be listed`** with `NOTHING WRITTEN`, exit 1: a share did not answer, and `--apply`
  wrote no registry. Run the sync again once the share is readable.
- **`study sync` exits 1 and finds no pair**: check the paths given to `--instruments`.

## Next step

Build and read the outputs: [[Command aggregate]], [[Command growth-database]]. How the grouping factor is
chosen: [[Experiment Factors]].

## Reference

### The registry: `friendchip_study.json`

```json
{
  "study_schema": 1,
  "name": "StrainA+StrainB",
  "include": [
    "<share>/scope1/StrainA+StrainB/*",
    "<share>/scope2/StrainA+StrainB/*"
  ],
  "exclude": {
    "<share>/…/StrainA+StrainB/20250103": "timelapse break at frame 232"
  },
  "notes": ""
}
```

| Key | What it holds |
|---|---|
| `include` | Globs. A new date under one of them is a member as soon as its directory exists, with no edit and no new sync. |
| `exclude` | A map of path to reason. A glob is allowed as a path. These are the only lines you write by hand. |
| `notes` | Free text. |
| `members_at_last_sync`, `last_synced` | What the last sync saw. The next sync compares against them to say what is new. |

### What counts as a member

A directory reached through `include`, and not excluded, is a member when both hold:

- its name does not start with `_` or `.` (those names mark archives and scratch copies);
- it holds a `friendchip_config.json`, a `Metadata.txt` or a raw `.lif`/`.nd2` file.

`study status`, `aggregate --study` and `growth-database --study` all apply this rule. A build logs each
directory it skips, as `Skipped by name …` or `Skipped as no experiment …`, and lists it with its reason
under `study_skipped` in its result.

A directory you name yourself beside `--study` (`--roots`, `--registry`) is read whatever its name or
contents. A build without `--study` does not apply the rule.

### `study sync`

| Flag | Required | What it does |
|---|---|---|
| `--studies-root <dir>` | **yes** | The directory that holds the study directories, one per pair. Created if absent. |
| `--instruments <glob…>` | **yes** | Instrument directories (`<share>/<instrument>`), whose children are pair folders and grandchildren are dates. Globs are allowed. Give several after one flag, or repeat the flag to add to the list. |
| `--apply` | no | Write the registries. Without it the command is a **dry run** that prints the same report. |

For each pair it finds, sync creates `<studies-root>/<pair>/` with a registry holding one `include` glob per
instrument. It then reports what changed since the last sync:

| Line | Meaning |
|---|---|
| `+ <pair>: new study`, `~ <pair>: updated`, `<pair>: unchanged` | What sync did with the registry. |
| `include  <glob>` | A new instrument for a known pair. |
| `member + <dir>` | A date that appeared since the last sync. |
| `member VANISHED since last sync (kept in registry)` | A date that is gone from the share. Find out why. |
| `member now EXCLUDED (<reason>)` | A date still on the share that the registry now excludes. Reported once. |
| `corpus study: include + <glob>` | The study at `<studies-root>` itself, if there is one, did not reach this pair. The glob joins its `include`: rebuild its database ([[Command growth-database]] → *One database for every study*). |
| `members bind DIFFERENT grouping factors` | The dates were analysed with different `analysis.factors.group_by` factors, such as a drug dose and a medium. |
| `<study>: no pair directory on any instrument — reconciled from its own registry` | Sync reached this study only through its existing registry. |

**A sync never removes anything from a registry.** Exclusions and notes survive every sync.

A study reached only from its own registry, such as one whose last date has disappeared or a hand-made
`<pair>-Species`, is still checked. Its `include` does not grow, and its exclusions and notes are untouched.

#### When a share does not answer

An instrument or pair directory that cannot be listed (an unmounted share, a stale handle) is named as
`source could not be listed: <root>`. Sync then cannot tell a missing date from an unreachable one:

- A missing member reads `member NOT FOUND, and a source could not be read, so this is unconfirmed`.
- Sync **leaves `members_at_last_sync` untouched**, as the record to compare with once the share is back.
- `--apply` writes no registry, for any pair. It says `NOTHING WRITTEN` in place of `applied` and exits 1.
  The `new study` and `include` lines it prints are what a complete sync will write.
- A dry run still exits 0 when it found at least one pair.

### `study status`

Lists every member with its date, microscope, grouping factor and state (`analysed`, `not analysed` or
`EXCLUDED — <reason>`). It then gives each output a verdict:

| Verdict | Meaning |
|---|---|
| `CURRENT` | The inputs of every recorded member are what the output was built from, and every analysed member is in it. |
| `STALE` | The members that differ follow, each with one of the reasons below. Rebuild the output. |
| `UNREGISTERED` | No manifest records what this file was built from: it was assembled by hand or built without `--study`. It cannot be judged. Rebuild it with `--study`. |
| `ABSENT` | Not built yet. |

| Reason for `STALE` | What happened |
|---|---|
| `content changed` | A file the output read has changed, or the member was re-tracked (below). |
| `parameters changed` | The analysis settings have changed. |
| `ingest settings changed` | `analysis.factors.dose_splits` has changed. Databases only. |
| `recorded but no longer analysed` | Still a member, but its `whole_chamber/growth_data.csv` is gone. |
| `recorded but no longer a member` | Dropped from the registry, or excluded. |
| `analysed member not in the output` | Analysed since the build, or left out of it. |

A member with no `growth_data.csv` yet is listed and counted at the end. It does not make an output stale.

The command exits 1 on any `STALE` or `UNREGISTERED` line, including the line for the statistics, and when the
directory holds no study. A script can use it as a check.

#### What is compared for the aggregate

`status` compares the contents of these files, for each member:

- the growth table of every scope, and the record of scopes (`growth_scopes.json`);
- `factors.csv`, `factors.json` and `cm_concentrations.csv`;
- `whole_chamber/time_analysis/[<split>/]all_positions_*.csv`, for the splits the config declares;
- `Tiff/_frame_times.json`;
- the `data_quality` verdict, which fills `dq_trustworthy`.

It also compares the analysis settings: the config sections `growth_analysis`, `growth_time_analysis`,
`growth_radius_analysis`, `growth_depth_analysis`, `chamber`, `growth_significance`,
`single_cell_analysis`, `interaction_model` and `lineage_selection`, with `splits.split_ranges`,
`analysis.factors.group_by` and `analysis.factors.dose`.

For the database, see [[Command growth-database]] → *What makes a database stale*.

#### What `CURRENT` does not cover

The aggregate also takes columns from settings that `status` does not compare. After changing one of these,
rebuild the aggregate yourself, because it still reads `CURRENT`:

| Setting or file | Column |
|---|---|
| `analysis.factors.dose_splits` | `dose_split` |
| `general.experiment_type`, or the sample sheet `Metadata.txt` | `expt_config`, when no stage sets its own |
| `general.experiment_group`, or the sample sheet's culture composition | `experiment_group` |
| `Growth_rates_analysis/cell_identity.json`, or the sample sheet without it | the `identity_*` columns |
| `experiment.microscope` | `microscope` |
| `Growth_rates_analysis/figure_colours.json`, or the config's Movies colours without it | `figure_colours` |

A database does compare the first and the fourth.

#### A member re-tracked since its analysis

A member whose lineage tables were rebuilt after its growth tables were pooled reads `content changed`, and
a warning names the member, the rebuilt table and the cure.

1. Re-run `growth_analysis` there **before** rebuilding the output. A build leaves the member out until then
   ([[Command aggregate]] → *A member re-tracked since its growth analysis is left out*), and the output
   reads `STALE` with `analysed member not in the output`.
2. Re-run `growth_time_analysis` too. Without it the member loses only its time course, and still reads
   `content changed`.

#### The lines for `growth_significance_multi` and `growth_model`

Each appears once the study holds any of its command's files: `growth-significance-multi` for the statistics,
`growth-model --base-dir <study>` for the dose fits. Each is compared with the aggregate, not with the members,
one growth metric at a time. A fit's second, biomass-weighted table counts as its metric's:

| Verdict | Meaning |
|---|---|
| `CURRENT` | Made from the `unified_growth_data.csv` now in the study. Read the aggregate's own line too: it may itself be `STALE`. |
| `STALE` | The metrics follow, `made from another aggregate than the one here` or with `no record of the aggregate it was made from`. Re-run the command the line names. |
| `UNREGISTERED` | No manifest records which aggregate any of it came from. Re-run it. |

#### The manifest: `_study_manifest.json`

A build with `--study` writes `_study_manifest.json` beside the registry. Per member it records the SHA-256
of the files read and of the settings (`params_sha256`, and for a database `ingest_params_sha256`). Copying a
file does not change its hash, whatever its date says.

Every recorded output is checked, whatever its name, including `--out <study>/custom.duckdb`. An output
written outside the study (`--out /elsewhere/growth_database.duckdb`) does not vouch for a file of the same
name inside it: that file reads `UNREGISTERED`, and the line names the path that was recorded. A study directory
can be copied to another computer, because paths inside it are recorded relative to it.

### The `microscope` column

The aggregate, the database's `experiments` table and its growth views carry `microscope`. It comes from the
first of these that gives an answer:

1. `experiment.microscope` in the experiment's config, which `configure --template` fills from the path;
2. a `Microscope <name>` folder in the path;
3. the maker of the raw file: `.lif` is Leica, `.nd2` is Nikon.

Otherwise it is blank. `growth-significance-multi` keeps the column in its table of replicates and adds no
ANOVA term for it: a date is imaged on one instrument, and the ANOVA already blocks on the date.

### When one pair folder holds two grouping axes

Sync makes one study per pair *folder*. If the experiments in it were grouped by different
`analysis.factors.group_by` factors, `aggregate` refuses the study, because one table cannot hold two axes:

```
StrainA+StrainB: members bind DIFFERENT grouping factors (Medium: 3; Species: 2)
  — `aggregate` will refuse them; exclude one side with a reason, or split the study
```

**Exclude one side** if you do not need it. **Split the study** if you need both:

1. Create one study directory per arm (such as `<pair>-Species` and `<pair>-Medium`). List the member
   directories in its `include` **as exact paths**, because a glob cannot separate two arms in one folder.
2. Keep the parent study and **exclude every member** from it, with the arm it went to as the reason.
   Do not delete the directory or shorten its `include`: the next sync recreates both.
3. Run `study sync --apply` once. It reports each excluded member as `member now EXCLUDED (<reason>)`.

A new experiment dropped into the pair folder then joins the parent study, where `study status` shows it
without an exclusion. File it into an arm.

### What a study does not do

- It does not move data. Raw files, configs and analyses stay where they are, and their paths and
  `experiment_id` do not change.
- It does not rebuild an output. Run `aggregate --study` or `growth-database --study` yourself, or let
  `batch … --study-sync <studies-root>` run them for the studies a batch touched ([[Command batch]]).
- It does not judge experiments. Put a date with a timelapse break in `exclude`, with the reason.

## Edge cases

| What was written by an older FriendChip version | What you see |
|---|---|
| A manifest with no output path | It is matched to the output by name, in the study directory. |
| A database entry with no `ingest_params_sha256` | Every member reads `ingest settings changed` once. Rebuild the database. |
| `growth_significance_multi` results with no record of their aggregate | `UNREGISTERED`. Re-run the command. |
| A study's `growth_model` fits from before `study status` checked them | `UNREGISTERED`, and `study status` exits 1. Re-run `friendchip growth-model --base-dir <study>`. |
| A `growth_data.csv` directly under `Growth_rates_analysis/` | It is not read and not compared. Re-analyse the experiment. |
