# Command: `study`

A **study** is the set of experiments that belong together — the same strain pair, whatever
microscope each date was imaged on. A lab share often files raw data per instrument
(`<share>/<instrument>/<pair>/<date>/`), which is the right archive layout and the wrong analysis
one: every cross-experiment reader that walks one tree (`aggregate`, `growth-significance-multi`,
the unified explorer) reaches half a pair. If the share refuses symlinks, a link farm cannot
join the trees. A study joins them with a **registry**.

## When to use it

- The dates of one strain pair are filed under more than one instrument's tree, and the
  cross-experiment outputs must see them all: `aggregate` and `growth-database` build from a
  study.
- To list which experiments belong together, with a written reason for each one left out.
- To check whether a study's aggregate or database is still built from what is on disk.

## Do this

1. Dry-run `study sync` over the instrument roots, read its report, then run it with
   `--apply` to write one registry per pair.
2. Add an exclusion, with its reason, for any date that does not belong (*The registry* below).
3. Build the outputs from the study with `aggregate --study` and `growth-database --study`.
4. Run `study status` before reading an output.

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

- **`study status`** gives each output one verdict: `CURRENT` (built from what is on disk),
  `STALE` (followed by the members and why: rebuild it), `UNREGISTERED` (no manifest says what it
  was built from, so it cannot be judged: rebuild it via `--study`) or `ABSENT` (not built yet).
  It exits 1 on any `STALE` or `UNREGISTERED` output. `CURRENT` does not cover every column the
  aggregate stamps (*`study status`* below).
- **`members bind DIFFERENT grouping factors`** from `study sync`: `aggregate` will refuse the
  study. Exclude one side with a reason, or split the study (*When one pair folder holds two
  grouping axes* below).
- **`source could not be listed`** and `NOTHING WRITTEN`, exit 1: a share did not answer, so
  `--apply` wrote no registry. Run the sync again once the share is readable.

## Next step

Build and read the outputs: [[Command aggregate]], [[Command growth-database]]; how the grouping
axis is bound: [[Experiment Factors]].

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

- **`include` holds globs, not paths.** A new date on either microscope is a member the moment
  its directory exists — no edit, no re-sync. The only hand-written lines are exclusions.
- **`exclude` is a map of path → reason.** The reason is the point: it is what stops the
  question "why is 20250103 not in the aggregate?" being answered from memory. A glob is allowed
  as a key.
- A directory counts as an experiment when it holds a `friendchip_config.json`, a
  `Metadata.txt`, or a raw `.lif`/`.nd2`. Names starting with `_` or `.` are archive/scratch by
  the share's convention and are skipped.
- **The study builds apply the same rule.** `aggregate --study` and `growth-database --study`
  read only the directories reached through the study's include globs that `study status` calls
  members, so a build and `study status` agree on who is a member. They skip a directory whose
  name starts with `_` or `.` (`Skipped by name …` in the run log), so an `_old` copy under an
  include glob is not built into the output, and a directory that holds a growth table but no
  `friendchip_config.json`, `Metadata.txt` or raw file (`Skipped as no experiment …`). Both
  commands also list every skipped directory with its reason under `study_skipped` in their
  result. A directory you name yourself beside `--study` (`--roots`, `--registry`) is read
  whatever its name or contents, and a build without `--study` (`--base-dir`, `--roots`) applies
  neither rule.
- `members_at_last_sync` and `last_synced` are what the last sync **saw**, kept only so the next
  sync can say what is new. Nothing reads them to decide work.

### `study sync`

| Flag | Required | What it does |
|---|---|---|
| `--studies-root <dir>` | **yes** | Where study directories live (one per pair). Created if absent. |
| `--instruments <glob…>` | **yes** | Instrument roots (`<share>/<instrument>`) whose children are pair folders and grandchildren are dates. Globs allowed. Give several roots after one flag (`--instruments "<share>/scope1" "<share>/scope2"`) or repeat the flag: a repeated `--instruments` adds to the list. |
| `--apply` | no | Write the registries. Without it the command is a **dry run** that prints the same report. |

For every pair found under any instrument root it creates `<studies-root>/<pair>/` with a
registry whose `include` has one glob per instrument, then reports the delta against the last
sync:

- `+ <pair>: new study` / `~ <pair>: updated` / `  <pair>: unchanged`
- `include  <glob>` — a new instrument for a known pair
- `member + <dir>` — a date that appeared since the last sync
- `member VANISHED since last sync (kept in registry)` — a date that disappeared from the share.
  **A sync never removes anything from a registry**: a directory that vanished is a question for a
  person, not a line to drop. Exclusions and notes survive every sync.
- `member now EXCLUDED (<reason>)` — a date still on the share that the registry now excludes.
  Reported once, on the first sync after the exclusion; never worded as a disappearance.
