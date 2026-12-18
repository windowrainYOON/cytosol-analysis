"""MCP server: Claude drives Cytosol Viewer headless (stdio, local only).

    .venv/bin/python -m cytosol.mcp_server      (started by Claude Code via .mcp.json)

One offscreen MainWindow stays open for the session, so images load once.
Tools look at the data (channel statistics, trends over time, pictures with
ROIs), set and run detection (세포질 ROI, 입자 ROI) and every tab's analysis,
edit cells and read the result tables. `pipe` runs the pipeline CLI.
Coordinates are image pixels (x right, y down)."""

from __future__ import annotations

import dataclasses
import functools
import io
import json
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

ROOT = Path(__file__).resolve().parent.parent
mcp = MCPServer('cytosol', instructions=(
    'Cytosol Viewer headless. Start with open_images, then images. Look at data with channel_stats '
    '(over_t for trends) and view (crop with box, small max_px to save tokens). Cells: roi_params → '
    'detect_cells (params override) → cells / view → edit_cells. Particles: particle_settings → '
    'detect_particles. Other analyses: panel_settings + run_analysis, results with tables.'))
_win = None


def W():
    global _win
    if _win is None:
        from .pipe import headless
        _win = headless()
    return _win


def tool(fn):
    """Register fn; it runs on the server's main thread (Qt needs one thread),
    and the app's SystemExit messages come back as tool errors."""
    @functools.wraps(fn)
    async def run(*a, **k):
        try:
            out = fn(*a, **k)
        except SystemExit as exc:
            raise ToolError(str(exc)) from None
        if isinstance(out, (dict, list)) and not any(isinstance(v, Image) for v in out):
            # one compact JSON text: fewer tokens than the SDK's indented / structured copies
            return json.dumps(out, ensure_ascii=False, separators=(',', ':'), default=str)
        return out
    return mcp.tool(structured_output=False)(run)


def _item(key):
    from .pipe_review import _find
    return _find(W(), key)


def _ch(it, c):
    if c is None:
        return None
    if isinstance(c, int) or str(c).isdigit():
        return int(c)
    names = it.channels
    for i, n in enumerate(names):
        if str(c) == n or str(c) in n:
            return i
    raise SystemExit(f'채널 "{c}" 없음 ({", ".join(names)})')


def _plane(it, z=None, t=None):
    if z is not None:
        it.z = int(z)
    if t is not None:
        it.image.t = int(t)


def _r(v, n=4):
    return float(round(float(v), n))


def _info(it):
    c = it.cells
    return {'image': it.label, 'id': it.image_id, 'channels': it.channels,
            'size': list(it.image.shape[-2:]), 'px_um': it.pixel_um, 'nz': it.nz, 'nt': it.nt,
            'z': it.z, 't': it.image.t, 'group': it.group or '',
            'cells': len(c) if c is not None else 0,
            'particles': bool(it.particles is not None and it.particles.mask.any())}


# ---- data -----------------------------------------------------------------

@tool
def open_images(paths: list[str]) -> dict:
    """Load image files, folders (paired by image ID) or a .cyproj project."""
    miss = [p for p in paths if not Path(p).exists()]
    if miss:
        raise SystemExit(f'없는 경로: {", ".join(miss)}')
    W().import_paths(paths)
    return images.__wrapped__()


@tool
def images() -> dict:
    """Loaded images: channels, size, µm per px, Z / T counts, cells found."""
    return {'images': [_info(it) for it in W().items]}


def _region(it, within):
    c = it.cells
    if within == 'image' or c is None or not len(c):
        return None
    lab = c.labels > 0
    if within == 'cell':
        return lab
    nuc = (c.nuclei == c.labels) & lab if c.nuclei is not None else np.zeros_like(lab)
    return nuc if within == 'nucleus' else lab & ~nuc


def _stats(v, bins):
    v = v[np.isfinite(v)]
    if not v.size:
        return {'n': 0}
    from skimage.filters import threshold_otsu
    pct = np.percentile(v, [1, 5, 25, 50, 75, 95, 99, 99.9])
    out = {'n': int(v.size), 'mean': _r(v.mean()), 'std': _r(v.std()), 'min': _r(v.min()), 'max': _r(v.max()),
           'pct': dict(zip(['1', '5', '25', '50', '75', '95', '99', '99.9'], [_r(p) for p in pct])),
           'otsu': _r(threshold_otsu(v)) if v.min() < v.max() else None}
    if bins:
        h, e = np.histogram(v, bins=bins, range=(pct[0], pct[-1]))
        out['hist'] = {'counts': h.tolist(), 'edges': [_r(x, 3) for x in e]}
    return out


