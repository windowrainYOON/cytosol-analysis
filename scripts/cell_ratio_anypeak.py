"""pHrodo / Cy5 peak at any time then a fall, per cell (cell_local_bg.csv of 261208 / 261124 / 261118). usage: python scripts/cell_ratio_anypeak.py OUT.csv
Rule: peak (not a 1-frame spike) >= 1.5 x the lowest earlier ratio, ratio 1-3 h after the peak >= 30 % lower, pHrodo fall - Cy5 fall >= 0.2."""
import pandas as pd, numpy as np, sys
def nmed(a): return np.nanmedian(a) if np.isfinite(a).any() else np.nan
def scan(f, name):
    d=pd.read_csv(f); d=d[d.long_cell.astype(str)=='True'].sort_values(['cell_uid','frame'])
    rows=[]
    for u,g in d.groupby('cell_uid'):
        t=g.t_h.values; gr=g.green.rolling(3,center=True,min_periods=1).median().values
        cy=g.cy5.rolling(3,center=True,min_periods=1).median().values
        r=np.where(cy>=3,gr/np.maximum(cy,1e-9),np.nan)
        ok=(t>=0.67)&(t<=t.max()-1.0)&np.isfinite(r)&(cy>=5)
        if ok.sum()<3: continue
        i=int(np.nanargmax(np.where(ok,r,np.nan)))
        post=(t>=t[i]+1)&(t<=t[i]+3); pre=(t>=0.67)&(t<t[i])
        if post.sum()<3 or not np.isfinite(r[pre]).any(): continue
        rp=r[i]; base=np.nanmin(r[pre]); rpost=nmed(r[post])
        near=np.abs(np.arange(len(t))-i)<=2
        width=int((r[near]>=0.8*rp).sum())
        gf=(gr[i]-nmed(gr[post]))/gr[i] if gr[i]>0 else np.nan
        cf=(cy[i]-nmed(cy[post]))/cy[i]
        rows.append(dict(exp=name,cell=u,t_peak=t[i],rise=rp/base if base>0 else np.nan,fall=(rp-rpost)/rp,
            pH_fall=gf,cy_fall=cf,dec=gf-cf,width=width,cy_peak=cy[i],pH_peak=gr[i]))
    R=pd.DataFrame(rows)
    R['pick']=(R.rise>=1.5)&(R.fall>=0.3)&(R.dec>=0.2)&(R.width>=2)
    return R
B="/Volumes/CW MD/Microscopy(2026)/Tomocube/"
E=[('0 nM 261208',B+"261208/Processed/261208_261118 TCF_2026-12-09_1001/세포 단위 밝기/세포별 주변 배경/cell_local_bg.csv"),
   ('100 nM 261124',B+"261124/Processed/261124_261118 TCF_2026-11-25_0110/세포 단위 밝기/세포별 주변 배경/cell_local_bg.csv"),
   ('0 nM 261118',B+"261118/CytosolViewer 입자추적 T001P01-14/통합 분석/세포 단위 밝기/세포별 주변 배경/cell_local_bg.csv")]
A=pd.concat([scan(f,n) for n,f in E]); A.to_csv(sys.argv[1],index=False)
pd.set_option('display.width',250)
for n,g in A.groupby('exp',sort=False):
    print(n,len(g),'picked',g.pick.sum(),' dec>=0.5:',(g.pick&(g.dec>=.5)).sum())
    print(g[g.pick].sort_values('dec',ascending=False)[['cell','t_peak','rise','fall','pH_fall','cy_fall','dec','width','cy_peak']].round(2).to_string())
