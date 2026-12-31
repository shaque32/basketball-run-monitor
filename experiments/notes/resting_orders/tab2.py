import os
import numpy as np, pandas as pd
import tab
from tab import cell, show, days
WORK = os.environ.get("RESTING_WORK", "/tmp/resting_orders")
st=pd.read_pickle(os.path.join(WORK,'strat.pkl')); st['w1']=1.0
st['c']=np.where(st.side>0,st.lvl,100-st.lvl)
st['band']=pd.cut(st.c,[0,25,40,60,75,100],right=False,labels=['01-24','25-39','40-59','60-74','75-99'])
st['pre']=st.ph==0; st['sp']=np.minimum(st.spr,3)
print('orders posted',st.groupby(['var','pre']).size())
print('fill rate through/touch by var,pre'); print(st.groupby(['var','pre']).agg(n=('e','size'),thr=('t_thr',lambda x:x.notna().mean()),tch=('t_tch',lambda x:x.notna().mean())))
tot=0;pos=0
for nm in ('thr','tch'):
    cols=[f'{nm}{h}' for h in (60,300,600,1800)]+[nm+'S']
    f=st[st['t_'+nm].notna()]
    for title,keys,d in ((f'{nm}: var x pre',['var','pre'],f),(f'{nm}: join, phase',['ph'],f[f['var']=='join']),(f'{nm}: join, pre x band',['pre','band'],f[f['var']=='join']),
                         (f'{nm}: join pre x spread',['pre','sp'],f[f['var']=='join']),(f'{nm}: improve, pre x sp',['pre','sp'],f[f['var']=='improve']),(f'{nm}: join pre x side',['pre','side'],f[f['var']=='join'])):
        o=show(title,cell(d,keys,cols=cols)); tot+=len(o)*5; pos+=(o[[c+'_lo' for c in cols]]>0).values.sum()
print('looks',tot,'positive lower bounds',pos)
