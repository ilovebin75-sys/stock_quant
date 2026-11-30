"""4개 롱숏전략 예산 25만원: 월별 손익 + 합계/익절/매수 (읽기 전용 백테스트)"""
import sys, json; sys.path.insert(0,'bt')
from bt_soxl import *
PAIRS=[("TQQQ","SQQQ",{"TQQQ":{"20251120":2.0},"SQQQ":{"20251120":0.2}},1.10),
 ("QLD","QID",{"QLD":{"20251120":2.0},"QID":{"20261119":0.25}},1.12),
 ("SOXL","SOXS",{"SOXS":{"20240415":0.1,"20260305":0.05,"20260715":0.1}},1.10),
 ("USD","SSG",{"USD":{"20241107":2.0,"20251120":2.0},"SSG":{"20240410":0.2,"20241107":0.2,"20251120":0.25,"20261119":0.5}},1.10)]
bud=lambda px:int(250000/1400/px)
out={}
for L,S,sp,tp in PAIRS:
    r=P2(L,S,sp).run("20250101","20261120",tp=tp,qty=bud); ser=r["series"]
    mon={}; 
    for d,(p,i) in ser.items(): mon[d[:6]]=p
    ms=sorted(mon); prev=0; m={}
    for k in ms: m[k]=round(mon[k]-prev,1); prev=mon[k]
    st=r["st"]; out[f"{L}/{S}"]=dict(month=m,pnl=r["pnl"],maxinv=r["maxinv"],mdd=r["mdd"],
      buys=sum(v["buys"] for v in st.values()),tps=sum(v["tps"] for v in st.values()),flips=sum(v["flips"] for v in st.values()))
    print(L,S,f"손익 {r['pnl']:.0f} 최대투입 {r['maxinv']:.0f} 수익률 {r['pnl']/r['maxinv']*100:.1f}% MDD {r['mdd']:.0f} 매수 {out[f'{L}/{S}']['buys']} 익절 {out[f'{L}/{S}']['tps']} 전환매도 {out[f'{L}/{S}']['flips']}")
json.dump(out,open("bt_month250.json","w"),ensure_ascii=False)
print(json.dumps({k:v["month"] for k,v in out.items()}))
