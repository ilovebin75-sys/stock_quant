import sys; sys.path.insert(0,'bt')
from bt_soxl import *
P=P2("TQQQ","SQQQ",{"TQQQ":{"20251120":2.0},"SQQQ":{"20251120":0.2}})
bud=lambda px:int(200000/1400/px)
print("데이터",P.days[0],P.days[-1])
for lab,(a,b) in PERIODS.items():
    print("==",lab)
    for tp in (1.10,1.12,1.15):
        show(f"EMA10/20 익절{round((tp-1)*100)}% (예산20만원)",P.run(a,b,tp=tp,qty=bud))
