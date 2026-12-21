# Command: `import-tiffs`

> Task-first guide: [[Guide Start from TIFF Files]].

Bring a folder of TIFFs into an experiment, for a recording whose `.lif` or `.nd2` file is gone.

```bash
pixi run -e bioio friendchip import-tiffs --config <exp>/friendchip_config.json --from <tiffs> \
  --pattern "{pos}/{channel}/t{frame}.tif" --pixel-size-um 0.13 --interval-min 5 --dry-run
```

## When to use it

- **You have TIFFs and no raw recording.** With the raw file, use `bio2tiff`
  ([[Pipeline Stage Commands]]): it also reads the pixel size, the channel names and the time of
  every frame.
- **You added or replaced TIFFs** in a folder you imported before: run it again.

## Do this

1. Run it with `--config` and `--from` alone. It prints some names and the patterns that fit.
2. Add `--pattern`, a `--channel` for each name it cannot tell, and `--dry-run`. Read the mapping.
3. Run it again without `--dry-run`.

Or in the webapp: open **Import TIFFs** on the Bio2TIFF page, fill in the folder and press **Preview
mapping**. With no pattern it lists the ones that fit, each a button. The mapping is the one
`--dry-run` prints, and nothing is written. **Import and export** then writes that mapping and runs
the export.

## Next step

Draw the crop and stabilisation rectangles ([[Guide Draw Crop and Stabilisation Rectangles]]), then
follow [[Guide Start from TIFF Files]] from step 4.

## Reference

### Flags

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--config <path>` | path | none | The experiment's `friendchip_config.json`; created if it does not exist, in a folder that does. |
| `--source-dir <path>` | path | none | The experiment folder, instead of `--config`. |
| `--from <folder>` | path | required | The folder holding the TIFFs, subfolders included. Only read. |
| `--pattern "<pattern>"` | text | the last import's | How a file is named inside that folder. Without one, the command prints the names and the patterns that fit, and stops. |
| `--channel <raw>=<name>` | text, repeatable | none | What a channel in the names is, `--channel w1=Phase`. Saved as `acquisition.channel_names`. |
| `--leave-out <name>` | text, repeatable | none | A position (`Pos03`, or as in the names) or a channel (as in the names) not to import. Commas separate several. |
| `--pixel-size-um <n>` | number | the last import's, else the files' | Micrometres per pixel. Refused when nothing says it, and when it is not a number above 0. |
| `--interval-min <n>` | number | the last import's, else the files' | Minutes between two frames. Refused when nothing says it, and when it is not a number above 0. |
| `--name <text>` | text | the folder's name | What the exported files are called after. |
| `--dry-run` | flag | off | Print the mapping and write nothing. Exit code 1 when something would be refused. |
| `--json` | flag | off | With `--dry-run`: the whole mapping as JSON on standard output. |
| `--force` | flag | off | Export every image again. Use it after changing an image without changing its name. |

### The form in the webapp

Each box is labelled with the flag it stands for, because the messages are the command's own and
name the flags. `--name` and `--force` have no box: run the command for those.

- **Import and export** works only for the mapping on screen. Change a box and you preview again.
  If the folder no longer gives that mapping, the import is refused and shows the new one.
- While a TIFF extraction started from the page is running, you can preview but not import.
- If the settings cannot be saved, the `.tiffset` is not left behind either.

### How a name is read

| Part | Matches |
|---|---|
| `{pos}` | the position |
| `{channel}` | the channel. Leave it out when each file holds all channels |
| `{frame}` | the frame number. Leave it out when each file is a whole timelapse |
| `{z}` | a slice number. More than one slice is refused |
| `{any}` | anything that does not matter |

A part used twice has to match the same text both times. `.tif` and `.tiff` are the same, in
capitals or not.

- **Positions** keep the number in their name (`s3` becomes `Pos03`). Numbers that start at 0 all
  move up by one. Names without a number of their own become 1, 2, 3 in order.
- **Frames** keep their number, so a movie cut at frame 200 stays at 200. Numbers that start at 0
  move up by one, and numbers with a common step (minutes: 0, 5, 10) become 1, 2, 3. The mapping
  says which.

### What it writes

| Where | What |
|---|---|
| `<exp>/<name>.tiffset` | which file is which position, channel and frame. It stands in for the raw recording from then on |
| `<exp>/friendchip_config.json` | positions, channels and their names, pixel size, frame interval. Importing the same images again keeps the position groups, frame ranges and channels you set since |
| `<exp>/Tiff/` | the images, copied by the `bio2tiff` export, with its records |

The frame times go into `Tiff/_frame_times.json` only when the files are OME-TIFF timelapses that
record them. Otherwise the constant interval is used.

### What it refuses

Nothing is written while one of these holds, and the message names the files:

- two files for one position, channel and frame;
- a frame missing from phase contrast, unless you `--leave-out` the position. Another channel may
  have fewer frames: those are recorded as not acquired;
- a colour image, a z-stack, or values other than 8- or 16-bit whole numbers;
- images of different sizes in one position;
- a channel nobody named, or two channels given one name;
- an experiment folder that already has a raw recording, or a `Tiff` folder filled from elsewhere.

Sizes are checked on the first and last image of each channel. One that differs in between fails its
position in the export, by name.
