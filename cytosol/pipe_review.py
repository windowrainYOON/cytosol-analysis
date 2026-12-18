"""cytosol-pipe roi: look at and fix the cell ROIs of a pipeline stopped at a
review (`run --review stop`), without the app window.

  roi show OUT [--image I]     <OUT>/review/<image>_rois.png (cell numbers, pixel ticks)
                               + per cell: area, nucleus, edge, chips
  roi edit OUT IMAGE …         merge / cut / delete / new cell / nucleus again /
                               detect again with other settings / reset / exclude;
                               writes project.cyproj, review_log, before / after PNGs

Coordinates are image pixels (x right, y down), the same as the PNG.
`resume OUT` then runs the stages after the review on the edited ROIs (and
the ROI ops, filters and measurements before it again)."""

from __future__ import annotations

import dataclasses
import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np

ACT = {'merge': '합치기', 'cut': '자르기', 'delete': '지우기', 'new': '새 세포', 'nucleus': '핵 다시 찾기',
       'redetect': '다시 검출', 'reset': '원래대로', 'exclude': '이번 분석에서 제외'}


def _state(out):
    return json.loads((Path(out) / 'run_state.json').read_text(encoding='utf-8'))


def _write_state(out, d):
    (Path(out) / 'run_state.json').write_text(json.dumps(d, ensure_ascii=False, indent=1, default=str),
                                              encoding='utf-8')


def _review_settings(spec_d, at=None):
    from . import pipeline as P
    i = _state_review_index(spec_d, at)
    st = spec_d['stages'][i] if i is not None else P.default_stage('human.review')
    return st.get('settings') or {}


def _state_review_index(spec_d, at=None):
    stages = spec_d['stages']
    if at is not None and 0 <= at < len(stages) and stages[at]['kind'] == 'human.review':
        return at
    return next((i for i, s in enumerate(stages) if s['kind'] == 'human.review'), None)


def _cells_stage(spec_d, before):
    """The last cell detection before the review (its panel settings)."""
    for st in reversed(spec_d['stages'][:before if before is not None else len(spec_d['stages'])]):
        if st['kind'] == 'detect.roi' and (st.get('settings') or {}).get('method', 'cells') == 'cells':
            return st
        if st['kind'] == 'detect.cells':
            return st
    return None


def _safe(name):
    return re.sub(r'[\\/:*?"<>|]+', '_', name).strip() or 'image'


def _find(win, key):
    for it in win.items:
        if key in (it.image_id, it.label) or key in it.label:
            return it
    raise SystemExit(f'이미지 "{key}"이(가) 프로젝트에 없습니다.')


