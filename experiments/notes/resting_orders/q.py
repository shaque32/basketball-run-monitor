import os
import pickle, numpy as np, pandas as pd
from tab import cell, show
WORK = os.environ.get("RESTING_WORK", "/tmp/resting_orders")
G=pickle.load(open(os.path.join(WORK,'games.pkl'),'rb'))
rows=[]; dep=[]
for g in G:
    c=g['candles'].dropna(); c=c[(c.ask>c.bid)]
    if len(c)<60: continue
    ce=c.end.values.astype(float); cb=c.bid.values/100.; ca=c.ask.values/100.
    o=np.argsort(g['t'],kind='stable'); t=g['t'][o]/1e9; px=g['px'][o]/100.; q=g['q'][o]/100.; yes=g['yes'][o]
    tip=float(g['recv'][0]); val=100.*g['home_win']
    it=np.searchsorted(ce,tip,side='right')-1
    if it<0: continue
    midtip=(cb[it]+ca[it])/2
    pre=t<tip
    dep.append((g['ev'],q[pre].sum(),pre.sum(),(tip-t[0])/60, (tip-ce[0])/60))
    for lead in (25,15,5):
        i=np.searchsorted(ce,tip-lead*60,side='right')-1
        if i<0: continue
        e=ce[i]; b=cb[i]; a=ca[i]
        if a-b>3: continue
        lo=np.searchsorted(t,e+5); hi=np.searchsorted(t,tip)
        P=px[lo:hi];Y=yes[lo:hi];Q=q[lo:hi];T=t[lo:hi]
        for side,L in ((1,b),(-1,a)):
            if side==1: thr=P<L; at=(~Y)&(P==L)
            else: thr=P>L; at=Y&(P==L)
            cum=np.cumsum(np.where(at,Q,0))
            ft=np.argmax(thr) if thr.any() else None
            fee=1.75*(L/100)*(1-L/100)
            for Qa in (0,500,2000,10000,50000,np.inf):
                k=None
                if np.isfinite(Qa):
                    w=np.where((cum>Qa) if Qa>0 else at)[0]
                    if len(w): k=w[0]
                if ft is not None and (k is None or ft<k): k=ft
                filled=k is not None
                rows.append(dict(ev=g['ev'],day=g['day'],lead=lead,side=side,L=L,Qa=Qa,filled=filled,
                    tipm=side*(midtip-L)-fee if filled else np.nan, setl=side*(val-L)-fee if filled else np.nan,
                    tipm0=(side*(midtip-L)-fee) if filled else 0.0, wait=(T[k]-e)/60 if filled else np.nan, volat=cum[-1] if len(cum) else 0))
d=pd.DataFrame(rows); d['w1']=1.0
dp=pd.DataFrame(dep,columns=['ev','vol','n','mins_trades','mins_candles']); print(dp.describe().T)
print('pregame volume printed at our level on our side until tip (contracts), quantiles by lead'); print(d[d.Qa==0].groupby('lead').volat.describe())
print(d.groupby(['lead','Qa']).agg(n=('filled','size'),fill=('filled','mean'),wait=('wait','median')))
o=show('per FILL: mark at tip mid / settlement',cell(d[d.filled],['lead','Qa'],cols=['tipm','setl']))
o2=show('per ORDER (unfilled=0): mark at tip mid',cell(d,['lead','Qa'],cols=['tipm0']))
o3=show('per fill pooled leads',cell(d[d.filled],['Qa'],cols=['tipm','setl']))
o4=show('per fill, Qa x side',cell(d[d.filled],['Qa','side'],cols=['tipm','setl']))
print('looks',2*len(o)+len(o2)+2*len(o3)+2*len(o4))