@tool
def channel_stats(image: str, channel: str | None = None, within: str = 'image', z: int | None = None,
                  t: int | None = None, over_t: bool = False, t_step: int = 1, bins: int = 24) -> dict:
    """Pixel statistics of a channel (all channels if none): percentiles, mean, std, Otsu, histogram.
    within: image | cell | cyto | nucleus (needs cells). over_t: one row per timepoint
    (mean, median, p95, p99) to see trends; t_step skips frames."""
    it = _item(image)
    _plane(it, z, t)
    chans = [_ch(it, channel)] if channel is not None else range(len(it.channels))
    m = _region(it, within)
    if not over_t:
        planes = it.planes()
        return {it.channels[c]: _stats(planes[c][m] if m is not None else planes[c].ravel(), bins) for c in chans}
    t0 = it.image.t
    rows = []
    try:
        for tt in range(0, it.nt, max(1, t_step)):
            it.image.t = tt
            planes = it.planes()
            row = {'t': tt}
            for c in chans:
                v = planes[c][m] if m is not None else planes[c].ravel()
                p = np.percentile(v, [50, 95, 99])
                row[it.channels[c]] = {'mean': _r(v.mean()), 'median': _r(p[0]), 'p95': _r(p[1]), 'p99': _r(p[2])}
            rows.append(row)
    finally:
        it.image.t = t0
    return {'within': within, 'rows': rows}


@tool
def view(image: str, channels: list[str] | None = None, box: list[int] | None = None, max_px: int = 800,
         z: int | None = None, t: int | None = None) -> list:
    """Picture of the image (LUTs applied) with cell (yellow, numbered), nucleus (white) and particle
    (magenta) outlines. box = [x0, y0, x1, y1] crops; max_px caps the longer side (fewer tokens)."""
    from .pipe_review import render_image
    it = _item(image)
    _plane(it, z, t)
    ch = [_ch(it, c) for c in channels] if channels else None
    im = render_image(it, particles=it.particles, channels=ch)
    x0 = y0 = 0
    if box:
        x0, y0, x1, y1 = [int(v) for v in box]
        im = im.crop((x0, y0, x1, y1))
    s = min(1.0, max_px / max(im.size))
    if s < 1:
        im = im.resize((round(im.width * s), round(im.height * s)))
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return [Image(data=buf.getvalue(), format='png'),
            f'image px = ({x0}, {y0}) + picture px / {s:.3g}']


# ---- 세포질 ROI --------------------------------------------------------------

@tool
def roi_params(image: str | None = None) -> dict:
    """Cell detection settings of the 세포질 ROI tab (RoiParams fields, None = automatic), the mode,
    and the automatic size ranges for an image."""
    w = W()
    pan = w.roi_panel
    out = {'params': dataclasses.asdict(pan.params()), 'manual_mode': pan.manual_mode(),
           'manual_cell': pan._man_value('cell'), 'manual_nuc': pan._man_value('nuc')}
    if image:
        it = _item(image)
        roles = pan.roles(it)
        out['roles'] = {k: it.channels[v] if v is not None else None for k, v in roles.items()}
        out['auto_sizes'] = pan._auto_sizes(pan._image_sizes(it, roles))
    return out


def _cell_means(it):
    c = it.cells
    planes = it.planes()
    n = int(c.labels.max()) + 1
    nuc = (c.nuclei == c.labels) & (c.labels > 0) if c.nuclei is not None else np.zeros(c.labels.shape, bool)
    cyto = np.where(nuc, 0, c.labels).ravel()
    cnt = np.bincount(cyto, minlength=n)
    return {l: {it.channels[k]: _r(np.bincount(cyto, planes[k].ravel(), n)[l] / max(cnt[l], 1))
                for k in range(len(planes))} for l in c.ids()}


@tool
def cells(image: str) -> list[dict]:
    """Per cell: centre, areas (µm²), area ÷ median, touches frame, cytosol mean of every channel."""
    from .pipe_review import cell_rows
    it = _item(image)
    if it.cells is None or not len(it.cells):
        return []
    rows = cell_rows(it, {})
    means = _cell_means(it)
    for r in rows:
        r.pop('chips', None)
        r['cyto_mean'] = means[r['cell']]
    return rows


