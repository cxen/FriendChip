# Contributing to FriendChip

## Contributing

Thank you for wanting to improve FriendChip. Outside contributions go through **issues**:

- **Open an issue** on the repository's issue tracker for a bug, a wrong or unclear page, or a
  proposed change, and before starting anything large. A patch or a branch link in the issue is
  welcome: it is the clearest way to show what you mean.
- **A pull request cannot be merged directly.** When a change is accepted, the maintainer
  re-applies it and it appears in the next public release. So please open an issue rather than
  a pull request; this is how the project is published, not a judgement on your change.
- **Licence.** FriendChip is released under the MIT licence ([`LICENSE`](LICENSE)). By
  contributing, you agree that your contribution is licensed under the same terms.

Checks you can run on a public checkout before proposing a change:

```bash
pixi run -e bioio smoke                # the package imports, the CLI starts, one tiny stage runs
pixi run -e bioio lint                 # ruff check
pixi run -e bioio typecheck            # ty check src/
```

and, for a change to what a stage does, a run on the sample experiment:
[`examples/README.md`](examples/README.md) says how to fetch it and which commands to run. The
maintainers' test suite is not part of the public copy; the smoke test is its check that an
install works.

**Adding or removing a dependency** (in `pixi.toml`, `pyproject.toml` or a notebook template's
script header) also adds or removes its line in section 5 of
[`THIRD_PARTY_NOTICES`](THIRD_PARTY_NOTICES), with the licence the package itself declares (its
conda metadata in `pixi.lock`, or its wheel's metadata).

## Numbered invariants

Comments, docstrings and test names cite these by tag (`[INV-11]`, `[INV-21]`, ...). Each live
invariant has at least one regression test in the maintainers' test suite, which is not part of
the public copy; the maintainers' copy of this table names each test in a column of its own. A
retired number is kept so an old citation still resolves, and is never reused. A rule in the
suite holds this table to the maintainers' engineering contract, so the two cannot drift, and
checks that every test the maintainers' copy names exists.

| # | Invariant |
|---|---|
| [INV-01] | `save_config` always writes `last_updated` (UTC ISO 8601), atomically (a temp file, then `os.replace`). |
| [INV-02] | A config is only ever written to `<source_directory>/friendchip_config.json`: the CLI refuses any other path and `save_config` raises; a relative `source_directory` is relative to the config file's own directory, and a relative spelling the file holds is kept. |
| [INV-03] | The webapp refuses to save when `config_path` does not match `source_directory`, and restores the in-memory config. |
| [INV-04] | Bio2TIFF writes only `Tiff/PosNN/<Channel>/<file>.tif` under the source directory, plus its two records at the `Tiff/` root (`_bio2tiff_export.json`, `_frame_times.json`). The layout is immutable. |
| [INV-05] | *(retired)* Crop and stabilisation once wrote their regions to sidecar files (`crop.json`, `stabilisation.json`); the regions are now read from the config and applied on the fly, and only the computed shifts are cached. |
| [INV-06] | A position's crop and stabilisation rectangles do not overlap and lie inside the frame: the webapp rejects either, and `denoising`, `segmentation`, paired `optical_flow`, `movies` (every layout and the raw-file source), `lineage` and `data_quality` refuse the position at use (an unknown frame size is not a refusal), as they refuse a chamber whose crop overlaps another chamber's of its image. On a turned image a rectangle must also stay off the corners the turn leaves empty, an unreadable angle refuses the position, and so does a turned image with no crop rectangle. |
| [INV-07] | `src/` never imports code from outside the repository. |
| [INV-08] | `apply_config_patch` deep-merges only the keys it is given. |
| [INV-09] | Bio2TIFF position-group names come from the file's own metadata (Mark-and-Find, ND2 scenes), never a `GLOBAL` placeholder. |
| [INV-10] | The webapp rejects a second concurrent Bio2TIFF run (HTTP 409). |
| [INV-11] | A stage's `verify_*` checks exactly the scope its `run()` produces, through one shared `_resolve_jobs(config, *, test)`. |
| [INV-12] | No runner that builds a `ThreadPoolExecutor` uses `matplotlib.pyplot`. |
| [INV-13] | Worker pools size through `_n_workers` (floored at 1); no `os.cpu_count()` worker arithmetic outside the shared runner helpers (segmentation's half-core CPU heuristic excepted). |
| [INV-14] | A GPU-submitting runner calls `_apply_worker_caps` in the worker, which caps real VRAM through `_cap_worker_vram` before the model loads. |
| [INV-15] | Both multi-process backends start workers with `spawn`, never `fork` (which would copy the parent's live CUDA context). |
| [INV-16] | GPU runners size through `_plan_gpu_execution`, which derives concurrency from free VRAM; `compute.max_gpu_jobs` is only a ceiling. |
| [INV-17] | `_apply_worker_caps` also pins each GPU worker's CPU threads (cores divided by jobs), so co-scheduled workers do not oversubscribe the CPU. |
| [INV-18] | `_plan_gpu_execution` bounds concurrency by host RAM too (the least of VRAM, cores and RAM), honouring `compute.ram_headroom_frac` and `compute.ram_reserve_gb`. |
| [INV-19] | CPU thread pinning binds twice: `run_jobs_parallel` caps each multi-process CPU job's threads in the worker, and sets the thread variables around the spawn, because OpenBLAS reads them at import. |
| [INV-20] | Sizing reads the allocation (SLURM, cgroup, CPU affinity), not the node: within the shared runner helpers `os.cpu_count(` appears only in `allocation.py`, and every sizer goes through its ceilings. |
| [INV-21] | "Already done" is decided from a manifest inside the output directory, validated against disk (count, parameters, input fingerprint), never from a sibling checkpoint or presence alone; no runner reads `.friendchip/reports/` to decide work. |
| [INV-22] | A figure never names a factor the experiment is not grouped by: with an axis declared, wording for the default drug axis on another axis raises in `_apply_plot_style`, and the axis is cleared between stages. |
| [INV-23] | A runner change is verified only once its outputs have been walked on real data (by the maintainers' output-tree audit, optionally against a baseline) and a sample of its figures looked at; a missing output needs a stated reason. |
| [INV-24] | A runner that accepts `test=` writes under `Verifications/`, or carries a `test-output-exempt: <reason>` comment (`accessory_masks`, which writes in place by contract). |
| [INV-25] | A worker death costs one job, and the driver can say which; an exited worker gets a grace period to drain its result before its job counts as failed. Only the shared parallel layer starts a process. |
| [INV-26] | A newly processed experiment is reported done only after its `data_quality` montage has been looked at (the lowest- and highest-growth strips of every channel in every split) and the look recorded with `friendchip montage-review`; `friendchip status` warns until it is. |

## Continuous integration

`.github/workflows/ci.yml` lints, type-checks and smoke-tests the `bioio` environment on
every push and pull request to `main`, on GitHub-hosted runners. `ci-macos.yml` runs the
same on macOS, started by hand. `cold-install.yml` installs each environment from nothing
once a week, which a run restoring a cached environment cannot check. `demo-e2e.yml` runs
the whole pipeline on the demo dataset (on the CPU, one job per environment) weekly and on
every release, and checks each strain's growth rate against the recorded one.
