import os
import pickle, numpy as np, pandas as pd, sys
WORK = os.environ.get("RESTING_WORK", "/tmp/resting_orders")
pd.set_option('display.width',250); pd.set_option('display.max_rows',500)
pr=pd.read_pickle(os.path.join(WORK,'prints.pkl'))
rng=np.random.default_rng(8)
days=np.sort(pr.day.unique()); D=len(days)
BI=rng.integers(0,D,(2000,D))
pr['c']=np.where(pr.sign>0,pr.px,100-pr.px)
pr['band']=pd.cut(pr.c,[0,10,25,40,60,75,90,100],right=False,labels=['01-09','10-24','25-39','40-59','60-74','75-89','90-99'])
pr['size']=pd.cut(pr.q,[0,10,100,1000,1e9],right=False,labels=['<10','10-99','100-999','1000+'])
pr['w1']=1.0; pr['wc']=np.minimum(pr.q,100)
COLS=['m60','m300','m600','m1800','mS']
def cell(df,keys,w='w1',cols=COLS):
    out=[]
    for k,g in df.groupby(keys,observed=True):
        r=dict(zip(keys,k if isinstance(k,tuple) else (k,))); r['n']=len(g); r['games']=g.ev.nunique()
        for c in cols:
            ok=g[c].notna()
            x=(g[c]*g[w])[ok]; ww=g[w][ok]
            num=x.groupby(g.day[ok]).sum().reindex(days,fill_value=0).values; den=ww.groupby(g.day[ok]).sum().reindex(days,fill_value=0).values
            est=num.sum()/den.sum()
            b=num[BI].sum(1)/np.maximum(den[BI].sum(1),1e-9)
            lo,hi=np.percentile(b,[2.5,97.5])
            r[c]=f"{est:+.2f} [{lo:+.2f},{hi:+.2f}]"; r[c+'_lo']=lo
        out.append(r)
    o=pd.DataFrame(out); 
    return o
def show(title,o):
    print('\n##',title); print(o[[c for c in o.columns if not c.endswith('_lo')]].to_string(index=False))
    return o
if __name__=="__main__":
    # sanity: taker side vs candle quotes & gross impact
    pr['gross60']=pr.m60+pr.fee
    print('share yes-taker',(pr.sign<0).mean(), 'gross m60 mean',pr.gross60.mean(),'fee mean',pr.fee.mean())
    pr['pre']=pr.ph==0
    allr=[]
    allr.append(show('ALL prints, per print',cell(pr.assign(a=1),['a'])))
    allr.append(show('ALL, per contract capped 100',cell(pr.assign(a=1),['a'],'wc')))
    allr.append(show('ALL, full volume',cell(pr.assign(a=1),['a'],'q')))
    allr.append(show('phase (0=pregame,5=OT) per print',cell(pr,['ph'])))
    allr.append(show('phase x band (maker purchase price), per print',cell(pr,['ph','band'])))
    allr.append(show('phase x band, capped contracts',cell(pr,['ph','band'],'wc')))
    allr.append(show('pre/in x size',cell(pr,['pre','size'])))
    allr.append(show('pre/in x spread',cell(pr.assign(sp=np.minimum(pr.spr,3)),['pre','sp'])))
    q4=pr[pr.ph==4].copy(); q4['tl']=pd.cut(q4.left,[-1,120,360,720],labels=['<2m','2-6m','6-12m'])
    allr.append(show('Q4 time left x band',cell(q4,['tl','band'])))
    allr.append(show('maker side home-long(+1)/home-short(-1) x pre',cell(pr,['pre','sign'])))
    allr.append(show('THROUGH (sweep, same-ts non-terminal) phase',cell(pr[pr.sweep],['ph'])))
    allr.append(show('THROUGH 5s phase x band',cell(pr[pr.thr5],['ph','band'])))
    allr.append(show('NOT through 5s, phase x band',cell(pr[~pr.thr5],['ph','band'])))
    tot=sum(len(o)*5 for o in allr); pos=sum((o[[c+'_lo' for c in COLS]]>0).values.sum() for o in allr)
    print('looks',tot,'cells with lower bound >0:',pos)
