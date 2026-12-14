# Experiment factors — how an analysis knows what to compare

> Task-first guides: [[Guide Process a New Experiment]] and [[Guide Start from TIFF Files]].

Every growth analysis groups positions by one per-position quantity. That
quantity need not be **numeric** or **named `Cm`**: an experiment whose variable
is a medium, a strain pairing or a supplement must not collapse into a single
group. Factors are the general model.

> **The model is roles, not names.** A position carries an arbitrary set of
> named **factors**; an analysis asks for a **role**, and config binds a factor
> to it. `Cm` is not special — it is one numeric factor that usually holds
> the `dose` role.

| Role | Requirement | Used by |
|---|---|---|
| `group_by` | any factor | every comparison — significance, box plots, group means, time curves, radius/depth/single-cell stratification |
| `dose` | **numeric**, and must **vary** | dose-response only — `growth_model` (IC50), per-dose curves, correlation-vs-dose |

---

## `Metadata.txt`

The sample sheet lives at `<experiment>/Metadata.txt` (or `<experiment>/samples.csv`;
when both exist, `Metadata.txt` is read), `;`- or `,`-delimited, **one row per position**.
`Position` is the only required column; **every other
column becomes a factor under its own name**.

```
Position;Species;Culture;Medium;Carbon;Antibiotic;Antibiotic_uM;Replicate
01;E. coli Strain A-GFP;Prototroph;M9-B;Glucose;Cm;0;1
02;E. coli Strain A-GFP;Prototroph;M9-A;Glucose;Cm;0;1
03;E. coli Strain A-GFP + E. coli Strain B-mCherry;Prototroph + Auxotroph;M9-A;Glucose;Cm;12;1
```

### Conventions

| Rule | Why |
|---|---|
| One row per position, always | A `(position, channel)` fact is packed into the row and expanded in memory; nothing on disk duplicates a position |
| Packed values separate on **`" + "`** — space, plus, space | A bare `+` occurs inside real values (`M9+2XGlu+2XTE+2XVit`, `StrainA+StrainB`) and would be shredded |
| `Medium`, `Carbon`, `Antibiotic` (and its dose), `Inducer`, `Temperature`, `Replicate`, `Date` are never packed | Both strains in one chamber share them, so a `" + "` inside one is part of the name (`M9 + 0.01XTE + 0.01XVit`), not a per-channel pair |
| `<Quantity>` + `<Quantity>_<unit>` name a quantity and its magnitude | `Antibiotic` / `Antibiotic_uM` scales to `Inducer_uM`, `Temperature_C` without collision |
| A bare-unit header (`uM`) takes its quantity from the preceding column | Accepted, but two dosed compounds break it — prefer the paired form |
| snake_case or plain names, no packing two variables in one field | Nothing has to be guessed while parsing |

### Which fluorophore is the prototroph

The sample sheet, not the code, says which channel is which cell type (the main places that still
read the channel names `GFP` and `mCherry` are listed below). `Species` spells the fluorophore into each
strain name (`E. coli Strain A-GFP + E. coli Strain B-mCherry`) and `Culture` spells the roles **in the
same order** (`Prototroph + Auxotroph`); the i-th fluorophore pairs with the i-th role, per
position. That binding is carried by the experiment type every analysis already receives —
`ProtAux` (GFP prototroph, the usual pairing), `AuxProt` (mCherry prototroph / GFP auxotroph),
`AuxAux` / `AuxAuxSwapped` (two auxotrophs, the first by strain name on mCherry / on GFP) — so
colours, labels, which channel
the default `interface_<R>um` scope keeps over the whole chamber (a type without a
prototroph and an auxotroph gets only the both-strains `interface_both_<R>um`) and the narratives
all follow the sheet. A position whose strain and role counts disagree is left
unbound rather than guessed.

Those four preset names describe channels named `GFP` and `mCherry` only. A sheet that binds any
other channel names (`Green` / `Red`, `YFP`, `mScarlet`) or any other Culture vocabulary is bound
the same way, and its colours and labels come from a style built from the sheet, recorded as
`custom` (for example as the `preset` in `cell_identity.json`, under *Outputs*) when it matches
none of the four. The main places where the channel names `GFP` and `mCherry` still matter:

- `general.experiment_type` (Pipeline Settings → **Cell types**) offers only the four presets
  (or no roles), so an override can only name a GFP/mCherry pairing.
- When the sheet binds no position at all (no `Species` and `Culture`, or no position it can
  bind), the prototroph the default `interface_<R>um` scope keeps whole is the preset's channel
  of that name, `GFP` or `mCherry`.
- With no fluorescence channel in `channels.selected`, strains are bound to channels named
  `GFP` and `mCherry`.
- The Movies tab's colour presets and the notebooks' preset colours are keyed by `GFP` and
  `mCherry`.
- Segmentation's rule for a red strain that is the prototroph (cells under an ignored red blob,
  [[Segmentation and Identity]]) reads the sheet's roles for channels named `GFP` and `mCherry`
  only; under any other red channel name it does not apply.

**Colour follows the cell type, never the fluorophore**: purple
is the prototroph and yellow the auxotroph whichever channel carries it; with two auxotrophs the
first by strain name is yellow and the second indigo; a lone auxotroph is yellow on either channel.
A channel the sheet does not bind to a role keeps green (GFP) / red (mCherry) and is labelled
*GFP (role not declared)* — no colour implies a role it was not given. A Culture word that names
neither role — another vocabulary, or a neutral sheet's `Type A + Type B` — is a cell type all
the same: each such type takes its own colour from one fixed palette (orange, sky blue, bluish
green, vermilion, reddish purple, blue), in the order the types first appear on the sheet, and keeps
it at every position, so two types on channels named *Green* and *Red* never share a colour; a
seventh such type, past the palette, takes its channel's own colour. Legends name the cell type
(*Prototroph (GFP)*), and the notebooks' sidebars select cell types, not channels. When positions
of one experiment disagree about the binding the run warns and colours by the most common one —
pooling such a plate per channel mixes strains.
In the growth figures Phase is grey, labelled *Chamber average* under one of the four presets
above and *Phase* otherwise.
A `general.experiment_type` in the config still wins, but one that
contradicts the sheet is logged as a warning, never applied silently.

**Packed rows** are arity-checked. The row's channel order comes from a
`Channel`/`Channels` column, else from the acquired channel each `Species` part
names (above), else from the one selected channel when only one is; that gives
*N*. Every other column splitting into *N* parts is per-channel in that order, and
1 part broadcasts. Any other count is a **warning**, not an error: it names the
position, the column and both counts, is logged and is kept in `factors.json`
`warnings`, and the run goes on. That position keeps the whole cell as its value
and gets no per-channel value for that column. No positional guessing when counts
disagree.

### Named experiment groups

Cross-experiment readers (`growth-database`, `aggregate`, the study notebook) carry an
**`experiment_group`** per experiment: the level *above* the strain pair a set of experiments is
compared at. With experiments filed as `<pair>/<date>` (e.g. `StrainA+StrainB/20250101`), the group
is derived from that with one rule, in precedence order:

1. **`general.experiment_group`** in the config — an explicit name wins, verbatim (the *Experiment
   group* field on the settings page).
2. A strain-**pairing** folder (`StrainA+StrainB` — the `A+B` convention) is one of many
   asking the same question, so its group is the **culture composition** the sheet declares:
   `Prototroph + Auxotroph`, `Auxotroph + Auxotroph`, `Prototroph + Prototroph`. Prototroph is
   spelled first whichever channel carries it, so a swapped pairing joins the same group; on a
   sheet mixing monoculture and co-culture chambers the co-culture composition names the
   experiment.
3. Any other folder name **is** the question: `Media-comparison` → `Media comparison`.

A pairing folder with no sheet gets a **blank**, which means *unknown* — never a group of its
own. One door, `experiment_group` in `_helpers/factors.py`.

### Numeric detection

A factor is numeric iff every value parses as a number, after stripping the
column's longest common prefix and suffix — **provided those affixes are
delimited**:

```
["Dose 0 μM", "Dose 12 μM"]  → [0, 12], unit µM      (prefix ends on a space)
["Cm_0", "Cm_12"]            → [0, 12]                (prefix ends on "_")
["M9-A", "M9-B"]             → categorical            (remainder is not numeric)
["SA204", "SA194"]           → categorical            (affixes NOT delimited)
```

