#!/usr/bin/env python3
"""VIX 분할매수 평균회귀 백테스트 (읽기 전용, SSO).
규칙: 사이클 중 VIX 종가가 단계 기준 이상으로 처음 올라갈 때마다 해당 단계 비중만큼 매수(당일 종가 체결),
VIX 종가 <= 청산기준 이면 전량 청산(사이클 종료, 단계 초기화). 미투입분은 현금(수익률 0). 수수료/슬리피지 없음, 수정종가.
비중: eq=균등, up=높은 VIX일수록 많이(1:2:3). 사용: python qt/bt/bt_vix_staged.py [시작일] [csv경로]"""
import csv, sys
from datetime import date
from pathlib import Path
D = Path(__file__).resolve().parent
TIERS = [(20,25,30),(25,30,35),(30,35,40),(20,30,40),(25,30,35,40)]
EXITS = (15, 18, 20)
WTS = {"eq": lambda n: [1/n]*n, "up": lambda n: [(k+1)/(n*(n+1)/2) for k in range(n)]}

def load():
    v = {r["date"]: float(r["vix_close"]) for r in csv.DictReader(open(D/"vix_daily.csv"))}
    s = {r["date"]: float(r["adj_close"]) for r in csv.DictReader(open(D/"sso_long.csv"))}
    days = sorted(set(v) & set(s)); return days, [v[d] for d in days], [s[d] for d in days]

def run(days, vix, px, tiers, exit_, w):
    cash, sh, bought = 1.0, 0.0, [False]*len(tiers)
    cyc, curve, expo, cycles = None, [], 0.0, []
    for i in range(len(days)):
        if sh and cyc is None: cyc = None
        eq_before = cash + sh*px[i]
        if sh: expo += sh*px[i]/eq_before
        if sh and vix[i] <= exit_:
            cash += sh*px[i]; sh = 0.0
            cycles.append((cyc["i"], i, cash/cyc["eq0"]-1 if False else cyc["cost"] and (cash-cyc["cash0"])*0+0, cyc)); 
            cyc["exit_cash"] = cash; cyc["end"] = i; cyc = None; bought = [False]*len(tiers)
        else:
            for k, t in enumerate(tiers):
                if not bought[k] and vix[i] >= t:
                    amt = w[k]*1.0 if False else None
                    bought[k] = True
                    if cyc is None: cyc = {"i": i, "eq0": cash+sh*px[i], "cost": 0.0, "cash0": cash, "n": 0}
                    spend = min(cash, w[k]*cyc["eq0"])
                    sh += spend/px[i]; cash -= spend; cyc["cost"] += spend; cyc["n"] += 1
        curve.append(cash+sh*px[i])
    openc = None
    if cyc is not None: openc = cyc
    done = [c for (_,_,_,c) in cycles]
    return curve, done, openc, expo/(len(days))

def stats(days, curve, done, openc, expo, px):
    y = (date.fromisoformat(days[-1])-date.fromisoformat(days[0])).days/365.25
    cagr = curve[-1]**(1/y)-1
    peak, mdd = 1.0, 0.0
    for c in curve: peak=max(peak,c); mdd=min(mdd,c/peak-1)
    n=len(done)
    # 사이클 손익: 투입액 대비 수익률 = (청산대금)/(투입액)-1, 청산대금=exit_cash-(cash0-cost)
    rets=[(c["exit_cash"]-(c["cash0"]-c["cost"]))/c["cost"]-1 for c in done]
    win=sum(r>0 for r in rets)/n if n else float("nan")
    td=[c["end"]-c["i"] for c in done]; cd=[(date.fromisoformat(days[c["end"]])-date.fromisoformat(days[c["i"]])).days for c in done]
    return dict(CAGR=cagr,MDD=mdd,win=win,n=n,avg_td=sum(td)/n if n else float("nan"),avg_cd=sum(cd)/n if n else float("nan"),
                avg_ret=sum(rets)/n if n else float("nan"),avg_tr=sum(c["n"] for c in done)/n if n else float("nan"),
                expo=expo,final=curve[-1],open=openc is not None)

def main():
    days,vix,px=load(); start=sys.argv[1] if len(sys.argv)>1 else days[0]
    k=next(i for i,d in enumerate(days) if d>=start); days,vix,px=days[k:],vix[k:],px[k:]
    print(f"기간 {days[0]} ~ {days[-1]}\n")
    bh=[p/px[0] for p in px]; y=(date.fromisoformat(days[-1])-date.fromisoformat(days[0])).days/365.25
    pk=1;m=0
    for c in bh: pk=max(pk,c); m=min(m,c/pk-1)
    print(f"[SSO 단순 보유] CAGR {bh[-1]**(1/y)-1:.1%} MDD {m:.1%}\n")
    rows=[]
    print(f"{'단계':<14}{'비중':<4}{'청산':>4}{'CAGR':>8}{'MDD':>8}{'승률':>6}{'사이클':>6}{'평균수익':>8}{'보유(거래일)':>10}{'(달력)':>6}{'평균체결단계':>10}{'노출':>6}")
    for t in TIERS:
        for wn,wf in WTS.items():
            for x in EXITS:
                r=stats(days,*run(days,vix,px,t,x,wf(len(t))),px); rows.append((t,wn,x,r))
                print(f"{'/'.join(map(str,t)):<14}{wn:<4}{x:>4}{r['CAGR']:>8.1%}{r['MDD']:>8.1%}{r['win']:>6.0%}{r['n']:>6}{r['avg_ret']:>8.1%}{r['avg_td']:>10.0f}{r['avg_cd']:>6.0f}{r['avg_tr']:>10.1f}{r['expo']:>6.0%}{' *보유중' if r['open'] else ''}")
    if len(sys.argv)>2:
        with open(sys.argv[2],"w",newline="") as f:
            w=csv.writer(f); w.writerow(["tiers","weight","exit","CAGR","MDD","win","cycles","avg_cycle_ret","avg_td","avg_cd","avg_tranches","exposure","open"])
            for t,wn,x,r in rows: w.writerow(["/".join(map(str,t)),wn,x,f"{r['CAGR']:.4f}",f"{r['MDD']:.4f}",f"{r['win']:.3f}",r['n'],f"{r['avg_ret']:.4f}",f"{r['avg_td']:.1f}",f"{r['avg_cd']:.0f}",f"{r['avg_tr']:.2f}",f"{r['expo']:.3f}",int(r['open'])])
main()