def render(it, path, flagged=()):
    """render_image saved as a PNG; returns the path."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    render_image(it, flagged).save(path)
    return str(path)


def render_image(it, flagged=(), particles=None, channels=None):
    """Composite with cell (yellow) / nucleus (white) / particle (magenta)
    outlines, each cell's number at its centre (flagged cells in red), pixel
    ticks every 100 px."""
    from PIL import Image, ImageDraw, ImageFont

    from .intensity import overlay_image
    c = it.cells
    rgb = it.composite(channels=channels)
    img = overlay_image(rgb, c, particles) if c is not None and len(c) else (np.clip(rgb, 0, 1) * 255).astype(np.uint8)
    im = Image.fromarray(img)
    d = ImageDraw.Draw(im)
    h, w = img.shape[:2]
    fs = max(14, min(h, w) // 45)
    font = ImageFont.load_default(size=fs)
    small = ImageFont.load_default(size=max(10, fs * 2 // 3))
    for x in range(0, w, 100):
        d.line([(x, 0), (x, 8)], fill=(0, 255, 255))
        d.text((x + 2, 9), str(x), fill=(0, 255, 255), font=small, stroke_width=2, stroke_fill=(0, 0, 0))
    for y in range(100, h, 100):
        d.line([(0, y), (8, y)], fill=(0, 255, 255))
        d.text((10, y - fs // 3), str(y), fill=(0, 255, 255), font=small, stroke_width=2, stroke_fill=(0, 0, 0))
    if c is not None:
        for l in c.ids():
            x, y = c.centroid(l)
            d.text((x, y), str(l), fill=(255, 60, 60) if l in flagged else (255, 230, 0), font=font,
                   anchor='mm', stroke_width=3, stroke_fill=(0, 0, 0))
    return im


# chips about the whole image (no cell numbers)
WHOLE = {'count': '세포 수 범위 밖', 'failed': '검출 실패'}


def cell_rows(it, chips):
    c = it.cells
    if c is None or not len(c):
        return []
    px = c.px_um or 0
    rows = {r['roi']: r for r in c.measurements()}
    med = float(np.median([r['cell_area_px'] for r in rows.values()])) or 1.0
    out = []
    for l in c.ids():
        r = rows[f'cell{l:03d}']
        out.append({'cell': l, 'x': r['centroid_x'], 'y': r['centroid_y'],
                    'area_um2': r['cell_area_um2'], 'nucleus_um2': round(r['nucleus_area_px'] * px * px, 2) if px else None,
                    'cytosol_um2': r['cytosol_area_um2'], 'area_rel': round(r['cell_area_px'] / med, 2),
                    'edge': c.touches_frame(l), 'status': r['status'],
                    'chips': [k for k, v in chips.items() if isinstance(v, list) and l in v]})
    return out


def show(win, out, d, keys):
    from . import pipeline as P
    rs = _review_settings(d['spec'], d['state'].get('review_stage'))
    items = [_find(win, k) for k in keys] if keys else \
        [it for it in win.items if it.image_id in (d['state'].get('review_images') or [])] or list(win.items)
    ex = set(d['state'].get('excluded') or [])
    res = []
    for it in items:
        chips = P.review_chips(it, rs, cells=True)
        flagged = {l for v in chips.values() if isinstance(v, list) for l in v}
        png = render(it, Path(out) / 'review' / f'{_safe(it.label)}_rois.png', flagged)
        res.append({'image': it.label, 'image_id': it.image_id, 'png': png, 'excluded': it.image_id in ex,
                    'size': list(it.cells.shape) if it.cells is not None else None,
                    'px_um': it.cells.px_um if it.cells is not None else None,
                    'n': len(it.cells) if it.cells is not None else 0,
                    'chips': chips, 'cells': cell_rows(it, chips)})
    return res


def _ints(vals):
    return [int(x) for v in vals for x in re.split(r'[,\s]+', str(v).strip()) if x]


def _points(v):
    pts = [tuple(float(t) for t in p.split(',')) for p in str(v).replace(';', ' ').split()]
    if any(len(p) != 2 for p in pts):
        raise SystemExit(f'좌표는 "x,y x,y …" 형식이어야 합니다: {v}')
    return np.array(pts)


def _params(win, it, stage, kv):
    """Detection settings of the stage (+ this image's automatic size range), with kv changed."""
    from .cellroi import RoiParams
    pan = win.roi_panel
    roles = pan.roles(it)
    p = pan.params()
    if pan._any_size_auto():
        p = pan._sized(p, pan._auto_sizes(pan._image_sizes(it, roles)))
    names = {f.name for f in dataclasses.fields(RoiParams)}
    bad = [k for k in kv if k not in names]
    if bad:
        raise SystemExit(f'RoiParams에 없는 설정: {", ".join(bad)} (가능: {", ".join(sorted(names))})')
    return dataclasses.replace(p, **kv), roles


def edit(win, out, d, it, a):
    from . import pipeline as P
    out = Path(out)
    rv = _state_review_index(d['spec'], d['state'].get('review_stage'))
    stage = _cells_stage(d['spec'], rv)
    orig = out / 'review' / 'original' / f'{it.image_id}.pkl'
    log = d.setdefault('review_log', [])
    done = []

    def note(action, roi=''):
        log.append({'image': it.label, 'image_id': it.image_id, 'stage': (rv or 0) + 1,
                    'action': f'Claude · {ACT[action]}', 'roi': roi,
                    'time': __import__('time').strftime('%Y-%m-%d %H:%M:%S')})
        done.append(f'{ACT[action]} {roi}'.strip())

    if a.exclude:
        ex = d['state'].setdefault('excluded', [])
        if it.image_id not in ex:
            ex.append(it.image_id)
        note('exclude', a.exclude)
        return done
    if not orig.exists():
        orig.parent.mkdir(parents=True, exist_ok=True)
        orig.write_bytes(pickle.dumps(it.cells))
        render(it, out / 'review' / f'{_safe(it.label)}_before.png')
    if a.reset:
        it.cells = pickle.loads(orig.read_bytes())
        note('reset')
    if a.redetect:
        kv = {}
        for part in a.redetect.split(','):
            k, _, v = part.partition('=')
            try:
                kv[k.strip()] = json.loads(v)
            except ValueError:
                kv[k.strip()] = v.strip()
        if stage is None:
            raise SystemExit('검토 앞에 세포 검출 단계가 없습니다.')
        with P._Settings(win, stage):
            p, roles = _params(win, it, stage, kv)
            pan = win.roi_panel
            rois = pan._run_planes(it.planes(), it.pixel_um, roles, p, pan.manual_mode(),
                                   pan._man_value('cell'), pan._man_value('nuc'))
        rois.renumber()
        it.roi_roles = roles
        it.cells = rois
        note('redetect', a.redetect)
    apply_edits(win, it, a, note)
    win.write_project_to(out / 'project.cyproj')
    render(it, out / 'review' / f'{_safe(it.label)}_after.png')
    return done


def apply_edits(win, it, a, note):
    """delete → merge → cut → new → nucleus on it.cells (a: lists of the CLI's
    strings); note(action, roi) records each."""
    c = it.cells
    if c is None:
        raise SystemExit(f'{it.label}: 세포 ROI가 없습니다 (--redetect 로 검출).')
    ids = _ints(a.delete)
    if ids:
        c.delete(ids)
        note('delete', ','.join(map(str, ids)))
    for m in a.merge:
        ids = _ints([m])
        if len(ids) >= 2:
            c.merge(ids)
            note('merge', ','.join(map(str, ids)))
    for v in a.cut:
        new = c.cut(_points(v))
        note('cut', f'{v} → {",".join(map(str, new))}')
    for v in a.new:
        l = c.new_cell(c.polygon_mask(_points(v)))
        note('new', str(l))
    if a.nucleus:
        thr = {}
        ids = []
        for v in a.nucleus:
            for part in str(v).split(','):
                l, _, t = part.partition(':')
                if l.strip():
                    ids.append(int(l))
                    if t.strip():
                        thr[int(l)] = float(t)
        roles = it.roi_roles or win.roi_panel.roles(it)
        if roles.get('nuc') is None:
            raise SystemExit(f'{it.label}: 핵 채널이 없어 핵을 다시 찾을 수 없습니다.')
        found = c.redetect_nuclei(it.planes()[roles['nuc']], ids, thr)
        note('nucleus', ','.join(f'{l}{"" if ok else "(없음)"}' for l, ok in found.items()))


def main(a):
    from .pipe import _out, _restore
    out = a.out
    d = _state(out)
    win, _spec, _st = _restore(out)
    if a.action == 'show':
        keys = [k for k in (a.image, a.image_opt) if k]
        res = show(win, out, d, keys)
        lines = []
        for r in res:
            ch = ', '.join(WHOLE.get(k) or f'{k} {",".join(map(str, v)) if isinstance(v, list) else v}'
                           for k, v in r['chips'].items()) or '칩 없음'
            lines.append(f'{r["image"]}: 세포 {r["n"]}개 · {ch}{" · 제외됨" if r["excluded"] else ""}\n  {r["png"]}')
        _out(a, {'images': res}, '\n'.join(lines) or '검토할 이미지가 없습니다.')
        return 0
    key = a.image or a.image_opt
    if not key:
        print('roi edit: 이미지를 지정하세요.', file=sys.stderr)
        return 1
    it = _find(win, key)
    done = edit(win, out, d, it, a)
    _write_state(out, d)
    res = show(win, out, d, [it.image_id])[0] if not a.exclude else {'image': it.label, 'excluded': True}
    res['done'] = done
    _out(a, res, f'{it.label}: ' + ('; '.join(done) or '바뀐 것 없음') +
         (f'\n  세포 {res["n"]}개 · {res["png"]}' if 'png' in res else ''))
    return 0
