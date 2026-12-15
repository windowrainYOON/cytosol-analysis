# Experiments

Read before analysing data of a listed date; add a section after each new analysis.

## HeLa AHP1799 pHrodo Cy5 (Tomocube TCF, time-lapse)

Channels: CH0 pHrodo (ex 474 / em 515), CH1 Cy5-PRD (ex 635 / em 698), plus HT (RI).
Each TCF ~10 GB, 13 positions (`…T001P01` … `P13`), ~35 frames ≈ 11 h.

| Data | Label | pHrodo exposure | Cy5 exposure | Note |
|---|---|---|---|---|
| 261118 | 0 nM BafA1 | 50 ms · 30 % | 50 ms · 30 % | pHrodo 33.3× weaker than 261124: divide 261124 pHrodo by 33.3 to compare |
| 261124 | 100 nM BafA1 | 500 ms · 100 % | 50 ms · 30 % | |
| 261208 | 0 nM BafA1 (new control) | 500 ms · 100 % | 50 ms · 30 % | same as 261124: compare raw values |

- Folder of 261208: `/Volumes/CW MD/Microscopy(2026)/Tomocube/261208` (ask the user each time anyway).
- Pipelines used (2026-12-09): `입자 추적 · 신호 강도` (old name `261118 TCF`, signal_thr 5) and
  `입자 추적 · 세포질 강도 추적 · ROI 필터 · 신호 강도` (old name `세포질 강도 추적 + 변화 필터`).
  LUT preset for image export only: 261124's `lut_preset.json` (pHrodo display 0–153).
- Cells in these pipelines are ParticleTracker RI cells (whole cell incl. nucleus); not editable by
  `roi edit` yet.
- 세포질 ROI on these TCFs (HT/RI) finds cells without nuclei: a `Nuc` measurement fails with
  `ROI "Nuc"이(가) 없습니다` and `Cyto` = whole cell. Drop the Nuc measurement for TCF runs. Cells touching
  the frame are left out (2–3 cells per field in P01 / P07); `roi edit --new` adds a missed one
  (2026-12-15 demo: `Processed/_v0.79_check/roi_demo`).
- After 6 h pHrodo/Cy5 rises in both conditions because Cy5 falls faster (bleaching suspected); compare
  the same timepoints.
