import sys; sys.path.insert(0,'bt')
from bt_soxl import *
PAIRS=[("TQQQ","SQQQ",{"TQQQ":{"20251120":2.0},"SQQQ":{"20251120":0.2}},1.10),
 ("QLD","QID",{"QLD":{"20251120":2.0},"QID":{"20261119":0.25}},1.12),
 ("SOXL","SOXS",{"SOXS":{"20240415":0.1,"20260305":0.05,"20260715":0.1}},1.10),
 ("USD","SSG",{"USD":{"20241107":2.0,"20251120":2.0},"SSG":{"20240410":0.2,"20241107":0.2,"20251120":0.25,"20261119":0.5}},1.10),
 ("SSO","SDS",{"SSO":{"20251120":2.0},"SDS":{"20251120":0.2}},1.12)]
bud=lambda px:int(200000/1400/px)
for lab,(a,b) in PERIODS.items():
    print("==",lab); tot={}; 
    for L,S,sp,tp in PAIRS:
        r=P2(L,S,sp).run(a,b,tp=tp,qty=bud)
        print(f"  {L}/{S} 익절{round((tp-1)*100)}%: 손익 ${r['pnl']:,.0f} 최대투입 ${r['maxinv']:,.0f} 수익률 {r['pnl']/r['maxinv']*100:.1f}% MDD ${r['mdd']:,.0f}")
        for d,(p,i) in r["series"].items():
            x=tot.setdefault(d,[0,0]); x[0]+=p; x[1]+=i
    days=sorted(tot); peak=mdd=0; mi=0
    for d in days:
        p,i=tot[d]; peak=max(peak,p); mdd=max(mdd,peak-p); mi=max(mi,i)
    pn=tot[days[-1]][0]
    print(f"  ▶ 합계: 손익 ${pn:,.0f} | 동시 최대투입 ${mi:,.0f} | 수익률 {pn/mi*100:.1f}% | 합산 MDD ${mdd:,.0f}")
