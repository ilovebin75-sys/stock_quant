import sys; sys.path.insert(0,'bt')
from bt_soxl import *
cfg={"usd":("USD","SSG",{"USD":{"20241107":2.0,"20251120":2.0},"SSG":{"20240410":0.2,"20241107":0.2,"20251120":0.25,"20261119":0.5}}),
     "sso":("SSO","SDS",{"SSO":{"20251120":2.0},"SDS":{"20251120":0.2}})}
L,S,sp=cfg[sys.argv[1]]
P=P2(L,S,sp); bud=lambda px:int(200000/1400/px)
print(L,S,"데이터",P.days[0],P.days[-1])
for lab,(a,b) in PERIODS.items():
    print("==",lab)
    for tp in (1.08,1.10,1.12):
        show(f"EMA10/20 익절{round((tp-1)*100)}% (예산20만원)",P.run(a,b,tp=tp,qty=bud))
