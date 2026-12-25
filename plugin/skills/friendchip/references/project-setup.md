# Setting up a project

What FriendChip and a later Claude session need to work on someone's experiments, in the order a new
user makes it. Each item is the **user's** content: lay it out and ask, and never fill it from names.
The tool's own rules are in the wiki pages named below; quote them.

| # | What | Where | Made by | Read by |
|---|---|---|---|---|
| 1 | System description | `lab-biology.md`, in the lowest directory above every experiment it covers | you and the user, by interview (`system-description.md`) | every later session, before interpreting |
| 2 | Sample sheet | `<experiment>/Metadata.txt` | the user (you can draft it from their answers) | FriendChip: factors, roles, the grouping axis |
| 3 | Strain table (optional) | `<experiment>/strains.csv` | the user | FriendChip: per-strain properties as factors |
| 4 | Experiment config | `<experiment>/friendchip_config.json` | `friendchip configure` (the webapp), never by hand | FriendChip |
| 5 | Experiment record | `<experiment>/Experimental details.txt` | the user, from their lab book | people and later sessions; FriendChip does not read it |
| 6 | Study registry | `<studies root>/<study>/friendchip_study.json` | `friendchip study sync`; the user adds exclusions | `aggregate`, `growth-database`, `study status` |
| 7 | Corpus overview (optional) | a workbook or table beside the studies | regenerated from the tree, plus the user's judgement columns | people |

Do them in this order: the system description first, because its answers fill the sheet.

## 1. The system description

See `system-description.md`: where it lives, the interview, the template.

## 2. `Metadata.txt`: one row per position

Contract: `wiki/Experiment-Factors.md` in the FriendChip checkout. The parts a new user needs:

```
Position;Species;Culture;Channel;Medium;Antibiotic;Antibiotic_uM;Replicate
01;Strain A + Strain B;Type A + Type B;Green + Red;Medium 1;Drug;0;1
02;Strain A + Strain B;Type A + Type B;Green + Red;Medium 1;Drug;5;1
```

- `;` or `,` delimited. `Position` is the only required column; **every other column becomes a
  factor under its own name**.
- **One row per position, always.** Two strains in one chamber are packed into one value with
  `" + "` (space, plus, space), never a bare `+`, which can occur inside a real name.
- **Packed columns pair by order**: the i-th `Species` entry is the i-th `Culture` entry and the
  i-th channel; a column with one value applies to every strain. A count that disagrees is
  never guessed: the run warns with the position, the column and both counts (kept in `factors.json`
  `warnings`), and that position gets no per-channel value for that column. If the column is `Species`, `Culture` or `Channel`, the position also gets no cell
  identity (its channels are labelled by fluorophore), and `friendchip validate` reports that as
  an error with the fix.
- Columns both strains share (`Medium`, `Carbon`, `Antibiotic` or `Inducer` and its dose,
  `Temperature`, `Replicate`, `Date`) are never packed; a `" + "` inside one is part of the name.
- A quantity and its magnitude: `<Quantity>` + `<Quantity>_<unit>` (`Antibiotic` /
  `Antibiotic_uM`). A factor is numeric only if every value parses as a number, and only a
  numeric, varying factor bound as the dose (`analysis.factors.dose`) with a zero level gets
  dose-response fits.
- **Never name a column `Sample` or `Treatment`.** Either header marks the old sheet layout, so the
  whole sheet goes to the legacy reader with no error: packed columns are not expanded per channel.
- **`Culture` holds each strain's role.** FriendChip recognises `Prototroph` and `Auxotroph`
  (a donor/receiver pair gets the extra `interface_<R>um` scope); any other word is a cell type of
  its own, with its own colour. Ask the user what to call their roles; don't map their system onto
  those two words unless it really is that relation.
- `examples/Metadata.txt` in the checkout is a minimal valid sheet.

Draft it from the user's answers (positions, what varies by position, which strain is in which
channel), show it, and let them save it. Then `friendchip validate --config …` reads it back.

## 3. `strains.csv` (optional)

Properties of a **strain**, not a position, declared once and keyed by the sheet's `Species`
value **verbatim** (the label is never parsed):

