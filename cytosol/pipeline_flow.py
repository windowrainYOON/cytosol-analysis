"""The pipeline as a flow of ROI lanes (owner pick 2026-12-08, mockup
`pipeline/node-graph/pipe-node-B-lanes.png`).

Every ROI name is a coloured vertical lane.  The stages are rows from top to
bottom in run order (number, title, 입력 → 결과 on the left); each stage is a
node on the lanes it reads and makes: a detection starts lanes from the
image lane, an ROI 연산 joins its input lanes into a new lane, an ROI 필터 /
ROI 추적 renames the lane it works on (or branches off it when the input is
still used later), a measurement sends its values to the grey dashed value
lane on the right, and 검토 / 저장 are bands across the lanes.  A lane is solid
up to its last use and faint dotted after it (still there, not used).

`layout(spec)` is pure (no Qt drawing) and is what the self-test checks;
`ui.pipeline_flow.FlowCanvas` draws it, `StagePalette` is the sidebar the stages are dragged
from (onto a lane: that ROI becomes the stage's input).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import pipeline as P

MIME = 'application/x-cytosol-pipeline-stage'
# lane colours of the ROI names, in the order new names get them (system colours of the design system)
LANE_COLORS = ('blue', 'indigo', 'teal', 'orange', 'pink', 'purple', 'mint', 'brown', 'cyan', 'green', 'red')
# category colour of a stage (the square before its title and the node's edge)
GROUP_COLORS = {'start': 'gray', 'detect': 'blue', 'roi_op': 'teal', 'roi_filter': 'orange',
                'roi_track': 'purple', 'measure': 'green', 'calc': 'indigo', 'human': 'yellow', 'end': 'gray',
                'track': 'purple', 'op': 'teal'}
ROI_KIND_TEXT = {'region': '영역 · 시점마다', 'spot': '점 영역 · 시점마다', 'track': '트랙', 'line': '선 영역'}


@dataclass
class Lane:
    key: int
    kind: str                      # 'image' | 'roi' | 'value'
    color: str                     # colour token
    start: int                     # row where the lane begins (-1 = above the first row)
    names: list = field(default_factory=list)    # [(row, name)]: birth and renames
    parent: int | None = None      # lane it branches off at `start`
    joins: list = field(default_factory=list)    # lanes joining into its birth (ROI 연산 inputs)
    used_to: int = -1              # last row where it is solid (its last use)
    stub: bool = False             # a 「나머지」 output nobody uses: a short faint branch

    def name_at(self, row) -> str:
        """The lane's name seen by a stage at ``row``."""
        out = ''
        for r, n in self.names:
            if r < row:
                out = n
        return out or (self.names[0][1] if self.names else '')

    @property
    def last_name(self) -> str:
        return self.names[-1][1] if self.names else ''


@dataclass
class FlowRow:
    i: int
    group: str
    title: str
    io: str
    enabled: bool = True
    ins: list = field(default_factory=list)      # lane keys read
    outs: list = field(default_factory=list)     # lane keys made / renamed
    value_in: bool = False
    value_out: bool = False
    on_value: bool = False         # node sits on the value lane (측정값 연산, 그래프)
    band: bool = False             # 검토 / 저장: across every lane alive here
    missing: list = field(default_factory=list)  # input names made by no earlier stage
    tables: list = field(default_factory=list)   # measurement / value names it makes


@dataclass
class FlowLayout:
    rows: list
    lanes: dict                    # key -> Lane
    order: list                    # lane keys from left to right (value lane last)
    image: int | None = None
    value: int | None = None

    def lane_of(self, name, row=None) -> Lane | None:
        """The lane carrying ``name`` (at ``row``, if given)."""
        for k in self.order:
            ln = self.lanes[k]
            if ln.kind != 'roi':
                continue
            for r, n in ln.names:
                if n == name and (row is None or r < row):
                    return ln
        return None

    def uses(self, name) -> list:
        """Stage indices that read ``name``."""
        return [r.i for r in self.rows if r.enabled and name in _inputs(self._spec.stages[r.i])]

    def maker(self, name) -> int | None:
        for k in self.order:
            for r, n in self.lanes[k].names:
                if n == name and self.lanes[k].kind == 'roi':
                    return r
        return None


def _inputs(st) -> list:
    """ROI names a stage reads (v4 kinds via `pipeline.stage_inputs`, v2 kinds by their settings)."""
    k, s = st['kind'], st.get('settings') or {}
    if k == 'op':
        a = s.get('action') or {}
        return [x for x in (s.get('input'), a.get('with')) if x]
    if k == 'measure.intensity':
        return [t.get('object') for t in s.get('targets') or [] if t.get('object')]
    if k == 'measure.count':
        return [x for x in (s.get('object'), s.get('parent')) if x]
    if k == 'measure.mina':
        return ['미토 조각']
    out = P.stage_inputs(st)
    for n in P.STAGES.get(k, {}).get('needs') or []:
        if n not in out:
            out.append(n)
    return out


def _value_in(st) -> bool:
    k, s = st['kind'], st.get('settings') or {}
    if k in ('calc.values', 'end.graph'):
        return True
    if k == 'roi.filter':
        from . import pipeline_roi as R
        return any(str(c[0]).partition(':')[0] not in R.NATIVE for c in s.get('conds') or [] if c)
    return False


def _value_out(st) -> bool:
    return st['kind'].startswith('measure.') or st['kind'] == 'calc.values'


