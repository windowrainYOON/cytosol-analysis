"""Cells whose pHrodo / Cy5 ratio rises then falls (pHrodo falls more than Cy5), two experiments.

usage: python scripts/cell_ratio_transient.py OUT NAME_A A.csv NAME_B B.csv
A.csv / B.csv = scripts/cell_local_bg.py outputs (long cells).  Per cell, 3-frame rolling median of
green (pHrodo) and cy5 (cell - ring); ratio only where Cy5 >= 3.
peak = ratio max at 2-6 h, base = median 1-1.7 h, late = median 7-9.5 h.
Rule: peak >= 1.5 x base, ratio fall (peak - late) / peak >= 0.3, pHrodo fall - Cy5 fall >= 0.2
(falls as fractions of their own value at the ratio peak), Cy5 at the peak >= 5.
Writes ratio_cells.csv, ratio_transient_cells_<name>.csv, en_ratio_transient.png.
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

COL = ('#1f77b4', '#d62728')


def nmed(a, m):
    a = a[m]
    return np.nanmedian(a) if np.isfinite(a).any() else np.nan


def cells(f):
    d = pd.read_csv(f)
    d = d[d.long_cell.astype(str) == 'True'].sort_values(['cell_uid', 'frame'])
    rows, curves = [], {}
    for u, g in d.groupby('cell_uid'):
        t = g.t_h.values
        gr = g.green.rolling(3, center=True, min_periods=1).median().values
        cy = g.cy5.rolling(3, center=True, min_periods=1).median().values
        r = np.where(cy >= 3, gr / np.maximum(cy, 1e-9), np.nan)
        w = (t >= 2) & (t <= 6)
        if not np.isfinite(r[w]).any():
            continue
        i = int(np.nanargmax(np.where(w, r, np.nan)))
        late = (t >= 7) & (t <= 9.5)
        rb, rp, rl = nmed(r, (t >= 1) & (t <= 1.7)), r[i], nmed(r, late)
        gf = (gr[i] - nmed(gr, late)) / gr[i] if gr[i] > 0 else np.nan
        cf = (cy[i] - nmed(cy, late)) / cy[i]
        rows.append(dict(cell=u, t_peak=t[i], ratio_base=rb, ratio_peak=rp, ratio_late=rl,
                         ratio_rise=rp / rb if rb > 0 else np.nan, ratio_fall=(rp - rl) / rp,
                         pHrodo_fall=gf, cy5_fall=cf, pHrodo_peak=gr[i], cy5_peak=cy[i]))
        curves[u] = (t, gr, cy, r)
    R = pd.DataFrame(rows)
    R['pick'] = ((R.ratio_rise >= 1.5) & (R.ratio_fall >= .3) & (R.pHrodo_fall - R.cy5_fall >= .2)
                 & (R.cy5_peak >= 5))
    return R, curves


def main():
    out, na, fa, nb, fb = Path(sys.argv[1]), *sys.argv[2:6]
    out.mkdir(parents=True, exist_ok=True)
    ex = []
    for name, f, c in ((na, fa, COL[0]), (nb, fb, COL[1])):
        R, cv = cells(f)
        R.insert(0, 'experiment', name)
        R[R.pick].to_csv(out / f'ratio_transient_cells_{name}.csv', index=False)
        ex.append((name, R, cv, c))
    pd.concat([e[1] for e in ex]).to_csv(out / 'ratio_cells.csv', index=False)
    picks = [(n, u) for n, R, _, _ in ex for u in R[R.pick].cell]
    ncol = 4
    nrow = 1 + int(np.ceil(max(len(picks), 1) / ncol))
    fig = plt.figure(figsize=(4.6 * ncol, 3.6 * nrow))
    gs = fig.add_gridspec(nrow, ncol)
    ax = fig.add_subplot(gs[0, 0:2])
    for name, R, cv, c in ex:
        ok = R.cy5_peak >= 5
        ax.scatter(R.pHrodo_fall[ok], R.cy5_fall[ok], s=16, facecolors='none', edgecolors=c,
                   label=f'{name} (n={ok.sum()})')
        p = R[R.pick]
        ax.scatter(p.pHrodo_fall, p.cy5_fall, s=36, color=c, label=f'{name} ratio-transient ({len(p)})')
    lim = (-1.2, 1.2)
    ax.plot(lim, lim, color='0.6', lw=.8)
    ax.plot(lim, (lim[0] - .2, lim[1] - .2), color='0.6', lw=.8, ls=':')
    ax.set_xlim(lim); ax.set_ylim(-2, 1.2)
    ax.set_xlabel('pHrodo fall (ratio peak → 7-9.5 h)'); ax.set_ylabel('Cy5 fall (same times)')
    ax.set_title('Per cell: pHrodo vs Cy5 fall (diagonal = fall together)')
    ax.legend(frameon=False, fontsize=8, loc='lower right')
    ax = fig.add_subplot(gs[0, 2:4])
    for name, R, cv, c in ex:
        ts = np.arange(0, 11.7, 1 / 3)
        mat = np.array([np.interp(ts, cv[u][0], cv[u][3] / np.nanmax(cv[u][3][(cv[u][0] >= 2) & (cv[u][0] <= 6)]))
                        for u in R[R.cy5_peak >= 5].cell])
        ax.plot(ts, np.nanmedian(mat, 0), color=c, lw=2, label=f'{name} all cells')
        if R.pick.any():
            mp = np.array([np.interp(ts, cv[u][0], cv[u][3] / np.nanmax(cv[u][3][(cv[u][0] >= 2) & (cv[u][0] <= 6)]))
                           for u in R[R.pick].cell])
            ax.plot(ts, np.nanmedian(mp, 0), color=c, lw=2, ls='--', label=f'{name} ratio-transient')
    ax.axvspan(2, 6, color='0.9', zorder=0)
    ax.set_xlabel('Time (h)'); ax.set_ylabel('pHrodo / Cy5 (÷ 2-6 h max)')
    ax.set_title('pHrodo / Cy5, median of cells'); ax.legend(frameon=False, fontsize=8)
    for k, (name, u) in enumerate(picks):
        cv = dict((e[0], e[2]) for e in ex)[name]
        t, gr, cy, r = cv[u]
        a = fig.add_subplot(gs[1 + k // ncol, k % ncol])
        a.plot(t, gr / np.nanmax(gr), color='tab:green', label='pHrodo')
        a.plot(t, cy / np.nanmax(cy), color='tab:red', label='Cy5')
        a.plot(t, r / np.nanmax(r[(t >= 2) & (t <= 6)]), color='k', lw=2, label='pHrodo/Cy5')
        a.axvspan(2, 6, color='0.92', zorder=0)
        a.set_ylim(-.1, 1.3); a.set_xlabel('Time (h)')
        img, c = u.split('::')
        a.set_title(f'{name} {img[-3:]} cell {c}', fontsize=10)
        if k == 0:
            a.legend(frameon=False, fontsize=8)
    for a in fig.axes:
        a.spines[['top', 'right']].set_visible(False)
    fig.suptitle('Cells whose pHrodo / Cy5 rises then falls (pHrodo falls more than Cy5); curves ÷ own max')
    fig.tight_layout()
    fig.savefig(out / 'en_ratio_transient.png', dpi=140)
    for name, R, _, _ in ex:
        print(name, 'cells', len(R), 'picked', int(R.pick.sum()))
        print(R[R.pick].drop(columns=['experiment']).round(3).to_string())


if __name__ == '__main__':
    main()