```csv
label,species,strain,genotype,trophic_status,resistance,fluorophore
Strain A,<species>,A,<genotype>,<role>,<sensitive|resistant>,<fluorophore>
```

Every column becomes a factor you can group by. An unregistered label is an error. Use it when
properties vary independently of role (the system description says which).

## 4. The experiment config

```bash
pixi run -e bioio friendchip configure --source-dir <exp> --init-only     # first experiment
pixi run -e bioio friendchip configure --source-dir <exp> --template <other>/friendchip_config.json --init-only   # the Nth
pixi run -e bioio friendchip configure --config <exp>/friendchip_config.json   # the webapp: hand this step to the user
```

`--init-only` writes a NEW config and exits: it reads the raw file's positions, channels, pixel
size and frame interval, starting from the defaults or, with `--template`, from another
experiment's analysis settings. It refuses when a config already exists. Plain `configure` reads
nothing from the raw file (the webapp's Scan and Detect buttons do) and starts the webapp, which
blocks until the user finishes in the browser, so do not run it as an unattended step. With only TIFFs
and no raw file, `friendchip import-tiffs` writes the config instead (`wiki/Guide-Start-from-TIFF-Files.md`).
A config
is only ever written at
`<exp>/friendchip_config.json`, by FriendChip. The design decisions in it, each set in the webapp
(read each key's meaning from `describe --json` → `parameter_help`: an entry's `text` says what
the setting does and its `why` why it is there, which is what to tell the user before asking):

| Decision | Keys | Ask the user |
|---|---|---|
| Channel names | `acquisition.channel_names` | what each fluorescence channel is called (never a microscope filter label) |
| What fluorescence means | `acquisition.fluorescence_is_expression`, `acquisition.nonfluorescent_strain` | does each colour mark a strain, or report a gene in every cell? Does one of the strains have no colour? Every later stage depends on the answer |
| Time segments | `splits.split_ranges` (analysis windows), `movies.timelapse_labels` (the condition timeline) | when each condition started, by frame; which frames to analyse in each |
| What is compared | `analysis.factors.group_by`, `dose`, `dose_splits` | which factor is the treatment; in which segments the dose applies |
| Positions left out | `growth_analysis.excluded_positions` (each with a `reason`); `acquisition.reporter_excluded_positions` for a reporter reading alone | which chambers failed, and why |
| Grouping above the pair | `general.experiment_group` | which question this experiment belongs to, if the folder name does not say |
| Crop / stabilisation regions | the Crop/Stab tab | (needs the exported TIFFs: run `bio2tiff` first) |

## 5. `Experimental details.txt`: the experiment's record

What was done and what happened, beside the data, for people and later sessions. FriendChip does
not read it. Draft it from the user's lab book and their answers; every line names its source.

```
# <date> <experiment>: record
## Acquisition: microscope, objective, interval, duration, positions, channels, raw file
## Set-up: strains, inoculation, media and the clock time/frame of each switch, treatment per position
## What happened: incidents with frame and position (bubbles, drift, empty or failed chambers)
## Decisions: exclusions and their reason (and whether they are in excluded_positions), deviations
## Processing notes: anything specific to this experiment, pointing to where it is recorded
## Sources: lab-book page + date, or "<user>, <date>"
```

Point to what the tool already records (frame times, splits, the config); don't copy it. Where the lab book and the data disagree, ask the user; don't fix either side.

## 6. Studies: which experiments are replicates

```bash
pixi run -e bioio friendchip study sync --studies-root <studies root> --instruments "<raw root>/*" # dry run
pixi run -e bioio friendchip study sync --studies-root … --instruments … --apply
```

One registry per group of experiments, built from **include globs**, so a new date joins with no
edit. The only hand-written part is `exclude`: path → **reason**. Contract: `wiki/Command-study.md`.

## 7. A corpus overview (optional)

Once there are many experiments, a table with one row per experiment helps: what is processed
(re-derived from `friendchip status`, never kept by hand) beside the user's judgement (usable or
not, and why). Regenerate the derived columns each time and carry only the judgement columns
forward.

## After setting up

Process the experiment (`workflows.md` → *Process a new experiment end to end*), look at the
montage, then read results against `lab-biology.md`. When the user corrects an interpretation,
update `lab-biology.md` in the same turn.
