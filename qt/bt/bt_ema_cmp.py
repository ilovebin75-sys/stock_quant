import sys; sys.path.insert(0,'bt')
import bt_ema_grid as g, io, contextlib
CASES=[(10,20),(5,25),(7,20)]
names=[f"{L}/{S}" for L,S,_,_ in g.PAIRS]
res={c:g.comb("20250101","20261120",*c) for c in CASES}
print("== 합계")
for c,r in res.items(): print(c,f"손익 {r['pnl']:.0f} 최대투입 {r['maxinv']:.0f} 수익률 {r['ret']:.1f}% MDD {r['mdd']:.0f} 전환매도 {r['flips']} 익절 {r['tps']}")
print("== 전략별")
for k,n in enumerate(names):
    for c,r in res.items():
        p=r["per"][k]; st=p["st"]
        print(n,c,f"손익 {p['pnl']:.0f} 최대투입 {p['maxinv']:.0f} 수익률 {p['pnl']/p['maxinv']*100:.1f}% MDD {p['mdd']:.0f} 매수 {sum(v['buys'] for v in st.values())} 익절 {sum(v['tps'] for v in st.values())} 전환 {sum(v['flips'] for v in st.values())}")
print("== 월별 합계")
mon={}
for c,r in res.items():
    tot={}
    for p in r["per"]:
        for d,(x,i) in p["series"].items(): tot[d]=tot.get(d,0)+x
    m={};prev=0
    for d in sorted(tot): m[d[:6]]=tot[d]
    ms=sorted(m); out={}; prev=0
    for k in ms: out[k]=round(m[k]-prev); prev=m[k]
    mon[c]=out
for k in sorted(mon[(10,20)]): print(k,*[mon[c][k] for c in CASES])
for c in CASES: print(c,"플러스달",sum(1 for v in mon[c].values() if v>0),"최악달",min(mon[c].values()),"최고달",max(mon[c].values()))
