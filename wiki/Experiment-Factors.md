# Experiment factors: how an analysis knows what to compare

> Task-first guides: [[Guide Process a New Experiment]] and [[Guide Start from TIFF Files]].

Every growth analysis compares groups of positions. A **factor** is one thing you know about each
position: its drug dose, its medium, its strains. The config says which factor plays each of two
**roles**:

| Role | The factor must be | Used by |
|---|---|---|
| `group_by` | any factor, numeric or not | every comparison: significance tests, box plots, group means, time curves, and the per-level radius, depth and single-cell results |
| `dose` | **numeric**, and it must **vary** | dose-response only: `growth_model` (IC50), per-dose curves, correlation against dose |

A **level** is one value of a factor, such as one dose or one medium.

## `Metadata.txt`

The sample sheet is `<experiment>/Metadata.txt`, or `<experiment>/samples.csv`. When both exist,
`Metadata.txt` is read. It is separated by `;` or `,` and has **one row per position**. Only `Position`
is required. **Every other column becomes a factor under its own name.**

```
Position;Species;Culture;Medium;Carbon;Antibiotic;Antibiotic_uM;Replicate
01;E. coli Strain A-GFP;Prototroph;M9-B;Glucose;Cm;0;1
02;E. coli Strain A-GFP;Prototroph;M9-A;Glucose;Cm;0;1
03;E. coli Strain A-GFP + E. coli Strain B-mCherry;Prototroph + Auxotroph;M9-A;Glucose;Cm;12;1
```

### Conventions

| Rule | Detail |
|---|---|
| One row per position | Both strains of a co-culture go in the same row |
| Separate the two strains' values with **`" + "`** (space, plus, space) | A `+` without spaces is part of the value, as in `M9+2XGlu+2XTE` or `StrainA+StrainB` |
| `Medium`, `Carbon`, `Antibiotic` and its dose, `Inducer`, `Temperature`, `Replicate` and `Date` are never split | Both strains share them, so `M9 + 0.01XTE + 0.01XVit` is one medium |
| Name an amount `<Quantity>_<unit>`, beside `<Quantity>` | `Antibiotic` and `Antibiotic_uM`; also `Inducer_uM`, `Temperature_C` |
| A column headed only by a unit (`uM`) takes its quantity from the column before it | Two dosed compounds break this; prefer `<Quantity>_<unit>` |
| One variable per column, in snake_case or plain names | |

### Which fluorophore is the prototroph

The sample sheet says which channel is which cell type. `Species` spells the fluorophore into each
strain's name, and `Culture` gives the roles **in the same order**. In row 03 above, the first strain
(GFP) is the first role (prototroph). A position whose numbers of strains and roles differ is not
bound to any role.

A strain with no fluorescence is written without a fluorophore. With `acquisition.nonfluorescent_strain` on,
it takes its role in the same way, on the channel `NonFluor` ([[Segmentation and Identity]] → *One
strain with no fluorescence*).

The binding is recorded as the experiment type:

| Type | Prototroph | Auxotroph |
|---|---|---|
| `ProtAux` (the usual pairing) | GFP | mCherry |
| `AuxProt` | mCherry | GFP |
| `AuxAux` | none | both; the first by strain name is on mCherry |
| `AuxAuxSwapped` | none | both; the first by strain name is on GFP |
| `custom` | any other channel names or `Culture` words | |

The colours, the labels and the growth scopes follow the sheet. `interface_<R>um` keeps the prototroph over
the whole chamber. An experiment without a prototroph and an auxotroph gets only `interface_both_<R>um`.

**Channels with other names.** Channels called `Green`, `YFP` or `mScarlet` are bound in the same way.
The names `GFP` and `mCherry` still matter in these places:

- `general.experiment_type` (Pipeline Settings → **Cell types**) offers only the four named types, or no
  roles.
- When the sheet binds no position, `interface_<R>um` takes the prototroph's channel from the type.
- When `channels.selected` holds no fluorescence channel, strains are bound to `GFP` and `mCherry`.
- The colour presets of the Movies tab and the notebooks are for `GFP` and `mCherry`.
- Segmentation's rule for a red prototroph applies only to channels named `GFP` and `mCherry`
  ([[Segmentation and Identity]]).

**Colour follows the cell type, never the fluorophore:**

