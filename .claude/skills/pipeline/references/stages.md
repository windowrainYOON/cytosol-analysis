# Pipeline stages (v4, `.cypipe` version 3)

Always confirm with `pipe stages --json` (the live list). Stage dict:
`{kind, enabled, name, settings, out, review}`. Order is free; every input ROI name must be made by an
earlier stage, every made name must be unique (`validate`).

## Start / end

- `start.auto_group`: groups from file names. (`start.load` is turned off by the CLI.)
- `human.review`: `images`: `[]` never, `['*']` all, `['chips']` flagged images, or image IDs;
  `chips {count, touching, nuc_shape, failed, no_nucleus, edge}`, `cells [min, max]`,
  `nuc_shape strict|normal|loose`. Put it right after cell detection and BEFORE the measurements, so
  edits reach every table (resume recomputes ops / filters / measurements before it anyway).
- `end.export`: `dest processed`, `opts {}` (= tabs' export defaults), `integrated`, `project`.
- `end.graph`: `graphs [GraphSpec dict …]`, `formats ['png','pdf','svg']`, `csv true`. Put it before
  `end.export`. Minimal graph:

```json
{"chart": "strip", "title": "Cyto GFP mean",
 "mapping": {"on": true, "table": "신호 강도 · Cyto", "x": "group", "x_cat": true,
             "ys": ["신호 강도 · Cyto › GFP Mean"], "unit": "image", "err": "sem"}}
```

  `chart`: xy, bar, strip, box, violin, hist, heatmap, corr, corrcmp. `mapping.unit`: rows / image /
  group (one point per row, image mean, group mean). `x` can be `image`, `group`, a column, or for time
  a frame / time column. Table names: the measure stage's `name`, else `'<형태|신호 강도|관계> · A[ ⊃ B]'`.

## Detect / track

- `detect.roi`: `method cells|particles|mito`; `names` role → name (cells: `cell Cell, nuc Nuc, cyto Cyto`;
  particles: `spot Spot`; mito: `mito Mito`); `cells` (mito input); `panel` (tab settings, `null` = tab's
  current → use `freeze`); `redo`; `channels {}`.
- `roi.track`: `algorithm particle` (out Spot_track) | `cytosol` (Cell_track); `input`, `panel`,
  `cell_track {algorithm: particle|…}`, `signal_thr` (LUT min of the 5 신호 기준 channel), `out`.

## ROI ops / filters

- `roi.op`: `a`, `b`, `do subtract|intersect|add|dilate|erode|ring|bands|merge`, `pair cell|overlap|image`,
  `um`, `inner`, `outer`, `n`, `avoid`, `out`.
- `roi.filter`: `input`, `by relation|value`, `mode all|any`, `conds [[field, op, value]]`, `out`, `rest`.
  ops `>= <= > < = between yes no`; fields `Area Perimeter Circularity Solidity Feret AR Mean IntDen Max
  Min Median`, `overlap:<ROI> inside:<ROI> contains:<ROI> dist:<ROI> parent_in:<ROI>`,
  `edge cell frames divided change class`, or a measured column (`신호 강도 · Cell › GFP Mean`).

## Measure

`measure.roi`: `type shape|signal|relation`, `a`, `b` (relation), `channels []` (= all), `z '' | mip | mean
| sum`, `params`, `bg none|ring|outside|roi|low` (+ `ring [in,out]`, `bg_roi`, `low_pct`), `name`.

- shape: Area Perimeter Feret MinFeret Major Minor EqDiam Circularity AR Round Solidity Eccentricity X Y
  DistParent DistParentEdge Skeleton; tracks: Frames PathLength Displacement Speed Straightness
- signal: Area Mean Median Min Max StdDev IntDen RawIntDen TopMean CV PosFrac; tracks: PerFrame First
  Last TMax TMin MaxOverStart OnFrames Change FirstOn
- relation: Count Density AreaFrac OverlapArea OverlapA OverlapB IoU DistEdge NND RelPos Bands Partition
  Enrich Coloc InsideFrac Crossings (Coloc: 0 or 2 channels; relation needs `b` unless only Coloc)

`calc.values`: `table`, `a`, `op / - + * log2 expr`, `b` (column or number), `b_table`,
`pair same|parent|image`, `expr`, `norm none|first|firstn|control|minmax|z`, `n`, `control`,
`scope track|roi|image|group|all`, `out` (required).

`measure.frap`: FRAP tab measurement (FRAP preset).

## Legacy

v2 kinds (`detect.cells`, `track.particles`, `op`, `measure.intensity` …) convert to v4 on load. Do not
write them.