That last guard matters: `SA204`/`SA194` share the prefix `SA` and the suffix
`4`, and stripping both would turn two strain names into `20`/`19`.

A value that does not read as a number is text, whatever it spells: a level written
`NA`, `None`, `TRUE` or `FALSE` is that text (a categorical level), never a missing value
or a boolean, and every reader downstream (the aggregate, the warehouse, the notebooks)
keeps it as written. Only an empty cell is missing.

### Legacy schema

`Metadata.txt` also accepts the old `Position;Sample;Treatment;Carbon` layout,
detected by the presence of `Sample`/`Treatment`. It is read by a separate
parser: a legacy `Treatment` reads `"Prot + Aux | Cm 0 μM"`, which the current
parser would split on `" + "` into two bogus per-channel values.

---

## `strains.csv` (optional)

Resistance, genotype and trophic status are properties of a **strain**, not of a
position. Declare them once, keyed by the sheet's value **verbatim**:

```csv
label,species,strain,genotype,trophic_status,resistance,fluorophore
E. coli Strain A-GFP,E. coli,StrainA,wild-type,prototroph,sensitive,GFP
E. coli Strain A-R-GFP,E. coli,StrainA-R,wild-type,prototroph,resistant,GFP
E. coli Strain B-mCherry,E. coli,StrainB,auxotrophic mutant,auxotroph,sensitive,mCherry
```

The label is **opaque** — never parsed — so suffixes such as `-R` or `-GFP` need no
rules. It is looked for in the experiment directory, then in its
`Growth_rates_analysis/`, and the first found is used. The key column may be headed
`label`, `strain_label` or `name` (case does not matter). Every property becomes a factor
you can bind **explicitly** (`group_by: resistance`, or `dose: <property>` for a numeric one);
`auto` never picks one for either role, because a strain's property varies wherever `Species`
does and is not a treatment anyone chose to vary. A registry column headed `cm` is no legacy
`Cm` axis either.
`fluorophore` is one more such factor and binds nothing. Which
channel a strain is on comes from the sample sheet: the acquired channel its
`Species` name spells, or a `Channel` column (*Which fluorophore is the
prototroph*, above).