def layout(spec) -> FlowLayout:
    """Lanes and rows of a pipeline (see the module docstring for the rules)."""
    stages = spec.stages
    rows, lanes, order = [], {}, []
    used_rows = {}                     # name -> rows that read it
    for i, st in enumerate(stages):
        if st.get('enabled', True):
            for n in _inputs(st):
                used_rows.setdefault(n, []).append(i)

    def later_use(name, i):
        return any(r > i for r in used_rows.get(name, ()))

    colours = iter(LANE_COLORS * 4)
    cur = {}                           # name -> lane key carrying it now

    def new_lane(kind, colour, start, name=None, parent=None, after=None, stub=False):
        key = len(lanes)
        ln = Lane(key, kind, colour, start, [(start, name)] if name else [], parent, [], start, stub)
        lanes[key] = ln
        if after is not None and after in order:
            # right of `after` and of the lanes already branched off it
            pos = order.index(after) + 1
            while pos < len(order) and lanes[order[pos]].kind == 'roi' and _descends(lanes, order[pos], after):
                pos += 1
            order.insert(pos, key)
        else:
            order.append(key)
        if name:
            cur[name] = key
        return ln

    def from_image(st):
        # detections, and trackers / measurements that read no ROI, start from the image
        g = P.stage_group(st)
        return g == 'detect' or (g in ('roi_track', 'track', 'measure') and not _inputs(st))

    need_image = any(st['kind'] in ('start.load', 'start.auto_group') or from_image(st) for st in stages)
    image = new_lane('image', 'gray', -1, '이미지') if need_image else None
    ptracks = []                       # names made by particle tracking (cells for 세포질 추적)
    value = None
    for i, st in enumerate(stages):
        k, s = st['kind'], st.get('settings') or {}
        g = P.stage_group(st)
        row = FlowRow(i, g, P.stage_title(st), P.stage_io(st) if k in P.V4_KINDS else P.stage_summary(st),
                      st.get('enabled', True))
        rows.append(row)
        if not row.enabled:
            continue
        ins = _inputs(st)
        if k == 'roi.track' and not s.get('input') and s.get('algorithm') == 'cytosol' \
                and (s.get('cell_track') or {}).get('algorithm') == 'particle' and ptracks:
            ins = ins + [ptracks[-1]]          # its cells come from that particle tracking (shown as an input)
        row.missing = [n for n in ins if n not in cur]
        row.ins = list(dict.fromkeys(cur[n] for n in ins if n in cur))
        for n in ins:
            if n in cur:
                ln = lanes[cur[n]]
                ln.used_to = max(ln.used_to, i)
        made = P.produced(st)
        if k == 'roi.track' and s.get('algorithm', 'particle') == 'particle':
            ptracks.extend(made)
        if from_image(st) and image is not None:
            row.ins = [image.key] + row.ins
            image.used_to = max(image.used_to, i)
        if g == 'detect':
            for n in made:
                if n in cur:
                    continue
                ln = new_lane('roi', next(colours), i, n, parent=image.key if image else None)
                row.outs.append(ln.key)
        elif k in ('roi.filter', 'roi.track') or (k == 'op' and (s.get('action') or {}).get('do') in ('keep', 'drop')):
            src = s.get('input')
            main = s.get('out') if k != 'op' else s.get('out')
            rest = s.get('rest') if k in ('roi.filter', 'op') else ''
            if src in cur and main:
                ln = lanes[cur[src]]
                if not later_use(src, i) and ln.last_name == src:
                    ln.names.append((i, main))         # the lane goes on under the new name
                    cur[main] = ln.key
                    ln.used_to = max(ln.used_to, i)
                    row.outs.append(ln.key)
                else:
                    b = new_lane('roi', ln.color, i, main, parent=ln.key, after=ln.key)
                    row.outs.append(b.key)
            elif main:
                b = new_lane('roi', next(colours), i, main, parent=image.key if image else None)
                row.outs.append(b.key)
            if rest:
                par = cur.get(src)
                stub = not later_use(rest, i)
                colour = lanes[par].color if par is not None else next(colours)
                b = new_lane('roi', colour, i, rest, parent=par, after=par, stub=stub)
                row.outs.append(b.key)
        else:
            for n in made:
                if n in cur and lanes[cur[n]].start < i:
                    continue
                after = max(row.ins, key=order.index) if row.ins else None
                ln = new_lane('roi', next(colours), i, n, after=after)
                ln.joins = [x for x in row.ins if lanes[x].kind == 'roi']
                row.outs.append(ln.key)
        row.value_in = _value_in(st)
        row.value_out = _value_out(st)
        row.tables = P.produced_tables(st) + ([s['out']] if k == 'calc.values' and s.get('out') else [])
        if k in ('calc.values', 'end.graph') or (row.value_out and not _inputs(st) and image is None):
            row.on_value = True
        if row.value_out and value is None:
            value = new_lane('value', 'gray', i, '측정값')
        if value is not None and (row.value_in or row.value_out):
            value.used_to = max(value.used_to, i)
        if k in ('human.review', 'end.export'):
            row.band = True
            if k == 'end.export' and value is not None:
                value.used_to = max(value.used_to, i)
        if g in ('start',) and image is not None:
            row.ins = [image.key]
            image.used_to = max(image.used_to, i)
    if value is not None:              # the value lane is always the right-most
        order.remove(value.key)
        order.append(value.key)
    out = FlowLayout(rows, lanes, order, image.key if image else None, value.key if value else None)
    out._spec = spec
    return out


def _descends(lanes, key, root) -> bool:
    while key is not None:
        if key == root:
            return True
        key = lanes[key].parent
    return False


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------