| Cell type | Colour |
|---|---|
| Prototroph | purple |
| Auxotroph | yellow |
| Second auxotroph, by strain name | indigo |
| Another `Culture` word, such as `Type A` | orange, sky blue, bluish green, vermilion, reddish purple, blue, in the order the types first appear on the sheet; from the seventh, the channel's own colour |
| Channel with no role on the sheet | green for GFP and red for mCherry, labelled *GFP (role not declared)* |
| Phase, in the growth figures | grey, labelled *Chamber average* for the four named types and *Phase* otherwise |

Legends name the cell type (*Prototroph (GFP)*), and the notebooks select cell types, not channels.

If the positions of one experiment disagree about the binding, the run warns and colours by the most common
one. Pooling such an experiment by channel mixes strains.

A `general.experiment_type` you set wins over the sheet. If it contradicts the sheet, a warning says so.

**How a co-culture row is split.** The order of the channels comes from a `Channel` or `Channels` column,
else from the channel each `Species` part names, else from the only selected channel. A column with as many
parts as channels gives each channel its part. A column with one part applies to both. Any other number of
parts is a warning that names the position, the column and both counts. That position then keeps the whole
cell as its value, and has no per-channel value for the column. The warning is also kept in `factors.json`.

### Named experiment groups

`growth-database`, `aggregate` and the study notebook give each experiment an **`experiment_group`**,
one level above the strain pair. It assumes experiments are filed as `<pair>/<date>`, such as
`StrainA+StrainB/20250101`. The first rule that applies decides:

1. **`general.experiment_group`** in the config (Pipeline Settings → **Experiment group**), word for word.
2. For a folder named as a strain pair (with a `+`), the **culture composition** on the sheet:
   `Prototroph + Auxotroph`, `Auxotroph + Auxotroph` or `Prototroph + Prototroph`. The prototroph
   comes first, whichever channel it is on. When a sheet mixes monocultures and co-cultures, the
   co-cultures decide.
3. For any other folder, its name: `Media-comparison` becomes `Media comparison`.

A strain-pair folder with no sheet has a **blank** group, which means *unknown*.

### Numeric detection

A factor is numeric when every value reads as a number, once the text that all values share at the start or
end is removed. The shared text must be set off from the number by a space or a sign:

```
["Dose 0 μM", "Dose 12 μM"]  → [0, 12], unit µM      (prefix ends on a space)
["Cm_0", "Cm_12"]            → [0, 12]                (prefix ends on "_")
["M9-A", "M9-B"]             → categorical            (remainder is not numeric)
["SA204", "SA194"]           → categorical            (affixes NOT delimited)
```

Any other value is text. `NA`, `None`, `TRUE` and `FALSE` are text too, and become levels with those
names. Only an empty cell is missing.

## `strains.csv` (optional)

Resistance and genotype belong to a **strain**, not to a position. Declare them once per strain:

```csv
label,species,strain,genotype,trophic_status,resistance,fluorophore
E. coli Strain A-GFP,E. coli,StrainA,wild-type,prototroph,sensitive,GFP
E. coli Strain A-R-GFP,E. coli,StrainA-R,wild-type,prototroph,resistant,GFP
E. coli Strain B-mCherry,E. coli,StrainB,auxotrophic mutant,auxotroph,sensitive,mCherry
```

- **The label** must equal the strain's name on the sheet exactly. Its column may be headed `label`,
  `strain_label` or `name`, in any case.
- **The file** is looked for in the experiment directory, then in its `Growth_rates_analysis/`.
- **Every other column** becomes a factor that you can bind by name: `group_by: resistance`, or
  `dose: <property>` when it is numeric. `"auto"` never chooses one.
- **`fluorophore`** does not bind a strain to a channel. The sample sheet does that.

**In a co-culture**, a property has one value per channel, and one value for the position: the strains'
values joined with `" + "` in the order of `Species`. A position with a resistant and a sensitive strain is
`resistant + sensitive`, and one with two resistant strains is `resistant + resistant`. Grouping by a
property therefore groups co-cultures by their pairing. A joined value is always a category, even when the
property is a number.

**A strain that `strains.csv` does not list** gets a warning, also kept in `factors.json`, and no
properties. Its positions have no value for any property. Neither does a position with a strain whose
property is blank. Binding `group_by` to the property is then a *Partial coverage* error (below). If
no strain is listed at all, the property does not exist, and binding it is refused as an unknown factor.

## Config

