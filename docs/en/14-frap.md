# FRAP 측정 tab (FRAP measurement: recovery after bleaching)

[← Manual contents](README.md) · [한국어](../ko/14-frap.md)

Open and close this tab with **Tool › FRAP 측정 › FRAP 측정 탭 열기** (Open FRAP tab) in the
menu bar. The tab's saves and loads are in the same **FRAP 측정** menu.

For bleach experiments with a time axis (T), the tab measures how far the
bleached area recovers over time, plots it and computes the usual FRAP numbers
(mobile fraction, t½, …). The current image is measured as soon as the tab
opens.

## What is measured

For every frame

> value = (Bleach − Background) / (Control − Background)

where each term is the mean intensity inside that ROI (the same as ImageJ
Measure's Mean).

| ROI | Colour | Automatic position |
|---|---|---|
| **Bleach** (B) | red | The bleach region recorded in the file (Zeiss CZI bleach regions, Olympus/Evident OIR stimulation regions). Without a record: the place that became darkest and stayed dark compared with the frames before (the outer 4 % of the image is left out) |
| **Control** (C) | green | Chosen with **Control 자리** (Control place), for all images: **다른 응집체** (another condensate, default, the most stable one): of the 12 condensates nearest the bleached one, the one whose mean changes least over the series (smallest coefficient of variation, measured where it is on each frame when drift correction is on). **같은 응집체 안** (inside the same condensate): the innermost point of the bleached condensate outside the bleach region; if the whole condensate was bleached, the most stable neighbouring one. Its size may differ from Bleach |
| **Background** (BG) | blue | The Bleach ROI's shape and size, at the nearest place without condensate signal |

Control skips places whose signal falls by more than 30 % at the bleach frame
(they were bleached too). A Control dragged by hand stays where it is.
Hints about the automatic positions appear in orange
under the ROI box.

The **측정 ROI** card has the same rows as the other settings cards: name on
the left, value and **자동** switch at the row end, a hairline between rows.
The grey text right under **Bleach 위치**, **Control 위치** and **Background
위치** gives the ROI's shape, size and centre. With the file's own bleach
region the **Bleach 지름** row is hidden; the **파일 영역** row only appears
when the file has several bleach regions. With drift correction off the
**추적 방식** / **추적 창** rows are hidden, and **전체 이미지** tracking hides
**추적 창**.

## Moving ROIs

The ROIs are drawn on the image with the letters B / C / BG (**ROI 표시**,
Show ROIs, turns them off). Drag a ROI on the image: the values and the graph
follow while it moves; when let go it stays there and its **자동** (Auto)
check box turns off. Turning **자동** on again puts it back at the automatic
position. **모두 자동 배치** (Place all automatically) resets this image's
ROIs, frame and threshold. Positions and settings are kept per image.

## Drift correction

When the condensate or the whole field moves during the series (slow stage
or sample drift, a condensate that floats), **드리프트 보정 (ROI가 움직임을
따라감)** (drift correction: the ROIs follow the movement, on by default) moves
the three ROIs with it on every frame. The image itself is not changed. The
movement of each frame is found by sub-pixel cross-correlation with a key frame
(the first one; when a later frame no longer matches it, the previous frame
becomes the key), and the ROIs are shifted by it rounded to whole pixels, as
if moved by hand in ImageJ.

| Setting | Meaning |
|---|---|
| **ROI 주변 추적** (track around the ROIs) | The movement in a square around the Bleach ROI (Background follows it too). When Control sits on another condensate, that condensate gets its own track |
| **전체 이미지** (whole image) | The movement of the field (middle 512 px): stage or sample drift |
| **추적 창** (tracking window) + **자동** | Side of the tracked square. Auto: 8 × the Bleach ROI, at least 128 px |

The line below shows how far the ROIs moved (px, µm) and the movement on the
last frame. On the image the ROIs are drawn where they are measured on the
frame shown, so moving the T slider shows them following. A ROI dragged on any
frame keeps that offset on every frame. The per-image CSV gets the movement of
each frame (`bleach_dx_px`, `bleach_dy_px`, and `control_…` when Control has
its own track), `frap_summary.csv` the largest movement (`max_drift_px`).

Only movement in the image plane can be followed. A single-plane series whose
focus drifts loses signal everywhere; the Control ROI's normalization makes up
for an even loss. For Z-stacks, measure on the MIP (Z slider) so the focus
does not matter.

## Settings

| Setting | Meaning |
|---|---|
| **채널** (Channel) | Channel measured (the channel with the same name on every image) |
| **정규화: 이미지마다 bleach 전 = 1, 직후 = 0** (normalize each image, on by default) | Each image on its own: (value − value on the first post-bleach frame) / (mean of the pre-bleach frames − that value), shown as Recovery (%) (full-scale normalization, on top of the double normalization of Phair et al. (2004)). Group means ± error bars and every graph use these normalized values. Off: the ratio R as is |
| **bleach 후 첫 프레임** (first frame after bleaching) + **자동** | 1-based. Auto: the file's bleach record (CZI bleach events, OIR pre-bleach frame count), else the frame where the Bleach ROI drops most |
| **Bleach 지름** (diameter) + **자동** | Diameter of the detected circle when the file has no record (auto: the circle with the darkened area's size). A bleach region from the file keeps its own shape |
| **Control 지름** + **자동** | Control circle diameter (auto: the largest circle up to the Bleach ROI's size that fits in the condensate) |
| **응집체 threshold** (condensate threshold) + **자동** (title – slider – number field) | Condensate signal = at or above this value in the pre-bleach image (σ 1 px Gaussian); used to place Control and Background. Auto: Otsu in a window around the Bleach ROI |

## Graph

Choose in the **그래프** list:

- **회복 곡선 (현재 이미지)** (recovery curve, current image): value against time
  after the bleach (s; 0 = first post-bleach frame). **지수 회복 피팅**
  (exponential recovery fit) adds the fitted curve.
- **ROI 평균 강도 (현재 이미지)**: the raw mean intensity of Bleach, Control and
  Background.
- **그룹 평균 ± 에러바** (group mean ± error bars): the mean curve of each image
  group ([groups](01-getting-started.md)) with **SEM** or **SD** error bars,
  frames aligned on the bleach frame. Images not in a group form one set,
  `No group`. **개별 곡선도 표시** also draws each image's curve faintly. Use
  three or more images per group for error bars (fewer are flagged).
  - A table above the graph has one row per group (check box, group name,
    number of images n); only ticked groups are drawn (and saved in
    `frap_groups.png` / `.pdf`; the CSV files keep all groups). The table
    scrolls when there are many groups; **모두 표시** / **모두 숨기기** tick or
    untick all. The choice is kept in the project.
  - With normalization on, each image's curve is normalized on its own first
    (pre-bleach = 1, first post-bleach frame = 0), then the group mean ± SD /
    SEM is taken of those normalized curves, so the group mean also starts
    at 0 right after the bleach.

The graphs are drawn like FRAP figures in papers: Recovery (%) from 0 against
Time (s) from the bleach, black markers per group (open square, filled square,
open circle, …) with error bars, the fitted curve as a black line, the legend
above the plot, and no grid or top / right axes. (With normalization off
the pre-bleach frames are shown too, with a dashed line at the bleach.)

In the live box under the canvas the legend has **a column of its own** to the left
of the plot. Long image names wrap inside it, so they never shrink the plot (the
time axis). Drag the bar between the legend and the plot to change their widths,
and the grip at the top of the box up / down to change the plot height
(double-click = default height; both are remembered). Saved figures wrap long
legend names too.

The FRAP numbers are shown under the graph.

## FRAP numbers

The frames from the bleach on are fitted with ImageJ Curve Fitter's
**Exponential recovery** `y = a·(1 − e^(−k·t)) + c` (t: s since the first
post-bleach frame). "pre" is the pre-bleach value (1 when normalized).

| Column | Meaning |
|---|---|
| `pre_bleach` | Pre-bleach value (1 when normalized) |
| `post_bleach` | Value right after the bleach (first post-bleach frame; 0 with bleach 전 = 1, 직후 = 0) |
| `bleach_depth` | 1 − post / pre of the ratio R before normalization |
| `final`, `final_recovery` | Last frame's value; (last − post) / (pre − post), a recovery without a fit |
| `plateau` | Value the fit levels off at, a + c |
| `mobile_fraction` | a / (pre − c): the fraction that can recover |
| `immobile_fraction` | 1 − mobile fraction |
| `k_per_s`, `tau_s`, `half_time_s` | Rate constant k, τ = 1/k, half time t½ = ln 2 / k |
| `initial_rate_per_s` | Initial recovery rate a·k |
| `fit_r2` | R² of the fit |
| `fit_ok` | 1 = the fit is usable. 0 = no recovery (a ≤ 0) or t½ longer than the observation, so the fitted numbers are left empty (use `final_recovery`) |
| `D_um2_per_s` | For a circular bleach spot, a reference diffusion coefficient D ≈ 0.224 · r² / t½ (Soumpasis 1983); only meaningful when diffusion alone sets the recovery |

## Saving

From the **Tool › FRAP 측정** menu:

> Since v0.59 the saves below are picked in **파일 › 내보내기…** (Export), kind **FRAP**, instead of a menu ([Export window](17-export.md)). The files written are the same.

- **요약 저장: 모든 이미지·그룹 CSV + 그래프 (폴더)…** (save summary: all images
  and groups): measures every image with a time axis and writes at once
  - `frap_summary.csv`: one row per image (the numbers above), per group mean /
    sd / sem rows (n = images with a value) and a row for the fit of the
    group's mean curve, then a description of the columns;
  - `frap_group_curves.csv`: each group's mean curve (frame from bleach, time,
    mean, SD, SEM, n, fit);
  - `frap_groups.png` / `.pdf`: group means ± error bars;
  - `frap_summary.png`: mobile fraction, t½ and final recovery per group (bars
    with mean ± error, one dot per image);
  - `frap_formulas.txt`: how every number is computed (ROI means, ratio,
    normalization, fit, mobile fraction, t½, …) with the settings used; the
    same lines head every FRAP CSV as `#` lines;
  - per image `<name>_frap.csv` (time, the three ROI means, ratio, value and
    fit per frame), `<name>_frap.png` and `<name>_frap_rois.zip`, in per-image
    folders when **파일 › 이미지별 폴더에 나눠 저장** is on.
- **CSV 저장 (현재 이미지)…**: `<name>_frap.csv` (plus `_rois.zip` when saving
  ROIs with measurements is on).
- **그래프 저장 (PNG / PDF / SVG / TIFF)…**: the graph shown in the tab.
- **FRAP ROI 저장 (현재 이미지)…** / **FRAP ROI 불러오기…**: ImageJ ROIs
  (`frap_bleach`, `frap_control`, `frap_background`); loaded ROIs stay where
  they are.

**파일 › 내보내기…** (save all results) writes `<name>_frap.csv`
and `_frap_rois.zip` for every image measured in the FRAP tab and
`frap_summary.csv`, `frap_group_curves.csv`, `frap_groups.png`,
`frap_summary.png` for the set. FRAP ROIs and settings are also kept in the
project file.

## Agreement with ImageJ

ROI means equal ImageJ 1.54f: oval ROIs use the `OvalRoi` mask, rectangles all
their pixels and polygons the `PolygonFiller` rule (sub-pixel coordinates
included). The exponential recovery fit agrees with ImageJ's `CurveFitter`
(Exponential recovery) to within 10⁻⁵ (relative) in its parameters
(`scripts/imagej_reference/compare_frap.py`).
