import sys; sys.path.insert(0,'bt')
from bt_all import PAIRS, bud, P2, PERIODS
for lab,(a,b) in PERIODS.items():
    print("==",lab); T=[0,0,0,0]
    for L,S,sp,tp in PAIRS:
        r=P2(L,S,sp).run(a,b,tp=tp,qty=bud); s=r["st"]
        t=lambda k:sum(v[k] for v in s.values())
        print(f"  {L}/{S} {round((tp-1)*100)}%: 익절 {t('tps')} (롱 {s[L]['tps']} / 숏 {s[S]['tps']}) | 전환매도 {t('flips')} | 매수 {t('buys')}")
        T=[T[0]+t('tps'),T[1]+t('flips'),T[2]+t('buys')]+[0]
    print(f"  ▶ 합계: 익절 {T[0]} | 전환매도 {T[1]} | 매수 {T[2]}")
