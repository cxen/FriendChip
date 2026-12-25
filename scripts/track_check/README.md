# The stored masks of `check-tracks`

What `scripts/check_tracks.py` tracks and compares with
(`pixi run -e tracking check-tracks`; its docstring says why and when).

| File | What it holds |
|---|---|
| `masks.npz` | the cell masks of 27 consecutive frames (1 to 27, 5 min apart) of the two strains (`Green`, `Red`), 364 x 454 px, uint16 |
| `reference_gpu.npz` | the recorded result on the GPU: for every frame, each cell and the cell it is linked to in the frame before (0 for none), and the versions, settings and hardware that made it |
| `reference_cpu.npz` | the same on the CPU |

**Where the masks come from.** FriendChip's own demo recording, one chamber of a two-strain
co-culture ([`examples/README.md`](../../examples/README.md); published at
https://doi.org/10.5281/zenodo.22143075 under CC BY 4.0): the whole movie, exported and
segmented with the demo's config. They are not the masks of `check-masks`
(`scripts/mask_check/`), whose three frames are far apart in time: a link needs the frame
before. They are a fixed input, so nothing rewrites them, and a new recorded result for
`check-masks` does not change them.

The two references are written only by `check-tracks --record`, one per device.
