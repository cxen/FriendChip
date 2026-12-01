# Guide: Compare Doses and Replicates

**Stages:** `growth_significance`, `growth_model` · **Commands:** `aggregate`, `growth-significance-multi`, `growth-model` · **Env:** `bioio`

The headline figure shows the growth rate at each level of what the experiment varies. This guide
takes the next three questions: do the levels differ within one experiment, what dose-response
curve fits them, and does the difference hold across independent experiments. Each answer has its
own unit of replication, and mixing them up is the commonest way to overstate a result.

## Before you start

- Each experiment is done and its verdict TRUSTWORTHY ([[Guide Is My Experiment Done]]), and you
  have read its headline figure ([[Guide Read the Headline Result]]).
- The sample sheet binds the grouping factor (the column the levels come from) and, for a dose
  response, a numeric dose with a zero level ([[Experiment Factors]]). A categorical factor (a
  medium, a strain pairing) gets every comparison except the dose-response fit.
- As everywhere, each split is analysed on its own.

| Question | Unit of replication | Output |
|---|---|---|
| Do the levels differ in this experiment? | the position (chamber) | `growth_significance` |
| What dose-response curve fits, and what is its half-inhibition dose? | the position, or the experiment in a study | `growth_model` |
| Does the effect hold across experiments? | the acquisition (one date on one microscope) | `aggregate`, then `growth-significance-multi` and `growth-model` |

## 1. Do the levels differ within one experiment?

`growth_significance` runs in the pipeline and in `reanalyse`. Its files are in
`Growth_rates_analysis/whole_chamber/significance/<split>/`. Open first, for each channel:

```
vs_<axis>_<channel>_all_windows_whole_chamber_<split>.png
```

a box and the positions' points at each level, with **letters** above the boxes: two levels that
share no letter differ (Tukey's test); levels that share a letter cannot be told apart. Then:

- `anova_results_all_windows_whole_chamber_<split>.csv`: whether the levels differ at all (`p`).
- `effect_sizes_eta2_all_windows_whole_chamber_<split>.csv`: how much of the variation the levels
  explain (η²). A significant test with a small η² is a real but small difference.
- `dunnett_<channel>_all_windows_whole_chamber_<split>.csv`: each dose against the zero dose, on a
  numeric dose axis.

Each position contributes one mean, so the test asks whether the levels differ by more than
chambers at the same level differ from each other.

## 2. What dose-response curve fits?

`growth_model` fits the Greulich inhibition model to each channel's growth, normalised to its
zero-dose mean, in the splits that carry the dose. Its table is in
`Growth_rates_analysis/whole_chamber/growth_model/<split>/`,
`greulich_model_results_all_windows_whole_chamber_<split>.csv`, one row per channel. Read, in order:

1. `status`: `fit ok`, `unconstrained` (provisional), or why the fit was refused. A refused fit is
   a verdict on the model, not a failure: the monotone inhibition model does not describe that
   channel's points (for example, growth that rises again at a higher dose).
2. `half_inhibition_dose`: the dose at which the curve falls to half the zero-dose rate, with its
   95% interval. This is the potency; the `IC50` column is the model's scale parameter, not the
   dose that halves growth.
3. `half_inhibition_dose_extrapolated`: `true` when that dose lies past the highest dose tested.
   It is then an extrapolation of the curve, not a measurement.

The fit figure, `greulich_model_fit_all_windows_whole_chamber_<split>.png`, shows the curve over the
per-dose means. On doses chosen to slow growth rather than stop it, a minimum inhibitory
concentration is usually not reached: [[Analysis Growth Model]] → *How to interpret* says how to
read the MIC columns then.

## 3. Does it hold across experiments?

One experiment is one biological replicate: its chambers share a chip, a medium and a day. A claim
that generalises needs several acquisitions, pooled with their identity kept:

```bash
pixi run -e bioio friendchip aggregate --base-dir <study>        # one folder of dated experiments
pixi run -e bioio friendchip growth-significance-multi --base-dir <study>
pixi run -e bioio friendchip growth-model --base-dir <study>
```

`aggregate` writes `<study>/unified_growth_data.csv`. `growth-significance-multi` collapses each
acquisition's positions to one value per level and fits, per cell type, growth against the level
with the acquisition as a block, so day-to-day differences do not count as error. The level term is
the result; the acquisition term is bookkeeping. `growth-model --base-dir` fits the dose response
over the acquisitions, its error bars across dates. An experiment whose `data_quality` verdict reads
REVIEW NEEDED is left out of both, and named. When the same strains were imaged on more than one
microscope, a study registry gathers their folders: [[Command study]].

## How to interpret

1. **Use the unit the question needs.** Positions answer "in this experiment"; acquisitions answer
   "in general". A difference significant across positions of one experiment can vanish across
   acquisitions, and is then a property of that day.
2. **Read the effect size and the interval, not only p.** With a few positions per level, a large
   effect can fall short of significance and a tiny one can pass.
3. **Compare both rates.** A result in the headline (all windows) rate and not in the positive-only
   rate points at a stopped or shrinking part of the population, not at slower growth.
4. **Check what the gates left out.** Chambers with too few cells, and positions you excluded, are
   not replicates; every statistic leaves them out and names them (the replicate gate, under
   *Reference*). Fewer positions than you seeded means less power, not a different answer.
5. **Groups are cell types.** In a study, a strain is pooled by its role from the sample sheet,
   never by its fluorophore, so an experiment imaged with the colours swapped still counts for the
   right strain.

## Next step

- To see how growth depends on the other strain's distance, read [[Analysis Radius Correlation]].
- To explore any of these tables interactively, install a notebook: [[Command explore]].

## Reference

### Reference pages

- [[Analysis Growth Significance]]: every test, file and column of one experiment's statistics.
- [[Analysis Growth Model]]: the Greulich model, its intervals, the MIC and every refusal.
- [[Command aggregate]]: building the cross-experiment table.
- [[Command growth-significance-multi]]: the replicate-aware test's flags and files.
- [[Analysis Two-Way ANOVA]]: the model behind it and how to read its terms.

### File names

Every name above uses the headline rate, `all_windows`; the positive-only twin replaces it with
`positive_only`. `<axis>` is the grouping factor's file-name token (`cm` for a factor named `Cm`),
`<channel>` the channel. An
interface scope writes the same files under its own folder, its scope in place of
`whole_chamber`. On an experiment without splits, the `<split>/` folder and the `_<split>` ending
are absent.

### The replicate gate

| Key | Default | What it sets |
|---|---|---|
| `growth_analysis.min_cells_per_frame` | 20 | the fewest cells (median over frames) a position × channel needs to count as a replicate |
| `growth_analysis.excluded_positions` | blank | positions you leave out of every statistic, each with a reason |

In a co-culture, in a split that carries the dose, a position whose prototroph or auxotroph falls
below the cell threshold leaves every statistic with both strains.
