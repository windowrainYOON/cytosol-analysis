"""Particle brightness inside vs outside cells, two experiments (tracks_points.csv of the pipeline).

usage: python scripts/particle_inout_compare.py OUT NAME_A A_points.csv NAME_B B_points.csv
Long tracks only (class != short); location 'outside' vs cytosol / nucleus = inside.  Per image
medians per 20-min bin; lines = median of images, band = IQR of images.
Writes en_particle_inout.png and particle_inout_per_image.csv into OUT.
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

G, C = 'I_CH0 ex474/em515', 'I_CH1 ex635/em698'
R = 'ratio_CH0 ex474/em515_CH1 ex635/em698'
COL = ('#1f77b4', '#d62728')


def load(f):
    d = pd.read_csv(f, usecols=['image', 'class', 'time_min', 'location', G, C, R])
    d = d[d['class'] != 'short'].copy()
    d['loc'] = np.where(d.location == 'outside', 'outside', 'inside')
    d['tb'] = (d.time_min / 20).round() / 3
    return d


def main():
    out, na, fa, nb, fb = Path(sys.argv[1]), *sys.argv[2:6]
    out.mkdir(parents=True, exist_ok=True)
    ex = [(na, load(fa), COL[0]), (nb, load(fb), COL[1])]
    fig, axs = plt.subplots(2, 4, figsize=(19, 8.5))
    rows = []
    for k, (col, title) in enumerate(((G, 'pHrodo (particle - ring bg)'), (C, 'Cy5 (particle - ring bg)'),
                                      (R, 'pHrodo / Cy5 per particle'))):
        ax = axs[0, k]
        for name, d, c in ex:
            im = d.groupby(['image', 'tb', 'loc'])[col].median().unstack('loc')
            for loc, ls in (('inside', '-'), ('outside', '--')):
                g = im[loc].groupby('tb')
                m = g.median()
                ax.plot(m.index, m.values, ls, color=c, lw=2, label=f'{name} {loc}')
                if loc == 'inside':
                    ax.fill_between(m.index, g.quantile(.25), g.quantile(.75), color=c, alpha=.15, lw=0)
            # in/out ratio per image over time
            r = (im['inside'] / im['outside']).groupby('tb')
            axs[1, k].plot(r.median().index, r.median().values, color=c, lw=2, label=name)
            axs[1, k].fill_between(r.median().index, r.quantile(.25), r.quantile(.75), color=c, alpha=.15, lw=0)
        ax.set_title(title); ax.set_xlabel('Time (h)')
        axs[1, k].set_title(f'{title.split(" (")[0].split(" per")[0]}: inside / outside')
        axs[1, k].axhline(1, color='0.5', lw=.8, ls=':'); axs[1, k].set_xlabel('Time (h)')
        axs[1, k].set_ylim(0.5, 2.5)  # first frame (few particles) is off scale
        if col == R:
            ax.set_ylim(0, None)
    # per-image in/out ratio, 2-5 h and 8-12 h
    for j, (lo, hi) in enumerate(((2, 5), (8, 12))):
        ax = axs[j, 3]
        pos, labels = 0, []
        for col, lab in ((G, 'pHrodo'), (C, 'Cy5'), (R, 'pHrodo/Cy5')):
            for i, (name, d, c) in enumerate(ex):
                s = d[(d.time_min >= lo * 60) & (d.time_min < hi * 60)]
                m = s.groupby(['image', 'loc'])[col].median().unstack()
                r = m.inside / m.outside
                p = wilcoxon(m.inside, m.outside).pvalue if len(m) > 5 else np.nan
                rows.append(dict(window=f'{lo}-{hi} h', measure=lab, experiment=name, n_images=len(m),
                                 in_out_median=r.median(), wilcoxon_p=p,
                                 per_image=';'.join(f'{v:.2f}' for v in r)))
                x = pos + i * .8
                ax.bar(x, r.median(), width=.7, color=c, alpha=.35)
                ax.scatter(np.full(len(r), x) + np.random.uniform(-.2, .2, len(r)), r, s=14, color=c)
                ax.text(x, max(r.max(), 1) + .05 + .12 * i, f'p={p:.2g}', ha='center', fontsize=8, color=c)
            labels.append((pos + .4, lab)); pos += 2.2
        ax.axhline(1, color='0.5', lw=.8, ls=':')
        ax.set_xticks([l[0] for l in labels], [l[1] for l in labels])
        ax.set_title(f'inside / outside per image, {lo}-{hi} h')
    axs[0, 0].legend(frameon=False, fontsize=8, loc='upper left')
    axs[1, 0].legend(frameon=False, fontsize=8)
    for ax in axs.flat:
        ax.spines[['top', 'right']].set_visible(False)
    fig.suptitle(f'Particle brightness inside vs outside cells (long tracks; line = median of images, '
                 f'band = IQR of images)')
    fig.tight_layout()
    fig.savefig(out / 'en_particle_inout.png', dpi=150)
    pd.DataFrame(rows).to_csv(out / 'particle_inout_per_image.csv', index=False)
    print(pd.DataFrame(rows).drop(columns='per_image').to_string())


if __name__ == '__main__':
    main()
