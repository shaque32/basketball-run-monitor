import os
import sys, pickle, collections
sys.path.insert(0, os.getcwd())
sys.dont_write_bytecode=True
from runmon import mkt006 as M
WORK = os.environ.get("RESTING_WORK", "/tmp/resting_orders")
os.makedirs(WORK, exist_ok=True)
if __name__=="__main__":
    games, skipped, model = M.load_block("2026-10-20","2026-12-18")
    print(len(games), len(skipped), collections.Counter(s['why'] for s in skipped))
    out=[dict(ev=g.ev,day=g.day,home_win=g.home_win,recv=g.recv,per=g.per,s=g.s,m=g.m,t=g.t,px=g.px,q=g.q,yes=g.yes,candles=g.candles,settle_ns=g.settle_ns) for g in games]
    pickle.dump(out,open(os.path.join(WORK,'games.pkl'),'wb'))
    g=out[0]; print(g['ev'],g['recv'][:3],g['per'][:3],g['s'][:3],g['t'][:3],g['px'][:3],g['q'][:3],g['candles'].head(), g['settle_ns'])
    print(len(set(g['day'] for g in out)), sum(len(g['t']) for g in out))
