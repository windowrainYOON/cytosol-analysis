---
name: pipeline
description: Run Cytosol Viewer analysis pipelines for the owner without the app window — pick a built-in pipeline or build a new one from what the user wants to measure or check, run it on a data folder, fix cell ROIs at the review stop, and report the answer with numbers and graphs. Use for "파이프라인", "분석 돌려줘", "이 데이터로 … 비교해줘", "세포질 / 입자 / 추적 / FRAP / Coloc / 미토 분석", "/pipeline".
---

# 파이프라인 운영 (cytosol-analysis)

Drive the headless CLI `python -m cytosol.pipe` from the repo root with
`.venv/bin/python`. Reply in Korean. Read the reference that a step needs, not all:

- `references/cli.md`: every command, flags, exit codes, `--set` syntax, result folder.
- `references/stages.md`: v4 stages, settings, params, naming rules, graph specs.
- `references/roi-review.md`: how to judge and fix cell ROIs at a review stop.
- `references/experiments.md`: known experiments (labels, channels, exposure fixes). Read before analysing
  data from a known date; add new experiments after a run.

**MCP tools** (`cytosol` server from `.mcp.json`; `mcp__cytosol__*`): when they are available, use them to
decide detection settings from the data instead of guessing — `open_images` → `channel_stats` (within cell /
cyto, `over_t` for trends) → `roi_params` → `detect_cells` with `params` overrides → `cells` / `view` (crop with
`box`, `max_px` ≤ 800 to save tokens) → `edit_cells`; particles: `particle_settings` → `detect_particles`; other
tabs: `panel_settings` (`keys` filter) + `run_analysis` → `tables`. Put the chosen values into the pipeline
(`edit --set`) or `save_project`. Without them, use the CLI below.

`PROJECT_SUMMARY.md` in the repo root is the owner's file: read it, never edit it.

## Flow

1. **Understand the question.** What is measured, on which objects (cells, cytosol, nuclei, particles,
   tracks, mitochondria), compared how (conditions, time, groups). If the question is unclear, ask one
   short question.
2. **Ask where the data is.** Never search disks for it. Then `pipe inspect <folder> --json`: images,
   channels, timepoints, pixel size, groups. Check `references/experiments.md` for that data.
3. **Pick the pipeline.** Read `pipe presets --json` and `pipe stages --json` live (presets change).
   Map the question to the measurements it needs (table below), then:
   - one preset fits → say which and why, go on;
   - several fit → show 2–3 with what each measures and how long it takes, let the user pick;
   - none fits → build one (step 4).
4. **Build a new pipeline** (only when needed):
   - start from the closest preset: `pipe new <file> --from '<preset>'`, change with `edit --set` / `add`;
     else start empty (`pipe new <file>`) and `add` stages;
   - name = the features it uses, as `pipeline.feature_name` does (owner rule: no invented titles). If
     that name equals a built-in preset, add ` (<data name>)`;
   - `pipe freeze <file>` so tab settings are written in (results stay reproducible);
   - for an end graph add an `end.graph` stage (`references/stages.md`);
   - save it twice: next to the data (`<data folder>/<name>.cypipe`) and in the library
     (`~/.cytosol/pipelines/`, create it if missing). A library file hides a built-in preset of the same name.
5. **Check, then ask.** `pipe validate <file> --folder <data> --json` and
   `pipe run <file> <data> --dry-run --json`. Show: pipeline name and stages, image count, result folder,
   errors. TCF files are ~10 GB each, so say roughly how long it will take. **Run only after the user says yes.**
6. **Run.** `pipe run <file> <data> --background --review stop --json` (use `--images` for a subset).
   Watch with the Monitor tool on `pipe status <out> --json` (until status is `review`, `done` or `failed`)
   instead of polling by hand. Send a PushNotification when it stops at a review and when it ends.
7. **Review stop** (exit / status `review`): follow `references/roi-review.md` — `roi show`, look at the
   PNGs of flagged images, fix with `roi edit` (no approval needed; originals are kept), check the after
   PNGs, then `pipe resume <out> --review stop` (background: add nothing, it runs in the foreground; for
   long runs wrap it in `run_in_background`). Repeat if it stops again.
8. **Report** (in this order):
   1. images left out and why, and the ROI edits made (count per kind, which images);
   2. `summary.json`: images, tables with row counts, warnings, result folder;
   3. the answer to the user's question with the key numbers (read the CSVs in `1_통합데이터/`; state n,
      test and p when comparing);
   4. graphs: the pipeline's `2_그래프/` PNGs (made by `end.graph`); show them;
   5. that the user can open `<out>/project.cyproj` in the app to check or fix ROIs by hand
      (`open -a "Cytosol Viewer" "<out>/project.cyproj"` opens the app; then 파일 › 불러오기 the project
      if it does not load it), then `pipe rerun <out> --from N` for the later stages.
9. Add or update the experiment in `references/experiments.md`.

## Question → measurements

| The user wants | Stages (v4) | Closest preset |
|---|---|---|
| intensity in cell / nucleus / cytosol | detect.roi cells → measure.roi signal | 세포질 ROI · 신호 강도 |
| particles: number, size, brightness | detect.roi particles → measure.roi shape / signal | 입자 ROI · 형태 · 신호 강도 |
| particles per cell, cytosol without particles, distance bands | cells + particles → roi.op / measure.roi relation | 세포질 ROI · 입자 ROI · … · 등거리 띠 |
| particle tracks over time (TCF RI + FL) | roi.track particle (+ signal_thr) → signal PerFrame | 입자 추적 · 신호 강도 |
| only tracks with signal | … → roi.filter `class = signal` | 입자 추적 · ROI 필터 · 신호 강도 |
| one cell's intensity over time | roi.track particle → roi.track cytosol → filter divided / edge | 입자 추적 · 세포질 강도 추적 · … |
| colocalization | detect cells → measure.roi relation Coloc | 세포질 ROI · Coloc 2 |
| mitochondria shape / protein on mito | cells → detect mito → shape Skeleton / signal | 세포질 ROI · mitoROI · … |
| FRAP recovery | measure.frap | FRAP |

Cell ROI fixing (step 7) works on 세포질 ROI cells (`detect.roi` method cells). ParticleTracker's RI
cells of the tracking presets cannot be edited yet: say so when the user asks to fix those.

## Rules

- Never run before the user confirms the dry run. Never delete result folders.
- Coordinates in `roi` commands are image pixels; check every edit on the after PNG.
- Do not compare raw values across experiments with different exposure (see experiments.md).
- Code changes to the app follow the repo `CLAUDE.md` rules (self-test, version, docs, commit + push).
