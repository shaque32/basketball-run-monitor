import os
import pickle, numpy as np, pandas as pd
WORK = os.environ.get("RESTING_WORK", "/tmp/resting_orders")
G=pickle.load(open(os.path.join(WORK,'games.pkl'),'rb'))
H=[60,300,600,1800]
def marks(c_end,c_mid,settle_s,val,ts):
    # ts seconds (float); mid at latest candle end <= ts+60 (carry forward), settlement if ts>=settle or beyond candles
    out=np.full(len(ts),np.nan)
    i=np.searchsorted(c_end,ts+60,side='right')-1
    ok=i>=0
    out[ok]=c_mid[i[ok]]
    late=(ts>=settle_s)|(ts>c_end[-1])
    out[late]=val
    return out
PR=[];ST=[]
for g in G:
    c=g['candles'].dropna()
    c=c[(c.bid>=0)&(c.ask<=10000)&(c.ask>c.bid)]
    if len(c)<60: print("skip",g["ev"],len(g["candles"]),len(c)); continue
    ce=c.end.values.astype(float); cb=c.bid.values/100.; ca=c.ask.values/100.
    mid=(cb+ca)/2
    # mids with spread>10c unusable
    mid=np.where(ca-cb>10,np.nan,mid)
    val=100.*g['home_win']; ss=g['settle_ns']/1e9
    o=np.argsort(g['t'],kind='stable')
    t=g['t'][o]/1e9; px=g['px'][o]/100.; q=g['q'][o]/100.; yes=g['yes'][o]
    recv=g['recv'].astype(float); per=g['per']; s=g['s']
    k=np.searchsorted(recv,t,side='right')-1
    ph=np.where(k<0,0,per[np.clip(k,0,None)]).astype(int); ph=np.minimum(ph,5)
    left=np.where(k<0,2880,s[np.clip(k,0,None)])
    margin=np.where(k<0,0,g['m'][np.clip(k,0,None)])
    sign=np.where(yes,-1.,1.)   # maker long yes if taker sold (no)
    fee=1.75*(px/100)*(1-px/100)
    d=dict(ev=g['ev'],day=g['day'],t=t,px=px,q=q,sign=sign,ph=ph,left=left,fee=fee,absm=np.abs(margin))
    for h in H:
        d[f'm{h}']=sign*(marks(ce,mid,ss,val,t+h)-px)-fee
    d['mS']=sign*(val-px)-fee
    # through flags
    df=pd.DataFrame(d)
    df['yes']=yes
    grp=df.groupby(['t','yes']).px
    ext=np.where(yes,grp.transform('max'),grp.transform('min'))
    df['sweep']=(px!=ext)
    thr=np.zeros(len(df),bool)
    for side in (True,False):
        ix=np.where(yes==side)[0]
        tt=t[ix]; pp=px[ix] if side else -px[ix]   # want future max of pp strictly later within 5s
        r=pd.Series(pp[::-1],index=pd.to_datetime((-tt[::-1])*1e9)).rolling('5s',closed='left').max().values[::-1]
        thr[ix]=(r>pp)
    df['thr5']=thr|df.sweep.values
    # spread at prior candle
    i=np.searchsorted(ce,t,side='right')-1
    df['spr']=np.where(i>=0,(ca-cb)[np.clip(i,0,None)],np.nan)
    PR.append(df)
    # ---- strategy sim: rest at close bid / ask each minute for the next 55 s (5 s latency)
    rows=[]
    yi=np.where(yes)[0]; ni=np.where(~yes)[0]
    for e,b,a in zip(ce,cb,ca):
        if e>=ss-60 or b<1 or a>99: continue
        lo=np.searchsorted(t,e+5); hi=np.searchsorted(t,e+60)
        if True:
            P=px[lo:hi]; Y=yes[lo:hi]; T=t[lo:hi]
            kk=np.searchsorted(recv,e,side='right')-1
            phs=0 if kk<0 else min(int(per[kk]),5)
            for side,L in ((1,b),(-1,a)):          # join
                for var,lvl in (('join',L),('improve',L+side)):
                    if var=='improve' and a-b<2: continue
                    if side==1:
                        th=np.where(P<lvl)[0]; tc=np.where((~Y)&(P<=lvl))[0]
                    else:
                        th=np.where(P>lvl)[0]; tc=np.where((Y)&(P>=lvl))[0]
                    rows.append((e,side,var,lvl,a-b,phs,T[th[0]] if len(th) else np.nan,T[tc[0]] if len(tc) else np.nan))
    sd=pd.DataFrame(rows,columns=['e','side','var','lvl','spr','ph','t_thr','t_tch'])
    sd['ev']=g['ev']; sd['day']=g['day']
    fee=1.75*(sd.lvl/100)*(1-sd.lvl/100)
    for nm in ('thr','tch'):
        tf=sd['t_'+nm].values
        for h in H:
            sd[f'{nm}{h}']=sd.side*(marks(ce,mid,ss,val,np.nan_to_num(tf,nan=0)+h)-sd.lvl)-fee
            sd.loc[np.isnan(tf),f'{nm}{h}']=np.nan
        sd[f'{nm}S']=sd.side*(val-sd.lvl)-fee
        sd.loc[np.isnan(tf),f'{nm}S']=np.nan
    ST.append(sd)
pr=pd.concat(PR,ignore_index=True); st=pd.concat(ST,ignore_index=True)
pr.to_pickle(os.path.join(WORK,'prints.pkl')); st.to_pickle(os.path.join(WORK,'strat.pkl'))
print(pr.shape, st.shape); print(pr.describe().T); print(st.describe().T)