@tool
def detect_cells(images: list[str], params: dict | None = None, manual: bool | None = None,
                 manual_cell: float | None = None, manual_nuc: float | None = None) -> list[dict]:
    """Detect cell / nucleus ROIs with the tab's settings, params overriding RoiParams fields
    (e.g. {"min_cell_um2": 300, "cell_threshold": 1.2}). manual = threshold-only mode
    (at or above manual_cell = cell). Replaces the image's cells."""
    from .pipe_review import _params
    w = W()
    pan = w.roi_panel
    out = []
    for key in images:
        it = _item(key)
        p, roles = _params(w, it, None, params or {})
        man = pan.manual_mode() if manual is None else manual
        rois = pan._run_planes(it.planes(), it.pixel_um, roles, p, man,
                               pan._man_value('cell') if manual_cell is None else manual_cell,
                               pan._man_value('nuc') if manual_nuc is None else manual_nuc)
        rois.renumber()
        it.roi_roles, it.cells, it.particles = roles, rois, None
        areas = [r['cell_area_um2'] for r in rois.measurements()] if len(rois) else []
        out.append({'image': it.label, 'cells': len(rois),
                    'median_um2': _r(np.median(areas), 1) if areas else None,
                    'touching_frame': sum(rois.touches_frame(l) for l in rois.ids())})
    return out


@tool
def edit_cells(image: str, delete: list[int] | None = None, merge: list[list[int]] | None = None,
               cut: list[str] | None = None, new: list[str] | None = None,
               nucleus: list[str] | None = None) -> dict:
    """Fix cells: delete ids, merge groups ([[3,4]]), cut lines ("x,y x,y"), new polygons
    ("x,y x,y x,y …"), nucleus again ("5" or "5:threshold"). Order: delete, merge, cut, new, nucleus."""
    from .pipe_review import apply_edits
    it = _item(image)
    done = []
    a = types.SimpleNamespace(delete=[str(i) for i in delete or []],
                              merge=[','.join(map(str, g)) for g in merge or []],
                              cut=cut or [], new=new or [], nucleus=nucleus or [])
    apply_edits(W(), it, a, lambda act, roi='': done.append(f'{act} {roi}'.strip()))
    it.particles = None
    return {'done': done, 'cells': len(it.cells)}


# ---- 입자 ROI ----------------------------------------------------------------

@tool
def particle_settings() -> dict:
    """The 입자 ROI tab's ParticleSettings (method auto / spot / manual / otsu / pt, within
    cyto / cell / image, k, size_um, noise, manual threshold, min_px …)."""
    return dataclasses.asdict(W().particle_panel.settings())


@tool
def detect_particles(images: list[str], settings: dict | None = None) -> list[dict]:
    """Detect particles with the tab's settings, settings overriding fields (e.g.
    {"channel": "CH1", "method": "manual", "manual": 40}). Cells are needed unless within = image."""
    from .intensity import ParticleSettings
    w = W()
    pp = w.particle_panel
    base = pp.settings()
    names = {f.name for f in dataclasses.fields(ParticleSettings)}
    bad = [k for k in settings or {} if k not in names]
    if bad:
        raise SystemExit(f'ParticleSettings에 없는 설정: {", ".join(bad)} (가능: {", ".join(sorted(names))})')
    out = []
    for key in images:
        it = _item(key)
        it.particle_settings = dataclasses.replace(base, **(settings or {}))
        it.particles = None
        p = pp.particles_for(it)
        if p is None:
            out.append({'image': it.label, 'error': '세포 ROI 또는 채널이 없습니다'})
            continue
        cells_ = pp.cells_for(it)
        comp = p.components(cells_)
        area = np.bincount(comp.ravel())[1:] if comp.max() else np.array([])
        plane = it.planes()[p.channel]
        peak = [float(plane[comp == i].max()) for i in range(1, min(int(comp.max()), 500) + 1)]
        out.append({'image': it.label, 'particles': int(comp.max()), 'per_cell': p.counts(cells_),
                    'thresholds': {int(k): _r(v) for k, v in (p.thresholds or {}).items()},
                    'info': {k: (_r(v) if isinstance(v, float) else v) for k, v in (p.info or {}).items()},
                    'area_px_pct': [_r(x, 1) for x in np.percentile(area, [5, 50, 95])] if area.size else None,
                    'peak_pct': [_r(x) for x in np.percentile(peak, [5, 50, 95])] if peak else None})
    return out


