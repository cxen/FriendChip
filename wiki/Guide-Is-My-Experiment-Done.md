# Guide: Is My Experiment Done

**Commands:** `status`, `montage-review` · **Env:** `bioio`

An experiment is done when three things hold, in this order: every stage finished and verified what
it wrote; `data_quality`'s verdict says the growth tables match the segmentation; and someone has
looked at the cells behind the most extreme growth rates and recorded the look. Each check answers
a question the one before it cannot, so a pass on one says nothing about the next. This guide
takes them in turn.

## Before you start

The pipeline has run ([[Guide Process a New Experiment]]). The commands here only read, except
`montage-review --sheet` and `--record`, which write the review's own two files, and
`cleanup --apply`, which removes what a killed run left behind. Set the config path once:

```bash
CFG=<exp>/friendchip_config.json
```

## 1. Did every stage finish?

```bash
pixi run -e bioio friendchip status --config $CFG
```

One row per stage, with what its own report says. What to do about each word:

| Status | It means | Do |
|---|---|---|
| `ok` | finished, and its check of its own outputs passed | nothing |
| `running` | still running on this machine | wait |
| `partial` | finished, but its check found gaps; the message says which | read the stage's log in `Logs/`, fix the cause, re-run the stage |
| `failed` | exited with an error | read the log, fix the cause, re-run the stage and the ones after it |
| `never finished` | started and stopped without a result, most often killed for lack of memory | run `friendchip cleanup --config $CFG --apply`, then re-run the stage |
| `unknown` | started on another machine, which this one cannot ask | check on that machine |

`status` exits 0 only when every stage reads `ok` or `running`. Under the table it adds warnings
that never change the exit code. Two of them mean a re-run: a stage **built on incomplete input**
(it succeeded, but read a stage that did not) and a stage of a **stale generation** (it ran before
the outputs it reads changed again). Re-run what they name; after an analysis setting changed,
[[Command reanalyse]] re-runs every analysis in order.

## 2. Does `data_quality` trust the tables?

`data_quality` checks every growth table against the masks and tracks it was computed from, and
writes one verdict per experiment, `data_quality_verdict.json`, in
`Growth_rates_analysis/whole_chamber/data_quality/`:

- **TRUSTWORTHY**: the per-cell columns agree with the segmentation and tracking on every job it
  was asked to check. Go on. `status` says nothing.
- **REVIEW NEEDED**: a check failed, or a job or a whole split produced no result. `status` says so
  and names the jobs and splits with no result. A missing result usually has a cause outside the
  data (a crash, a full disk): fix it and re-run `data_quality`. A failed check names its block in
  the verdict file (each block has a `pass`): read [[Analysis Data Quality]] → *How to interpret*
  for what each one means.

Until the verdict is TRUSTWORTHY, the cross-experiment statistics leave this experiment out, so a
verdict left at REVIEW NEEDED quietly removes a replicate from every study it belongs to.

## 3. Has someone looked at the cells?

TRUSTWORTHY certifies the tables against the segmentation, not the segmentation against the cells.
Two cells merged by the segmentation, or a track that hops from one cell to its neighbour, pass
every automatic check and show up only as an unusually high or low growth rate. So `data_quality`
draws filmstrips of cells from every channel in every split, mostly those with the most extreme
rates, and
`status` asks for a look at them until one is recorded:

```bash
pixi run -e bioio friendchip montage-review --config $CFG            # 1. list the strips and what to look for
pixi run -e bioio friendchip montage-review --config $CFG --sheet    # 2. write the sheet montage_review.csv
# 3. open each strip's PNG; write real, artefact or unsure in its row
pixi run -e bioio friendchip montage-review --config $CFG --record --reviewer "<your name>"
```

For each strip, ask: does the outlined object do what its growth rate says? `real` when one cell is
outlined well in every frame; `artefact` when the outline jumps to a neighbour, covers two cells end
to end, or sits on a gap or the chamber edge; `unsure` when you cannot tell, with a note.
[[Command montage-review]] → *How to judge a strip* has the full guide and examples. One of each:

![A real strip: one cell lengthening to division, the outline following it](images/montage-review-real.png)

![An artefact: an outline over two cells end to end, then on one shorter cell](images/montage-review-artefact-two-cells.png)

Write a verdict only for a strip you have opened. A review takes a few minutes.

## How to interpret

The experiment is done when `status` exits 0, the verdict is TRUSTWORTHY and the montage review is
recorded. What each does not tell you:

- **`ok` is not "right".** It says the stage wrote what it should have; it says nothing about the
  cells.
- **TRUSTWORTHY is not "the cells are right".** It certifies the tables against the segmentation.
- **The review changes no number.** It is a record that someone looked. Several `artefact` verdicts
  in one channel mean that channel's fastest or slowest rates are partly errors: trust its median
  more than its spread and its tails. An artefact of a kind the montage page does not describe is
  worth reporting as an issue.

A re-run of `data_quality` that draws other strips makes the review stale, and `status` asks again.

## Next step

[[Guide Read the Headline Result]]: what the growth figures say.

## Reference

### Reference pages

- [[Command status]]: every status word, the warnings under the table, `--json` and the exit code.
- [[Analysis Data Quality]]: each check behind the verdict, and what TRUSTWORTHY does not cover.
- [[Command montage-review]]: the verdicts, examples, the sheet's columns and the record.

### Where the files are

| File | Path in the experiment folder |
|---|---|
| a stage's report | `.friendchip/reports/<stage>.json` |
| a stage's log | `Logs/` |
| the verdict | `Growth_rates_analysis/whole_chamber/data_quality/data_quality_verdict.json` (one per split in `<split>/` too) |
| the montage strips | `Growth_rates_analysis/whole_chamber/data_quality/[<split>/]data_quality_montage/<Channel>/` |
| the review sheet and record | `montage_review.csv` and `_montage_review.json`, in `Growth_rates_analysis/whole_chamber/data_quality/` |