```json
"analysis": {
  "factors": {
    "group_by": "Medium",
    "dose": "auto",
    "dose_splits": ["starvedDrug"]
  }
}
```

In the webapp, all three are under **Pipeline Settings**. The menus offer **Auto** and
**None** first, then the experiment's factors. The grouping menu marks a constant factor as constant. The
dose menu lists only numeric factors that vary.

`group_by` and `dose` each take one of these values:

| Value | What happens |
|---|---|
| `"auto"` (default) | FriendChip chooses the factor (below) |
| a factor's name | That factor is used. Case and surrounding spaces do not matter |
| `"none"` | For `group_by`: every position is pooled into one level `all`, under an axis called `Pooled`, without a warning. For `dose`: dose-response is off, and the grouping stays as it is |
| empty | The same as `"auto"` |

**What `"auto"` chooses for `group_by`:**

1. A legacy `Cm` column, when the sheet has one.
2. The one treatment column of the sheet that varies.
3. When no treatment column varies, the Mark-and-Find `Group` defined in the raw file, if it varies.
4. Nothing, when nothing varies: the positions are pooled.

When two or more treatment columns vary, `"auto"` cannot choose (*The chain refuses rather than pooling*,
below).

**What `"auto"` chooses for `dose`:** a legacy `Cm` column when it is numeric, else the one column of the
sheet that is numeric, has a unit and varies. A second such column, for example `Inducer_uM`, `Temperature_C`
or `Time_h` beside `Antibiotic_uM`, makes the dose ambiguous. Name the drug's column, or set `dose: "none"`.
With no such column, the dose-response views are skipped and say why.

**A warning to act on.** If `group_by` ends on a constant factor, or on nothing while some factor varies,
`growth_analysis` warns that every grouped analysis will collapse to a single group. It lists the factors
that vary, and the run goes on.

### Partial coverage

| The sheet gives a level for | Result |
|---|---|
| **none** of the analysed positions | pooled, without a warning |
| **some** of them | **error**: the stage stops with exit code 1 and names the positions without a level. Complete the sheet and run again |
| **all** of them | grouped |

A **blank** cell counts as not covered.

`growth_analysis` does not stop on a partly covered sheet. It writes its tables, skips its per-level figures and
warns with the positions that have no level.

