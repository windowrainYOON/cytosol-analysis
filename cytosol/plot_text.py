"""Legend text that fits its own fixed space (owner request 2026-12-01, v0.77):
long legend labels (group / file names) are wrapped to the width given to the
legend instead of widening it, so the legend never squeezes the plot area."""
from __future__ import annotations

import re

_TOKENS = re.compile(r'[^\s,;_/\-]+[\s,;_/\-]*|[\s,;_/\-]+')


def _measure(fig, prop):
    """Text width in figure pixels: the canvas renderer when there is one,
    else an estimate (CJK characters count about twice)."""
    from matplotlib.font_manager import FontProperties

    fp = FontProperties(**prop) if isinstance(prop, dict) else prop
    renderer = None
    try:
        renderer = fig.canvas.get_renderer()
    except Exception:  # noqa: BLE001
        renderer = None
    if renderer is not None and hasattr(renderer, 'get_text_width_height_descent'):
        def width(s):
            try:
                return renderer.get_text_width_height_descent(s, fp, ismath=False)[0]
            except Exception:  # noqa: BLE001
                return _estimate(s, fp, fig)
        return width
    return lambda s: _estimate(s, fp, fig)


def _estimate(s, fp, fig):
    pt = fp.get_size_in_points()
    units = sum(1.0 if ord(c) > 0x2e80 else 0.58 for c in s)
    return units * pt * fig.dpi / 72


def wrap(text: str, width_px: float, fig, prop) -> str:
    """text broken into lines of at most width_px (at spaces, commas, _ - /;
    a word longer than the line is cut)."""
    if not text or width_px <= 0:
        return text
    width = _measure(fig, prop)
    out = []
    for para in str(text).split('\n'):
        line = ''
        for tok in _TOKENS.findall(para):
            if width(line + tok.rstrip()) <= width_px or not line:
                line += tok
                while width(line.rstrip()) > width_px and len(line) > 1:  # one word too long
                    cut = len(line) - 1
                    while cut > 1 and width(line[:cut]) > width_px:
                        cut -= 1
                    out.append(line[:cut])
                    line = line[cut:]
            else:
                out.append(line.rstrip())
                line = tok
        out.append(line.rstrip())
    return '\n'.join(out)
