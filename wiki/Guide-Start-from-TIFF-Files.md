# Guide: Start from TIFF Files

**Commands:** `import-tiffs`, `configure`, `status` · **Envs:** all three

FriendChip normally exports its TIFFs from the microscope's `.lif` or `.nd2` file. If you have only
TIFFs, use `friendchip import-tiffs`. The command reads the position, the channel and the frame from the
file names and sets the experiment up. It then copies the images to where the export would have put them,
and every later step runs as usual.

Use the raw file if you still have it. The raw file also records when each frame was taken, the pixel size
and the channel names. With TIFFs you often have to state and check these yourself.

## Before you start

- **Two folders.** One for the experiment, holding the sample sheet (`Metadata.txt`), and one for
  your TIFFs. The TIFF folder may be inside the experiment folder or anywhere else. Your TIFFs are
  copied, never changed or moved.
- **Know three facts**: the pixel size in micrometres, the minutes between frames, and which channel
  in the file names is which. The command asks for the first two unless the files say them.
- **Uncut images.** Drift is measured on a part of the image outside the chamber. A TIFF already cropped
  to the chamber does not have that part.
- **A phase-contrast channel**, if you can. The cells are outlined on it.

## 1. Say how your files are named

Run the command with the TIFF folder alone. It prints a few names, and any common pattern that fits
all of them:

```bash
pixi run -e bioio friendchip import-tiffs --config <exp>/friendchip_config.json --from <tiffs>
```

A pattern is one file name with the varying parts in braces:

| Your files | The pattern |
|---|---|
| `Pos1/GFP/img_001.tif` | `{pos}/{channel}/img_{frame}.tif` |
| `run7_w2GFP_s3_t12.TIF` | `{any}_w{channel}_s{pos}_t{frame}.tif` |
| `field3.tif`, a whole timelapse in one file | `field{pos}.tif` |

`{any}` is text that does not matter. Leave `{frame}` out when each file is a timelapse, and
`{channel}` out when each file holds all the channels.

## 2. Check the mapping before anything is written

Add the pattern, the channel names and `--dry-run`:

```bash
pixi run -e bioio friendchip import-tiffs --config <exp>/friendchip_config.json --from <tiffs> \
  --pattern "{any}_w{channel}_s{pos}_t{frame}.tif" \
  --channel 1Phase=Phase --channel 2GFP=GFP \
  --pixel-size-um 0.13 --interval-min 5 --dry-run
```

The command prints one line per position and channel: the name each gets, its frames, the number of
images and the first file. Compare these lines with what you know of the experiment. Anything that would
go wrong is listed below the table, and nothing is written until you fix it.

Name the channels by the fluorophore, the same names you use in the sample sheet's `Channel` column,
and the phase-contrast one `Phase`.

## 3. Import

Run the same command without `--dry-run`. The command writes the mapping as `<name>.tiffset` in the
experiment folder, creates or updates the config, and runs the export. The `.tiffset` file then takes the
place of the raw recording: `bio2tiff`, `verify`, `plan` and the webapp's Bio2TIFF page read it. Keep your
TIFF folder where it is, because the `.tiffset` file points to it.

## 4. Draw the rectangles and set the splits

Open the webapp with `pixi run -e bioio friendchip configure --source-dir <exp>`. Draw the crop and
the stabilisation rectangle of each position ([[Guide Draw Crop and Stabilisation Rectangles]]), then
set the timelapse splits and the grouping on **Pipeline Settings**, as in
[[Guide Process a New Experiment]].

Preview one stage and look at the masks in `Segmentation_masks/Verifications/` beside their images.
You want one outline per cell:

```bash
pixi run -e omnipose friendchip segmentation --config <exp>/friendchip_config.json --test
```

## 5. Run the pipeline

From here nothing differs from an experiment with its raw file: run the stages one at a time
([[Pipeline Stage Commands]]), or `<exp>/run_pipeline.sh`. If that script is not there,
`friendchip migrate --config <exp>/friendchip_config.json` writes it.

## How to interpret

- **Growth rates may assume an even interval.** Unless the TIFFs are OME-TIFF timelapses that record
  when each image was taken, every step counts as the interval you gave. A pause or a late frame then
  reads as slow or fast growth at that moment.
- **A wrong pixel size or interval scales every result by the same factor**, and no later step can detect
  the error. The import prints both: check them twice.
- **The images are taken as the camera's counts**, and FriendChip stretches their contrast itself
  when it looks for cells. TIFFs whose contrast was already adjusted still work, with slightly
  different outlines: on the demo, images FriendChip had already stretched gave 0.3% fewer cells, in
  outlines that overlap by 99%. Do not measure brightness on such images
  (`acquisition.fluorescence_is_expression`).
- **Fluorescence taken less often than phase is fine.** Those frames are recorded as not acquired,
  and each cell keeps the strain it was given on the nearest frame that has fluorescence.

## Next step

[[Guide Is My Experiment Done]]: what `status`, the data-quality verdict and the montage each tell
you about the run.

## Reference

### Reference pages

- [[Command import tiffs]]: every flag, how numbers are read from names, and what is refused.
- [[Pipeline Stage Commands]]: what each stage reads and writes.
- [[Experiment Factors]]: the sample sheet.

### Placing the files by hand

The import replaces this, but TIFFs you have already placed still work: one 2D image per file in
`Tiff/PosNN/<Channel>/`, the frame number the last number in the file name and the same in every
channel. You then set `positions.selected`, `channels.selected`, `growth_analysis.pixel_size_um` and
`growth_analysis.time_between_images_min` yourself, and skip `bio2tiff`. Without the export's
records the images are read as already contrast-stretched, a brightness measurement is refused, and
the constant interval is used. Two messages mean the files need another pass:

| Message | What to do |
|---|---|
| `Phase has two files for frame 1 (t001_c1.tif, t002_c1.tif)` | rename the files so that the frame number is the last number |
| `Phase/movie_01.tif holds 27 images` | split the file into one image per frame |

To import them instead, move that `Tiff` folder out of the experiment and give it as `--from`.