- `corpus study: include + <glob>` — the study at `<studies-root>` itself, if there is one, did not reach this pair's experiments, so the glob joins its `include`. Its exclusions and notes stay yours; rebuild its warehouse afterwards.
- `members bind DIFFERENT grouping factors` — the pair's dates were analysed with different
  `analysis.factors.group_by` bindings (a drug dose on one, a medium on another). `aggregate`
  refuses such a set, so sync says so first; exclude one side with a reason, or split the study.

**The scope is discovery *plus* the registries already under the root.** Discovery returns a pair
only when at least one of its experiments is currently visible, so a pair whose **last** date has
disappeared is reached through its existing registry instead — it does not drop out of the sync
while its siblings report success. A study reached only from its own registry is *reconciled*, never re-derived — its
`include` does not grow, and its exclusions and notes are untouched, which is what keeps a
hand-narrowed arm like `<pair>-Species` from being widened back. Each one is named
in the report as `<study>: no pair directory on any instrument — reconciled from its own registry`.

**An absence is only reported as one when it can be confirmed.** If an instrument root (or a
pair directory under one) cannot be listed (an unmounted share, a stale handle), sync says
`source could not be listed: <root>`, downgrades every vanished-member line to
`member NOT FOUND, and a source could not be read, so this is unconfirmed`, and **leaves
`members_at_last_sync` untouched**. That snapshot is the only record those members were ever
there, so advancing it past a share that never answered would destroy the evidence and leave the
next sync — run once the share is back — with nothing to compare against.

**With one source unreadable, `--apply` writes no registry at all**, for every pair, not only the
one on that root: no new study, no new `include` glob (a pair's or the corpus study's), and neither
`members_at_last_sync` nor `last_synced` moves. The run then reports like a dry run — its
`+ <pair>: new study`, `include` and `created` lines are what a complete sync will write — and
says `NOTHING WRITTEN` where it would say `applied`, and **exits 1**, so a script can tell that
no registry was written (a dry run of the same share still exits 0). Re-run the sync when the root
is readable: it writes them then.

### `study status`

Lists every member (date, microscope, bound axis, `analysed` / `not analysed` /
`EXCLUDED — <reason>`) and then, for each output the study can hold, a verdict:

| Verdict | Meaning |
|---|---|
| `CURRENT` | every recorded member's inputs hash to what the output was built from, and no analysed member is unrecorded |
| `STALE` | followed by the members and why: `content changed`, `parameters changed`, `ingest settings changed` (a database only), `recorded but no longer analysed` (still a member, its `whole_chamber/growth_data.csv` gone), `recorded but no longer a member` (dropped from the registry or excluded), `analysed member not in the output` |
| `UNREGISTERED` | the output exists but no manifest records what it was built from (a hand-assembled CSV, or one built without `--study`). This is **not** "current" — it is "cannot judge", stated. Rebuild via `--study`. |
| `ABSENT` | not built yet |

What "inputs" means for `unified_growth_data.csv`: each member's growth tables (every scope), `factors.csv`/`factors.json`, `cm_concentrations.csv`, the scope record, the whole chamber's growth-over-time tables (`whole_chamber/time_analysis/[<split>/]all_positions_*.csv` of the splits the member's config declares, which `unified_growth_time.parquet` is built from; an earlier run's folder of an undeclared split is not an input), `Tiff/_frame_times.json`, and the data_quality verdict, which the aggregate copies into `dq_trustworthy` — so a re-judged experiment makes the CSV `STALE`, as it does the database. A root `Growth_rates_analysis/growth_data.csv` an older FriendChip left is not read, so it is no input either.

**`CURRENT` covers those files and the hashed config (below), nothing else.** The aggregate also
stamps columns from inputs neither hash reads. Changing one of these alters the CSV on its next
build but leaves `status` saying `CURRENT`, so rebuild by hand after (the database's own
fingerprint does watch the first and the identity record: see below):

