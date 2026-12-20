# The stored frames of `check-masks`

What `scripts/check_masks.py` segments and compares with
(`pixi run -e omnipose check-masks`; its docstring says why and when).

| File | What it holds |
|---|---|
| `frames.npz` | three frames (1, 14 and 27) of three channels (`Phase`, `Green`, `Red`), 160 x 250 px, uint16 |
| `reference.npz` | the recorded result: every mask the segmentation stage writes for them, and the versions, settings, network weights and hardware that made it |

**Where the frames come from.** FriendChip's own demo recording, one chamber of a
two-strain co-culture ([`examples/README.md`](../../examples/README.md); published at
https://doi.org/10.5281/zenodo.22143075 under CC BY 4.0). They are what the
segmentation stage hands Omnipose, not raw camera frames: exported with the demo's config (contrast stretched),
stabilised and cropped to the config's rectangle by the stage's own functions, then cut
to rows 0-159 and columns 0-249 of that crop: the chamber wall, a gap and both strains,
and wider than the 224 px tile Omnipose cuts an image into, so the joining of tiles is
checked too. They are stored so the check needs neither the 170 MB recording
nor a second environment to read it. Nothing rewrites them.

`reference.npz` is written only by `check-masks --record`.
