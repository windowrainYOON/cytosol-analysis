# cytosol-pipe CLI

Run from the repo root: `.venv/bin/python -m cytosol.pipe <command> … [--json]`.
`--json` goes AFTER the command (`pipe presets --json`); before it, it is ignored.
Qt is set up by the command itself (offscreen); no env needed.

| Command | Does | Exit |
|---|---|---|
| `stages` | stage kinds, settings, rules | 0 |
| `presets` | library: `{presets:[{name,file,builtin,note,stages}], library}` | 0 |
| `show NAME\|FILE` | the pipeline's stages | 0 |
| `new FILE [--from PRESET] [--name N]` | new `.cypipe` (suffix forced) | 0 |
| `edit FILE --set PATH=VALUE …` | change settings; saves even with errors, check `errors` | 0 |
| `add FILE KIND [--at N]` | insert a default stage (N 1-based, default end) | 0 |
| `freeze FILE` | stages that use the tab's settings (`panel` empty) get today's settings | 0 |
| `validate FILE\|PRESET [--folder F]` | names, inputs, channels (with `--folder`) | 1 on errors |
| `inspect FOLDER` | images, channels, `nt`, pixel size, auto group (≤ 200 images) | 0 |
| `run PIPE FOLDER [--out D] [--only 1,3] [--images a,b] [--dry-run] [--background] [--review stop\|skip]` | see below | 0 / 1 / 2 |
| `status OUT` | `summary.json`, else `{status: running\|review, last, stage}` | 0 / 1 |
| `resume OUT [--review stop]` | continue after a review stop | 0 / 2 |
| `rerun OUT --from N [--review stop]` | run again from stage N (1-based) | 0 / 2 |
| `roi show OUT [--image I]` | review images: numbered PNG + per-cell rows | 0 |
| `roi edit OUT IMAGE …` | fix one image's cell ROIs (see roi-review.md) | 0 |

## run

- `PIPE`: file or preset name (old names work; unknown name = traceback, exit 1).
- `--images`: keep files whose name contains any comma-separated part (e.g. `T001P01,T001P07`).
- `--dry-run`: validate against the folder's channels, print `{images, stages, out, errors}`; exit 1 on errors.
- `--background`: starts the run detached, prints `{pid, out}`, log in `OUT/pipe_run.log`. Passes
  `--only`, `--images`, `--review` on.
- `--review stop`: stop at a `human.review` stage that picks images → `project.cyproj` + `run_state.json`,
  prints `{status: review, out, images}`, exit 2. Default `skip` never stops.
- Done: prints `summary.json`, exit 0. The real run does not validate first: always dry-run before.
- Images found: `.tcf .czi .oir .tif .tiff .nd2 .lsm`, recursive, skipping `Processed/`.

## edit --set

`--set 'PATH=VALUE'`, split at the first `=`. PATH: dotted keys and `[i]` (stages are 0-based!).
VALUE is JSON if it parses, else a string. Missing dict keys are made; list indices must exist.

```
--set 'stages[1].settings.bg="outside"'
--set 'stages[2].settings.params=["Area","Mean","IntDen"]'
--set 'stages[0].settings.names.cell=Cell'
--set 'name=세포질 ROI · 신호 강도 (261208)'
```

## Result folder

`<parent of data folder>/Processed/<data folder>_<pipeline>_<YYYY-MM-DD>_<HHMM>` (` (2)` … if taken):

- `summary.json`: `pipeline, images, status (done/failed/review…), stages, errors[], tables{name: rows},
  objects{image: {roi: count}}, out, seconds`
- `progress.jsonl`: events `stage, stage_done, replay, error, review, resume, graphs, done`
- `pipeline.json`, `project.cyproj`, `README.txt` (stages + Methods), `review_log.csv`, `work_log.csv`,
  `run_state.json` (at a review stop), `pipe_run.log` (background), `review/` (roi PNGs, originals)
- `1_통합데이터/`: `<table>.csv` per measurement + integrated tables
- `2_그래프/`: `end.graph` output (PNG + plotted CSV)
- `3_이미지/`: per image `<stem>_<id>/` ROI zips and CSVs from the tabs' export defaults

Columns of measurement tables: `image, image_id, group, roi, label, parent, <측정 이름> › [채널] 파라미터`.