# ---- every tab -------------------------------------------------------------

def _panel(name):
    w = W()
    obj = getattr(w, name if name.endswith('_panel') else f'{name}_panel', None)
    if obj is None:
        names = sorted(k[:-6] for k in vars(w) if k.endswith('_panel'))
        raise SystemExit(f'패널 "{name}" 없음 (가능: {", ".join(names)})')
    return obj


@tool
def panel_settings(panel: str, values: dict | None = None, keys: list[str] | None = None) -> dict:
    """Read (values None) or change a tab's widget settings, as projects save them
    (roi, particle, bands, coloc, frap, track, cell_track, mito, mina, intensity …).
    Returns the settings after the change (only keys containing one of `keys`) and
    the keys that could not be set."""
    from .project import restore_widgets, widget_state
    obj = _panel(panel)
    failed = restore_widgets(obj, values) if values else []
    st = widget_state(obj)
    if keys:
        st = {k: v for k, v in st.items() if any(p in k for p in keys)}
    return {'settings': st, 'failed': failed}


@tool
def run_analysis(steps: list[str], images: list[str] | None = None, redo: bool = False) -> dict:
    """Run tab analyses with their current settings (batch steps: cells, particles, roi_measure,
    particle_measure, intensity, bands, coloc, frap, track, cyto_track, mito …). redo = detect
    again where ROIs exist. Results then in tables."""
    from . import batch
    w = W()
    keys = [k for k, *_ in batch.STEPS]
    bad = [s for s in steps if s not in keys]
    if bad:
        raise SystemExit(f'없는 단계: {", ".join(bad)} (가능: {", ".join(keys)})')
    items = [_item(k) for k in images] if images else list(w.items)
    st = batch.BatchState(steps=[k for k in keys if k in steps], redo=redo)
    errors = batch.run(w, st, items)
    return {'errors': errors, 'results': st.results}


@tool
def tables(name: str | None = None, columns: list[str] | None = None, rows: int = 30,
           csv: str | None = None) -> dict:
    """Result tables (통합 데이터: per image / cell / band / particle / … rows of every measurement).
    No name: list them. With name: columns and the first rows (pick columns by name part);
    csv = path writes the whole table."""
    from . import integrate
    ts = {t.name: t for t in integrate.tables(W())}
    if not name:
        return {n: {'rows': len(t.rows), 'columns': len(t.columns)} for n, t in ts.items()}
    t = ts.get(name) or next((v for k, v in ts.items() if name in k), None)
    if t is None:
        raise SystemExit(f'표 "{name}" 없음 (가능: {", ".join(ts)})')
    idx = [i for i, c in enumerate(t.columns) if not columns or any(p in c for p in columns)]
    out = {'name': t.name, 'n_rows': len(t.rows), 'columns': [t.columns[i] for i in idx],
           'rows': [[r[i] for i in idx] for r in t.rows[:rows]]}
    if csv:
        import csv as C
        with open(csv, 'w', newline='', encoding='utf-8-sig') as f:
            wr = C.writer(f)
            wr.writerow(t.columns)
            wr.writerows(t.rows)
        out['csv'] = csv
    return out


@tool
def save_project(path: str) -> str:
    """Save everything (images, ROIs, settings, results) as a .cyproj to open in the app."""
    W().write_project_to(Path(path))
    return path


@tool
def pipe(args: list[str], timeout_s: int = 600) -> str:
    """Run the pipeline CLI: python -m cytosol.pipe <args> (presets, inspect, new, edit, validate,
    run [--background] [--review stop], status, roi show / edit, resume, freeze). Add --json after
    the subcommand for JSON. Long runs: use --background, then status."""
    r = subprocess.run([sys.executable, '-m', 'cytosol.pipe', *args], cwd=ROOT, capture_output=True,
                       text=True, timeout=timeout_s)
    err = '\n'.join(l for l in r.stderr.splitlines() if not l.startswith('qt.qpa'))[-2000:]
    return f'exit {r.returncode}\n{r.stdout[-20000:]}' + (f'\n[stderr]\n{err}' if err.strip() else '')


def main():
    mcp.run()


if __name__ == '__main__':
    main()
