"""4개 롱숏전략 EMA(빠름/느림) 조합 비교 (예산 25만원, 현재 익절). 읽기 전용 백테스트."""
import sys, json; sys.path.insert(0,'bt')
from bt_soxl import *
PAIRS=[("TQQQ","SQQQ",{"TQQQ":{"20251120":2.0},"SQQQ":{"20251120":0.2}},1.10),
 ("QLD","QID",{"QLD":{"20251120":2.0},"QID":{"20261119":0.25}},1.12),
 ("SOXL","SOXS",{"SOXS":{"20240415":0.1,"20260305":0.05,"20260715":0.1}},1.10),
 ("USD","SSG",{"USD":{"20241107":2.0,"20251120":2.0},"SSG":{"20240410":0.2,"20241107":0.2,"20251120":0.25,"20261119":0.5}},1.10)]
bud=lambda px:int(250000/1400/px)
OBJ=[P2(L,S,sp) for L,S,sp,tp in PAIRS]
FAST=(3,5,7,8,10,12); SLOW=(10,12,15,20,25,30,40)
def comb(a,b,f,s):
    tot={}; per=[]
    for P,(L,S,sp,tp) in zip(OBJ,PAIRS):
        r=P.run(a,b,fast=f,slow=s,tp=tp,qty=bud); per.append(r)
        for d,(p,i) in r["series"].items():
            x=tot.setdefault(d,[0,0]); x[0]+=p; x[1]+=i
    peak=mdd=mi=0
    for d in sorted(tot):
        p,i=tot[d]; peak=max(peak,p); mdd=max(mdd,peak-p); mi=max(mi,i)
    pn=tot[max(tot)][0]
    return dict(pnl=pn,maxinv=mi,ret=pn/mi*100,mdd=mdd,per=per,
                flips=sum(sum(v["flips"] for v in r["st"].values()) for r in per),
                tps=sum(sum(v["tps"] for v in r["st"].values()) for r in per))
res={}
for f in FAST:
    for s in SLOW:
        if f>=s: continue
        res[(f,s)]=comb("20250101","20261120",f,s)
rows=sorted(res.items(),key=lambda kv:-kv[1]["ret"])
print("== 4개 합계 (2025.01~2026.11)  수익률 순")
print("EMA     손익     최대투입  수익률   MDD   전환매도 익절")
for (f,s),r in rows:
    mark=" <- 현재" if (f,s)==(10,20) else ""
    print(f"{f}/{s:<3} {r['pnl']:>7,.0f} {r['maxinv']:>9,.0f} {r['ret']:>6.1f}% {r['mdd']:>6,.0f} {r['flips']:>6} {r['tps']:>5}{mark}")
print("\n== 손익 순 상위 8")
for (f,s),r in sorted(res.items(),key=lambda kv:-kv[1]["pnl"])[:8]:
    print(f"{f}/{s:<3} 손익 {r['pnl']:>7,.0f} 최대투입 {r['maxinv']:>7,.0f} 수익률 {r['ret']:.1f}% MDD {r['mdd']:,.0f}")
print("\n== 전략별 최고 (수익률)")
for k,(L,S,sp,tp) in enumerate(PAIRS):
    best=sorted(res.items(),key=lambda kv:-(kv[1]["per"][k]["pnl"]/kv[1]["per"][k]["maxinv"]))[:3]
    cur=res[(10,20)]["per"][k]
    print(f"{L}/{S}: 현재 10/20 손익 {cur['pnl']:,.0f} 수익률 {cur['pnl']/cur['maxinv']*100:.1f}% | 상위:",
          "; ".join(f"{f}/{s} {r['per'][k]['pnl']:,.0f}({r['per'][k]['pnl']/r['per'][k]['maxinv']*100:.1f}%)" for (f,s),r in best))
print("\n== 연도별 안정성 (상위 6 + 현재)")
top=[kv[0] for kv in rows[:6]]+[(10,20)]
for f,s in dict.fromkeys(top):
    a=comb("20250101","20251231",f,s); b=comb("20260101","20261120",f,s)
    print(f"{f}/{s:<3} 2025 손익 {a['pnl']:>6,.0f} ({a['ret']:.1f}%) | 2026 손익 {b['pnl']:>6,.0f} ({b['ret']:.1f}%)")
