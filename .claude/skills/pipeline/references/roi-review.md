# Fixing cell ROIs at a review stop

Works on 세포질 ROI cells (`detect.roi` method cells): `labels` (cell k = label k) and `nuclei` (nucleus
of cell k = k). Cytosol = cell − nucleus, so fixing cells and nuclei fixes the cytosol too.

## 1. Look

```
.venv/bin/python -m cytosol.pipe roi show <out> --json
```

Per image: `png` (`<out>/review/<image>_rois.png`), `n`, `chips` (chip → cell numbers), `cells` rows
`{cell, x, y, area_um2, nucleus_um2, cytosol_um2, area_rel (÷ median), edge, status, chips}`.
`count` (cell count outside the review stage's range) and `failed` (detection failed) are about the whole
image, so their list is empty. Cells touching the frame are left out on purpose (default 제외).
In the PNG: cell outline yellow, nucleus white, number at the centre (red = flagged), cyan ticks every
100 px. Coordinates = image pixels, x right, y down.

Look (Read the PNG) at: every image with chips, every image with `area_rel` < 0.4 or > 2.5 cells, and at
least 2 unflagged images as a check. Many images: look at flagged ones first.

## 2. Decide

| Seen | Fix |
|---|---|
| detection broadly wrong (cells missed, background as cells) | `--redetect key=value,…` first |
| two cells in one ROI (two nuclei: chip `touching`, area_rel ≈ 2) | `--cut "x,y x,y"` between them |
| one cell split in two (no nucleus in one part, `no_nucleus`) | `--merge a,b` |
| debris / background / out-of-focus blob as a cell | `--delete n` |
| a clear cell not found | `--new "x,y x,y x,y …"` (polygon around it) |
| nucleus missing / odd (`no_nucleus`, `nuc_shape`) | `--nucleus n` or `--nucleus n:threshold` |
| cell at the frame edge (`edge`) | leave it unless the analysis needs whole cells; the pipeline's filter decides |
| image unusable (out of focus, empty, 0 cells after redetect) | `--exclude "<reason>"` |

`--redetect` takes `RoiParams` names: `min_cell_um2`, `max_cell_um2`, `min_nucleus_um2`,
`max_nucleus_um2`, `smooth_um`, `saturation`, `cell_threshold`, `nuc_threshold`, `neck_cut`,
`neck_max_um`, `edge_mode`, `edge_margin_um`, … (wrong names list the valid ones). It starts from the
detection stage's settings and this image's automatic size range. It renumbers cells: run `roi show`
again before further edits.

## 3. Edit

```
.venv/bin/python -m cytosol.pipe roi edit <out> <image> --merge 3,4 --cut "120,80 160,140" \
    --delete 7 --new "10,10 60,10 60,60 10,60" --nucleus 5:420 --json
```

- `<image>`: image ID, label, or a unique part of the label.
- Order inside one call: reset → redetect → delete → merge → cut → new → nucleus.
- Cell numbers stay as they are after delete / merge / cut (cut gives new numbers, printed).
- First edit of an image keeps the original (`review/original/<id>.pkl`) and `review/<image>_before.png`;
  `--reset` brings it back.
- Each edit writes `project.cyproj`, `review/<image>_after.png` and `review_log.csv`
  (`Claude · 합치기` …). Read the after PNG to check every edit.

## 4. Continue

```
.venv/bin/python -m cytosol.pipe resume <out> --review stop
```

ROI ops / filters / measurements before the review are computed again on the edited ROIs; detection is not
run again. Report the edits (per image: kind and cells) and the left-out images first in the final report.