- `analysis.factors.dose_splits` (the `dose_split` column);
- `general.experiment_type` or the sample sheet (`Metadata.txt`), the `expt_config` column's
  fallbacks (a stage's own `expt_config` key is hashed);
- `general.experiment_group` or the sample sheet's culture composition (`experiment_group`);
- the member's identity record `Growth_rates_analysis/cell_identity.json`, or its sample sheet
  when there is no record (the `identity_*` columns);
- `experiment.microscope` (the `microscope` column).

Exit code is 1 on any `STALE` or `UNREGISTERED` output, so the check can gate a script.

**Every registered output is checked, not just the two default names**, and an entry speaks only
for the file it wrote. `--output`/`--out` may name anything, so an output is never recorded by
**basename** alone, which would go wrong in two directions:

- A custom name such as `--out <study>/custom.duckdb` is examined like any other, so a source
  change can make it read stale. Its fingerprint is chosen from the recorded kind (or, for an
  entry from an older FriendChip version, the suffix).
- `--out /elsewhere/growth_database.duckdb` must not vouch for an older build still sitting in the
  study directory under the default name. Entries record *where* they were written (relative to the
  study directory, so a study survives being copied between machines), and one describing another
  file reports `UNREGISTERED` naming that path instead of vouching for what is there.

A manifest from an older FriendChip version carries no path and is read by name only: every such
build went to the study directory, because nothing else was expressible then.

#### How staleness is decided: `_study_manifest.json`

`aggregate --study` and `growth-database --study` write a manifest **beside their output**
recording, per member, two hashes: the SHA-256 of the files that output read (content, not
mtime — a copy through Samba can carry a stale mtime) and the SHA-256 of the analysis-relevant
config sections (`growth_database`'s `params_sha256`: the whole `growth_analysis`,
`growth_time_analysis`, `growth_radius_analysis`, `growth_depth_analysis`, `chamber`,
`growth_significance`, `single_cell_analysis`, `interaction_model` and `lineage_selection`
sections, plus `splits.split_ranges` and `analysis.factors.group_by`/`.dose`). `status` re-derives both from disk. The
two hashes are reported separately because they mean different things: changed content is a
re-run, changed parameters is a re-run with a *different method*, and a manifest that lied about
either would be exactly the status record FriendChip bans ([INV-21]). The manifest is deleted
with the study directory and cannot outlive its outputs.

A database entry records a third hash per member, `ingest_params_sha256`: the config the warehouse
reads that is no part of an experiment's identity, which today is the resolved
`analysis.factors.dose_splits`. It sits outside `params_sha256` so that declaring a dose split
leaves every `experiment_id` as it was. A difference is reported as `ingest settings changed`. Its
content hash also covers the member's `Growth_rates_analysis/cell_identity.json`. A database entry
written before this hash existed has none, so `status` reports every member of that database as
`ingest settings changed` once; rebuild it with `growth-database --study`. The aggregate's entries
are read as before.

An **unanalysed member** (no `growth_data.csv` yet) is listed, counted at the end ("every output
above speaks for the analysed members only"), and does not make an output stale — it is an
experiment the output does not yet speak for, which is a different fact from an output that no
longer matches its inputs.

### The `microscope` column

Every study aggregate row, every `experiments` row in the database, and the
`v_growth_by_dose` / `v_growth_by_factor` views carry `microscope`. It is read from the
experiment's config (`experiment.microscope`, filled by `configure --template` from the path),
else the `Microscope <name>` path segment, else the raw file's vendor (`.lif` → Leica, `.nd2` →
Nikon), else blank — never guessed. `growth-significance-multi` keeps it on its collapsed
replicate table; it adds no ANOVA term, because a date is imaged on one instrument, so blocking
on date already blocks on the microscope.

### When one pair folder holds two grouping axes

`sync` derives one study per pair *folder*, so a folder whose experiments bind **different**
`analysis.factors.group_by` factors produces a study `aggregate` will refuse — one table cannot
hold two axes, and a `GROUP BY factor, level` over a mixed one means nothing. `study sync` says
so rather than letting it through:

```
StrainA+StrainB: members bind DIFFERENT grouping factors (Medium: 3; Species: 2)
  — `aggregate` will refuse them; exclude one side with a reason, or split the study
```

**Excluding one side** is the simple answer when the minority arm is noise. **Splitting** is the
answer when both arms are real work, and it needs three steps, because the obvious two do not
hold:

1. Create one study directory per arm (e.g. `<pair>-Species`, `<pair>-Medium`) whose `include`
   lists the member directories **as exact paths**. This is the one place enumeration is correct:
   a glob cannot separate two arms that live side by side in one folder.
2. Leave the parent study in place and **exclude every member**, giving each the arm it went to
   as its reason. Do not delete the directory and do not narrow its `include` — `sync` recreates a
   missing study and only ever *extends* `include`, so both are undone on the next run.
3. Run `study sync --apply` once. It reports each member you excluded as
   `member now EXCLUDED (<reason>)` and moves the snapshot past them.

Keeping the inert parent is the point of the arrangement: a new experiment dropped into the pair
folder joins it unexcluded and appears in `study status` as unassigned — the prompt to file it
into an arm. Delete the parent and that experiment silently belongs to nothing.

### What a study does not do

- It does not move data. Raw files, configs and analysis trees stay where the instrument put
  them; `experiment_id`, the reports, and every absolute path in every config are unchanged.
- It does not rebuild anything by itself. `study status` tells you an output is stale; running
  `aggregate --study` / `growth-database --study` is still a command you issue, or
  `batch … --study-sync <studies-root>` issues it for the studies the batch touched
  ([[Command batch]]).
- It does not judge experiments. A date with a timelapse break belongs in `exclude` with the
  reason written down; the tool will not decide that for you.
