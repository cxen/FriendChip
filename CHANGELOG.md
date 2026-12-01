# Changelog

All notable changes to FriendChip are documented here.

---

## [Unreleased]

## [1.0.3] — 2026-12-01

### Highlights

- **Two internal references are gone from the code's documentation**: an internal tracker
  reference and a folder name from the maintainers' storage, which an older check missed.
- **One documentation example** now uses the wiki's placeholder names.
- **No change to the pipeline.** Outputs, commands and settings are as in 1.0.2.

### Fixed

- **The release's leak check catches a tracker id glued to a word by an underscore**, which it
  missed before.

## [1.0.2] — 2026-12-01

### Highlights

- **The Image Analysis Applet's author is credited where you first look.** The README's opening
  and the wiki's home page name Abhishek Vaidyanathan, whose Applet FriendChip builds on.
- **The Zenodo record lists him as a contributor** from this release on.
- **No change to the pipeline.** Outputs, commands and settings are as in 1.0.1.

### Changed

- **`.zenodo.json` describes the Zenodo record of each release**: title, creator,
  licence, keywords, the example dataset as a supplement, and the Applet's author as a
  contributor, which `CITATION.cff` has no field for.

## [1.0.1] — 2026-12-01

### Highlights

- **FriendChip has a working DOI.** Every release is archived on Zenodo; cite
  https://doi.org/10.5281/zenodo.24727731, which always resolves to the latest version.
- **The example dataset is citable on its own**: https://doi.org/10.5281/zenodo.22143075.
- **No change to the pipeline.** Outputs, commands and settings are as in 1.0.0; updating
  only refreshes the citation.

### Fixed

- **The DOI in `CITATION.cff` and the README badge resolves.** 1.0.0 named a DOI
  that was reserved for the code and never published; it now names the release archive's
  concept DOI, and the reserved DOI is the example dataset's (`examples/README.md`).

## [1.0.0] — 2026-12-01

### Highlights

- **First public release.** FriendChip turns a microfluidic timelapse of bacteria (`.lif` or
  `.nd2`) into single-cell growth rates: it exports the frames, stabilises and crops each chamber,
  segments and tracks the cells, rebuilds their lineages and measures how fast each cell grew and
  where in the chamber.
- **One config per experiment.** The webapp (`friendchip configure`) writes it, a generated script
  runs every stage in order, and every output lands beside the raw data.
- **Sized to your machine.** Segmentation (Omnipose) and tracking run on an NVIDIA GPU when there
  is one and on the CPU when there is not; each stage measures the free memory and cores first.
- **Monocultures and co-cultures.** With two strains, each cell's growth is read against how much
  of the partner strain is around it, over the whole chamber and at the interface, each scope in
  its own folder and each medium period analysed on its own.
- **Grouped by your sample sheet.** Statistics, dose-response fits and figures group by whatever
  varies across positions (a dose, a medium, a strain pairing), and every experiment gets a
  data-quality verdict and a montage of its cells to look at.
- **Across experiments.** `friendchip study` names the experiments that belong together;
  `aggregate` and `growth-database` pool them, and `explore` installs marimo notebooks to read
  them.
- **Three pixi environments** (`bioio`, `omnipose`, `tracking`) on Linux and macOS (Apple Silicon);
  `pixi run -e bioio smoke` checks an install.

This is the first release published here. The wiki documents every stage, command and setting.

[Unreleased]: https://github.com/cxen/FriendChip/compare/v1.0.3...HEAD
[1.0.3]: https://github.com/cxen/FriendChip/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/cxen/FriendChip/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/cxen/FriendChip/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/cxen/FriendChip/releases/tag/v1.0.0
