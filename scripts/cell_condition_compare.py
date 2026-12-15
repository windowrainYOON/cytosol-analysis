"""Compare per-cell pHrodo / Cy5 (cell - ring) between two experiments imaged with the same settings.

usage: python scripts/cell_condition_compare.py OUT NAME_A A.csv NAME_B B.csv [--scale-b F]

A.csv / B.csv are scripts/cell_local_bg.py outputs (long_cell rows used).  --scale-b divides
experiment B's pHrodo values (exposure correction when the settings differ).
Writes en_condition_compare.png and condition_timepoints.csv (per-cell values at 1 / 3.5 / 6 / 9 / 11 h,
Mann-Whitney p) into OUT.
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

COLORS = ('#1f77b4', '#d62728')
POINTS = (1.0, 3.5, 6.0, 9.0, 11.0)


def load(path, scale=1.0):
    d = pd.read_csv(path)
    d = d[d['long_cell'].astype(str) == 'True'].copy()
    for c in ('green', 'green_cell', 'green_ring'):
        d[c] = d[c] / scale
    d['ratio_gc'] = d['green'] / d['cy5'].where(d['cy5'] > 1)
    base = d[(d.t_h >= 1) & (d.t_h <= 1.7)].groupby('cell_uid')['green'].median()
    d['rise'] = d['green'] - d['cell_uid'].map(base)
    d['tb'] = (d['t_h'] * 3).round() / 3          # 20-min bins
    return d


def at(d, col, t, w=0.5):
    s = d[(d.t_h >= t - w) & (d.t_h <= t + w)]
    return s.groupby('cell_uid')[col].median().dropna()


def band(ax, d, col, color, label):
    g = d.groupby('tb')[col]
    m, lo, hi = g.median(), g.quantile(.25), g.quantile(.75)
    ax.plot(m.index, m.values, color=color, lw=2, label=label)
    ax.fill_between(m.index, lo.values, hi.values, color=color, alpha=.18, lw=0)


def main():
    args = sys.argv[1:]
    scale = 1.0
    if '--scale-b' in args:
        i = args.index('--scale-b'); scale = float(args[i + 1]); del args[i:i + 2]
    out, na, fa, nb, fb = Path(args[0]), args[1], args[2], args[3], args[4]
    out.mkdir(parents=True, exist_ok=True)
    A, B = load(fa), load(fb, scale)
    rows = []
    for col, name in (('green', 'pHrodo cell-ring'), ('rise', 'pHrodo rise from 1-1.7 h'),
                      ('cy5', 'Cy5 cell-ring'), ('green_ring', 'pHrodo ring'),
                      ('ratio_gc', 'pHrodo / Cy5')):
        for t in POINTS:
            a, b = at(A, col, t), at(B, col, t)
            p = mannwhitneyu(a, b).pvalue if len(a) > 2 and len(b) > 2 else np.nan
            rows.append(dict(measure=name, t_h=t, **{f'{na} median': a.median(), f'{na} n': len(a),
                                                       f'{nb} median': b.median(), f'{nb} n': len(b)}, p=p))
    tab = pd.DataFrame(rows)
    tab.to_csv(out / 'condition_timepoints.csv', index=False)

    fig, axs = plt.subplots(2, 3, figsize=(15, 8.5))
    panels = (('green', 'pHrodo (cell - ring)'), ('rise', 'pHrodo rise from 1-1.7 h'),
              ('cy5', 'Cy5 (cell - ring)'), ('green_ring', 'pHrodo ring (around cell)'),
              ('ratio_gc', 'pHrodo / Cy5'))
    for ax, (col, title) in zip(axs.flat, panels):
        for d, c, n in ((A, COLORS[0], na), (B, COLORS[1], nb)):
            band(ax, d, col, c, f'{n} (n={d.cell_uid.nunique()})')
        ax.set_title(title); ax.set_xlabel('Time (h)')
        ax.axhline(0, color='0.7', lw=.6)
        ax.spines[['top', 'right']].set_visible(False)
    if 'ratio_gc' in A:
        lim = np.nanpercentile(pd.concat([A.ratio_gc, B.ratio_gc]), [2, 98])
        axs.flat[4].set_ylim(min(0, lim[0]), lim[1])
    axs.flat[0].legend(frameon=False, loc='upper left')
    # per-cell values at 6 and 11 h
    ax = axs.flat[5]
    pos, data, cols, labels = [], [], [], []
    for k, t in enumerate((3.5, 6.0, 11.0)):
        for j, (d, c) in enumerate(((A, COLORS[0]), (B, COLORS[1]))):
            v = at(d, 'green', t).values
            data.append(v); pos.append(k * 3 + j); cols.append(c)
        p = tab[(tab.measure == 'pHrodo cell-ring') & (tab.t_h == t)].p.iloc[0]
        labels.append((k * 3 + .5, f'{t:g} h\np={p:.2g}'))
    bp = ax.boxplot(data, positions=pos, widths=.7, patch_artist=True, showfliers=False)
    for b, c in zip(bp['boxes'], cols):
        b.set_facecolor(c); b.set_alpha(.35)
    for x, v, c in zip(pos, data, cols):
        ax.scatter(np.full(len(v), x) + np.random.uniform(-.2, .2, len(v)), v, s=8, color=c)
    ax.set_xticks([l[0] for l in labels], [l[1] for l in labels])
    ax.set_title('pHrodo (cell - ring) per cell'); ax.spines[['top', 'right']].set_visible(False)
    note = 'same imaging settings' if scale == 1 else f'{nb} pHrodo / {scale:g}'
    fig.suptitle(f'{na} vs {nb}: per-cell brightness, median ± IQR ({note})')
    fig.tight_layout()
    fig.savefig(out / 'en_condition_compare.png', dpi=150)
    print(tab.to_string())
    print('saved', out / 'en_condition_compare.png')


if __name__ == '__main__':
    main()