At a co-culture position a property has a value per channel (each strain's own) and a
position-level value, which is the **pairing**: each strain's value joined on `" + "` in the
order the `Species` cell lists them, the way the sheet's own position-level value is the whole
cell. A chamber of `E. coli Strain A-R-GFP + E. coli Strain B-mCherry` is `resistant + sensitive`,
and two resistant strains are `resistant + resistant`, never `resistant`: a pair is not a
monoculture. Grouping by a property therefore groups co-culture chambers by their pairing. A
joined value is always a category, even when the property is a number for each strain.

A label the registry does not list is a **warning**, not an error and not a guess:
it is logged and kept in `factors.json` `warnings`, that strain gets no registry
properties, and no stage stops. A position any of whose labels is unlisted, or whose strains
leave the property blank, has no position-level value for it (half a pairing is not an answer),
so binding `group_by` to that property makes the position a *partial coverage* error (below);
if no label in the sheet is listed, the properties are never created and an explicit binding to
one is refused as an unknown factor.

This is also how facts about the strains stop being prose:
resistance is independent of trophic status, so a prototroph can be *sensitive*
and an auxotroph *resistant*, and the table says which.

---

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

`group_by` and `dose` each take one of four values (`dose_splits` is a list of split names: see
*Which splits received the dose*, below):

| Value | Behaviour |
|---|---|
| `"auto"` *(default)* | Binds the single varying **treatment** factor (a sample-sheet column; a `strains.csv` property is never a candidate, see *`strains.csv`* above). When none varies, the Mark-and-Find `Group` (the group names the raw file defines) is the fallback: it binds if it varies, and any varying treatment factor outranks it. Zero candidates → pooled without a refusal (the dimension is genuinely absent; a varying blocking column still draws the warning below); two or more in one tier → **refuses and lists them**. A legacy `Cm` column outranks everything, so a pre-migration sheet resolves exactly what it always did. Blocking columns are never candidates — see below — and neither `Group` nor a `strains.csv` property is ever auto-bound as the dose. |
| a factor name | Used. Missing or partially covering positions → **error**, not a silent fallback. See *Partial coverage* below. |
| `"none"` | Pool every position into one group, **deliberately**. Nothing warns and nothing refuses: every per-level table and figure runs with the single level `all` under an axis called `Pooled`, and the dose-response views skip with their usual stated reason. |
| *empty* | The same as `"auto"`. Only configs written before schema v3 carry it, and `migrate_config()` rewrites it to the literal `"auto"` — no behaviour change, but the file (and the webapp dropdown) then say what they do. |

Pooling is silent only with `"none"` or on a sheet in which nothing varies. Whenever `group_by`
ends up on a factor that is constant, or on nothing while some factor still varies (a `Replicate`
column, which `auto` never binds), `growth_analysis` warns that every grouped analysis will collapse to a single
group and lists the factors that do vary. The run goes on.

### Partial coverage

If the sheet names a level for **some** of the positions an analysis will look at
but not all, that is a **data error** and the stage stops with `rc=1`, naming the
positions it could not resolve. It does not quietly analyse the covered subset:
a per-level table or a pooled curve computed from part of the sheet looks
complete and silently omits the rest.

Three cases, and only the middle one is an error:

| Sheet covers | Result |
|---|---|
| **no** analysed position | The factor is absent. Runs **pooled, silently** — a single-condition experiment is not a defect. |
| **some** analysed positions | **Error**, `rc=1`, missing positions named. Fix the sheet and re-run. |
| **every** analysed position | Grouped normally. |

A cell that exists but is **blank** counts as *not covered* — the position is
listed, so the sheet claims to describe it, and an empty level is not an answer.

`--test` is judged the same way, on the positions the test run actually opens,
not on the whole sheet — so a gap elsewhere in the sheet will not stop a test run,
and a gap inside the reduced set still will. Which positions those are depends on
the stage (for some, the first tracked positions of the selection, up to a count each
stage keeps as a constant; for others, the highest-numbered position at the lowest and
at the highest level): see
[CLI Common Flags → What `--test` reads](CLI-Common-Flags#what---test-reads), which
names each stage's constant and its value.

`analysis.factors.group_by_2` and `.order` are not config keys: nothing reads
either. A config from an older FriendChip version still holding them loads without
a warning, and `friendchip migrate` (or the webapp's migrate banner) drops them.

An auto-bound **dose** must be a sample-sheet column that is numeric, carries a unit, **and
varies** (a `strains.csv` property never is one, see *`strains.csv`* above). A constant
`Antibiotic_uM` beside a `Medium` axis is not a dose axis — fitting a
dose-response curve through a single x is meaningless rather than merely weak —
so `auto` leaves `dose` unbound there and the IC50 / Greulich / correlation-vs-dose
views skip with a stated reason. Naming it explicitly still binds it.

So `dose: "auto"` needs **exactly one** varying numeric sheet column that carries a unit. A second
one, such as a varying `Inducer_uM`, `Temperature_C` or `Time_h` beside `Antibiotic_uM`, makes
the dose **ambiguous**, and `reanalyse` refuses before its
first stage even when `group_by` is bound explicitly (*The chain refuses rather than pooling*,
below). The refusal says `this experiment's dose is unresolved`, its line
`analysis.factors.dose: ambiguous` names the role, and the line under it names the candidates.
Name the drug column in `dose`, or set `dose: "none"`, which
turns dose-response off and leaves `group_by` and every grouped analysis as they are. A single
stage run on its own does not refuse: with the dose unbound, its dose-response views skip with
their stated reason.

### Which splits received the dose

`analysis.factors.dose_splits` lists the splits the treatment was actually applied in (webapp:
Pipeline Settings → *Dose applied in splits*; commas or spaces, matched as the analyses spell a
split, so `starvedDrug` and `starveddrug` are the same split). Splits are sequential media
switches, so a position's dose label is a dose only in a split that received the treatment;
in any other split it only tells one block of positions from another, and the differences
between its levels are position-to-position variation, not a dose effect. Which splits those
are is never guessed from their names. The list decides:

- which splits `growth_model` fits ([[Analysis Growth Model]] → *Which splits get fitted*);
- where a prototroph + auxotroph pair leaves the level statistics together
  ([[Analysis Growth Analysis]] → *A pair leaves together*);
- the `level_applies` column of the partner-effect table, `1` in a listed split and `0`
  elsewhere, and blank on an experiment with no grouping factor ([[Analysis Growth Analysis]]).

**Empty (the default) means unknown, not "no dose"**: `growth_model` then fits every split, the
pair rule applies in none (each stage that gates says so once per split), and `level_applies`
is blank.

### Why `"none"` exists, and why the default is not empty

If an empty value meant **both** "never set" and "deliberately pooled",
nothing could tell a defect from a choice. An experiment with a real four-level
dose axis in its sheet and nothing bound in its config would have every grouped
analysis pool those four levels into one group and exit **0**, because pooling
is the correct behaviour when the dimension is wholly absent. Splitting the two
values is what makes the difference detectable.

### Blocking factors are not auto candidates

`Replicate` (and `Rep`, `Biological_replicate`, `Technical_replicate`) describes
the experiment's *structure*, not a treatment. It varies in almost every sheet,
so ranking it alongside `Antibiotic_uM` would make "is there exactly one varying
factor?" answer *no* for almost every real experiment and `"auto"` refuse as
ambiguous every time. It is demoted as a **candidate** only — `group_by: Replicate` still
binds, because comparing replicates is a legitimate question.

### The chain refuses rather than pooling

When `"auto"` cannot choose, `reanalyse` **stops before its first stage** and
names the candidates. Letting it run would replace a multi-level comparison with
a single pooled group and report success — and the only evidence would be a
warning in a log nothing gates on.

It refuses the same way when the value is an **explicit factor name the sheet
does not carry** — a typo (`Mediun`), or a name left over from another
experiment's config. Binding it silently would resolve the role to nothing,
every analysis would read it as "the dimension is absent" and pool, and the refusal
would have nothing to fire on. The message names the factors this experiment *does*
have. Case and surrounding whitespace do not matter, and the name is recorded in
the sheet's own spelling, because it reaches filenames and axis labels.

The message is worded by the role it refuses. An unresolved `group_by` says
`grouping axis is unresolved` and offers `"none"` to pool deliberately. An
unresolved `dose` alone pools nothing, so it says `dose is unresolved`, says that
running on would skip every dose-response view, and offers `"none"` to turn
dose-response off. When both are unresolved, it names both.

In the webapp these are dropdowns under **Pipeline Settings**, populated from
`GET /api/factors`; `auto` and `none` are the first two options, a constant
factor is shown but flagged, and the dose list excludes non-varying factors.

---

## Outputs

`Growth_rates_analysis/factors.csv` — one row per position, one column per
factor.
`Growth_rates_analysis/factors.json` — the profile that drives the dropdown, plus
the resolved `roles`, recorded **beside the outputs** so a figure is traceable to
the axis that produced it.
`Growth_rates_analysis/cell_identity.json` — what the sheet says each channel *is*, per
position: the strain, the Culture word, the role (prototroph / auxotroph, or blank), and the
label and colour the figures use, plus the experiment-wide style (`preset`) and the positions
the sheet could not bind (`unbound`, with `unbound_reasons`). `growth_analysis` rewrites it
from the sheet at the start of each run, and the cross-experiment builds (`aggregate`,
`growth-database`) read a member's roles from it rather than from the sheet as it is now (the
sheet only when the file is missing), and `friendchip status` reads only the file. Not written when the sheet declares no cells.
`cm_concentrations.csv` is **not written** for a current-schema sheet. It is
derived by the *legacy*-schema parser, which against the current `Metadata.txt`
would record the carbon source in its `Cm` column (`Cm = "Glucose"` on a Glucose
experiment, which the growth database would then ingest as a dose). Every analysis resolves the axis from the sample sheet, and a stale
copy written by an older FriendChip version is removed on the next
`growth_analysis` run (a hand-authored one is left alone, and is read: `growth_model` takes its
doses from it before the sample sheet, see [[Analysis Growth Model]]). A **legacy** sheet still gets the file, and every reader still
accepts it, so nothing already on disk stops working. Nothing asks you to edit
it either: a partial-coverage error names the bound factor and the sheet
(`Metadata.txt` / `samples.csv`), because adding rows to the derived table cannot
change what the resolver answers.

**A declared unit is honoured, including on a Cm axis.** `Cm_mM` groups as the
quantity `Cm` in millimolar; the friendly default dose-axis label, which names the
unit as µM, is used only where the unit really is µM (or none is declared), so 1 mM
is never restated as 1 µM.

**Filenames follow the factor.** With `group_by: Medium` the significance box plot of
`GFP` is `vs_medium_GFP_<metric>_<scope>[_<split>].png` (for instance
`vs_medium_GFP_all_windows_whole_chamber_starved.png`); with a Cm axis the slug is `cm`
and numeric tokens keep their compact form, so **existing filenames do not move**.

**A per-level token names exactly one level.** A numeric level is its own token
(`0`, `12`, `2.5`). A categorical level is slugified — lower case, anything not a
letter or digit becomes `_` — which is lossy, so the token also carries a 4-char
digest of the full value: `M9-A` becomes `m9_a_bbed`. Without it `M9+TE` and
`M9-TE` would both be `m9_te`, and the second level's per-level figure would
silently replace the first's. The digest is computed from that level's own value alone,
never from the set of levels present, so adding or removing a position can never
rename another level's files. A level that is *already* a slug (`starved`, `m9_te`)
lost nothing and keeps its bare name.

A long categorical level is also shortened, so a strain pairing does not fill the filename.
A slug longer than 17 characters first loses the words that do not tell levels apart (genus
and species such as `e`, `coli`, `b`, `subtilis`; fluorophore names such as `gfp`, `mcherry`;
`strain`, `and`, `plus`, `the`); if what remains is still longer than 12 characters, the slug
is cut to at most 12 instead, at a word break where that keeps most of it. The digest is
always kept, so `E. coli SA204-GFP + E. coli SA194-mCherry` becomes `sa204_sa194_a9a5`, and a
value whose words are nearly all such noise keeps little more than its digest
(`E. coli Strain A-GFP + E. coli Strain B-mCherry` becomes `a_806d`).

**Axis text names the substance, filenames name the column.** A
`<Quantity>_<unit>` column names what was *measured*, not what was *dosed*: a
sheet carrying `Antibiotic;Antibiotic_uM` binds the second, whose quantity is the
schema's generic word. So the axis label and title take the substance from the
sibling column — `Antibiotic` constant at `Cm` gives **"Cm (µM)"** — while the
filename slug keeps naming the column (`…_vs_antibiotic_…`). The two answer
different questions: which factor was varied, and what the numbers are *of*.

The substitution is gated on the sibling being **constant**. An experiment that
varies the drug itself has no single substance for one axis to name, so its
figures correctly keep "Antibiotic (µM)" and the drug becomes a second factor.
A cross-experiment aggregate also keeps the generic label: it has no single
sample sheet to read the sibling from.

## What a categorical axis skips, and why

Grouping, counting and per-level statistics work on any axis. Dose-response does
not: an IC50 fitted against five medium names is not a weaker measurement, it is
a meaningless one. So with no numeric `dose` bound:

- `growth_model` **skips** with `rc=0` and a stated reason
- `_plot_*_vs_cm` correlation/length/parameter plots are skipped; the per-level CSVs
  still carry the numbers
- `growth_radius_analysis` has no dose-only view: its sweep, interaction-range table, peak
  radius, density panels and interface movies are all per-level and run in full
  ([[Analysis Radius Correlation]])
- `growth_significance` runs every per-level test and table — ANOVA, Kruskal–Wallis, Tukey,
  Dunn, CLD, box plots, the per-group mean ± 95 % CI (as columns of
  `significance_summary_*.csv`), the strain paired scatter (coloured by level rank rather
  than by value) and `percell_distribution_summary.csv`. It skips, with a log line, the
  views that need a dose: the strain overlay, the mean ± 95 % CI figures, the
  dormant-fraction-vs-dose figure, the mixed-effects dose slope (its CSV and figure),
  Dunnett and the normalised view ([[Analysis Growth Significance]] → *Categorical grouping axes*)

> **A per-level TABLE is never a casualty of a categorical axis.** A defect of this
> shape — a table skipped, a scatter dropped, a whole stage pooled — produces
> *no error*. If a per-level output is missing on a
> categorical axis, that is a bug, not a gate.

A **constant** dose factor is refused too (`Cm = 0` everywhere), since a curve
through a single x is not a fit.

See also: [[Analysis Growth Significance]], [[Analysis Growth Model]],
[[Configuration and the Webapp]].