A `--test` run is judged on the positions it opens. A gap elsewhere in the sheet does not stop it. For the
positions each stage opens, see
[CLI Common Flags → What `--test` reads](CLI-Common-Flags#what---test-reads).

### Which splits received the dose

`analysis.factors.dose_splits` lists the splits in which the treatment was applied (Pipeline Settings →
**Dose applied in splits**). Separate them with commas or spaces; `starvedDrug` and `starveddrug` are the
same split.

Splits are media switches, one after another. In a split without the treatment, a position's dose label
only tells positions apart. Differences between its levels are then position-to-position variation, not an
effect of the dose. FriendChip never guesses the dosed splits from their names.

| What the list decides | When the list is empty (the default) |
|---|---|
| which splits `growth_model` fits ([[Analysis Growth Model]] → *Which splits get fitted*) | it fits every split |
| where a prototroph and auxotroph pair leaves the level statistics together ([[Analysis Growth Analysis]] → *A pair leaves together*) | the rule applies in no split, and each stage says so |
| `level_applies` in the partner-effect table: `1` in a listed split, `0` elsewhere, blank with no grouping factor | `level_applies` is blank |

**Empty means unknown, not "no dose".**

### Blocking factors are not auto candidates

`Replicate`, `Rep`, `Biological_replicate` and `Technical_replicate` describe how the experiment was built,
not a treatment. `"auto"` never chooses one. You can still compare replicates with `group_by: Replicate`.

### The chain refuses rather than pooling

`reanalyse` stops before its first stage when a role is unresolved:

| Cause | The message |
|---|---|
| `"auto"` finds two or more candidates | names the candidates |
| the config names a factor the experiment does not have, for example a typing error | names the factors it does have |

The message says which role is unresolved, and the cure:

| Message | Cure |
|---|---|
| `grouping axis is unresolved` | name a factor in `group_by`, or set `"none"` to pool deliberately |
| `this experiment's dose is unresolved` | name the drug's column in `dose`, or set `"none"` to turn dose-response off |

When both are unresolved, the message names both. An unresolved dose stops `reanalyse` even when `group_by`
is set. A stage you run on its own does not stop for it: its dose-response views are skipped and say why.

## Outputs

In `Growth_rates_analysis/`:

| File | Holds |
|---|---|
| `factors.csv` | one row per position, one column per factor |
| `factors.json` | the factors, the `roles` that were bound, and the `warnings` |
| `cell_identity.json` | for each position and channel: the strain, the `Culture` word, the role, and the label and colour of the figures. Also the experiment's type (`preset`), and the positions that could not be bound (`unbound`) with the reason (`unbound_reasons`). Not written when the sheet declares no cells |
| `cm_concentrations.csv` | only for a sheet in the legacy layout (*Edge cases*, below) |

`growth_analysis` writes them at the start of each run. `aggregate` and `growth-database` read the roles from
`cell_identity.json`, or from the sheet when the file is missing. `friendchip status` reads only the file.
After you change the sheet, run `growth_analysis` again.

### Names on figures and files

**Units.** An axis uses the unit you declare: `Cm_mM` is in millimolar.

**Axis titles name the substance.** With `Antibiotic` constant at `Cm`, the column `Antibiotic_uM` is drawn
as **"Cm (µM)"**. When the drug itself varies, the title stays "Antibiotic (µM)". An aggregate of several
experiments also keeps the general name.

**File names use the column.** With `group_by: Medium`, the box plot of GFP is
`vs_medium_GFP_<metric>_<scope>[_<split>].png`, for example
`vs_medium_GFP_all_windows_whole_chamber_starved.png`. With a `Cm` axis the name starts with `vs_cm`.

**Levels in file names.** A number is written as it is (`0`, `12`, `2.5`). Text is written in lower case, with
`_` for every other character. When that changes the text, a 4-character code is added, so `M9+TE` and
`M9-TE` get different files: `M9-A` becomes `m9_a_bbed`. The code depends only on the level's own text.

A long level is also shortened. Above 17 characters, words that do not tell levels apart are dropped: the
genus and species, the fluorophore, `strain`, `and`, `plus`, `the`. If more than 12 characters remain, the
text is cut to at most 12. So `E. coli SA204-GFP + E. coli SA194-mCherry` becomes `sa204_sa194_a9a5`, and
`E. coli Strain A-GFP + E. coli Strain B-mCherry` becomes `a_806d`.

## What a categorical axis skips, and why

Grouping, counting and the per-level statistics work on any factor. Dose-response needs numbers: an IC50
fitted to five medium names has no meaning. With no numeric `dose` that varies:

| Stage | Skipped | Still written |
|---|---|---|
| `growth_model` | the whole stage, with exit code 0 and a reason | |
| correlation, length and parameter plots against dose | the plots | their per-level CSV files |
| `growth_radius_analysis` | nothing | everything ([[Analysis Radius Correlation]]) |
| `growth_significance` | the strain overlay, the mean ± 95 % CI figures, the dormant fraction against dose, the mixed-effects dose slope (CSV and figure), Dunnett's test and the normalised view | ANOVA, Kruskal–Wallis, Tukey, Dunn, the letter groups and the box plots. The group means ± 95 % CI (`significance_summary_*.csv`). The strain paired scatter, coloured by the order of the levels. `percell_distribution_summary.csv`. ([[Analysis Growth Significance]] → *Categorical grouping axes*) |

> **A per-level table is never skipped because the factor is categorical.** If one is missing, report it as
> a bug.

## Edge cases

| Case | What happens |
|---|---|
| A sheet in the legacy layout `Position;Sample;Treatment;Carbon` | It is still read. `growth_analysis` also writes `cm_concentrations.csv` for it |
| A `cm_concentrations.csv` beside a sheet in the current layout | The next `growth_analysis` run removes a copy that an older FriendChip version wrote (a hand-authored one is left alone, and is read). `growth_model` takes its doses from a hand-authored copy before the sample sheet ([[Analysis Growth Model]]) |
| A config that still holds `analysis.factors.group_by_2` or `.order` | Nothing reads them. Run `friendchip migrate` to drop them. **Update config** in the webapp drops them too, but its banner does not appear for these keys alone |
| A config with an empty `group_by` or `dose` | Read as `"auto"`. `friendchip migrate` writes it as `"auto"` |
| A `strains.csv` column headed `cm` | It is an ordinary property, not a legacy `Cm` column |

See also: [[Analysis Growth Significance]], [[Analysis Growth Model]], [[Configuration and the Webapp]].
