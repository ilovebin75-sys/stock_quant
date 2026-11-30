#!/usr/bin/env python3
"""Research-only QQQM TP threshold sweep. No broker access, no live orders.
Uses exact same execution assumptions as qqqm_cycle40_half_sell_backtest.py.
In-sample optimization only; not a validated forecast.
"""
import argparse
from pathlib import Path
import pandas as pd
from qqqm_cycle40_half_sell_backtest import prices, run, hold, metrics, yearly, DEFAULT_START, DEFAULT_END, DEFAULT_CAPITAL

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--start',default=DEFAULT_START)
    p.add_argument('--end',default=DEFAULT_END)
    p.add_argument('--capital',type=float,default=DEFAULT_CAPITAL)
    p.add_argument('--min-tp',type=int,default=5)
    p.add_argument('--max-tp',type=int,default=40)
    p.add_argument('--step',type=int,default=1)
    p.add_argument('--cycle-days',type=int,default=40)
    p.add_argument('--limit-offset',type=float,default=0.0)
    p.add_argument('--out',default='qqqm_tp_optimization_results')
    a=p.parse_args()
    if a.capital<=0 or a.min_tp<=0 or a.max_tp<a.min_tp or a.step<=0 or a.cycle_days<=0 or not 0<=a.limit_offset<1:
        p.error('Invalid argument')
    df=prices(a.end).loc[a.start:a.end]
    if len(df)<2: raise ValueError('Not enough QQQM data')
    bh,n=hold(df,a.capital)
    bh_ret,bh_dd=metrics(bh,a.capital)
    summary=[]; years=[]; diagnostics=[]
    for pct in range(a.min_tp,a.max_tp+1,a.step):
        daily,trades,extra=run(df,a.capital,pct/100,a.cycle_days,a.limit_offset)
        ret,dd=metrics(daily.Equity,a.capital)
        name=f'TP_{pct:02d}PCT_SELL50'
        summary.append(dict(Strategy=name,TakeProfitPct=pct,ReturnPct=ret,MDDPct=dd,FinalEquity=float(daily.Equity.iloc[-1]),Trades=int((trades.Action!='SKIP_NO_CASH').sum()),AvgExposurePct=float(daily.ExposurePct.mean()),ExcessPctPoints=ret-bh_ret,MDDImprovementPctPoints=dd-bh_dd,BothBetter=bool(ret>bh_ret and dd>bh_dd)))
        years.extend(yearly(daily,name))
        diagnostics.append(dict(Strategy=name,TakeProfitPct=pct,**extra))
    summary.append(dict(Strategy='BUY_HOLD',TakeProfitPct=None,ReturnPct=bh_ret,MDDPct=bh_dd,FinalEquity=float(bh.iloc[-1]),Trades=1,AvgExposurePct=float((100*n*df.Close/bh).mean()),ExcessPctPoints=0,MDDImprovementPctPoints=0,BothBetter=False))
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    comp=pd.DataFrame(summary)
    ranked=comp[comp.Strategy!='BUY_HOLD'].sort_values(['ReturnPct','MDDPct'],ascending=False)
    comp.round(4).to_csv(out/'comparison.csv',index=False)
    ranked.round(4).to_csv(out/'ranked_by_return.csv',index=False)
    pd.DataFrame(years).round(4).to_csv(out/'yearly.csv',index=False)
    pd.DataFrame(diagnostics).round(4).to_csv(out/'diagnostics.csv',index=False)
    # Forward chronological subperiod analysis, NOT an independent OOS test.
    # Compute segment returns from the full strategy path to preserve positions/cash.
    periods=[]
    for pct in range(a.min_tp,a.max_tp+1,a.step):
        daily,_,_=run(df,a.capital,pct/100,a.cycle_days,a.limit_offset)
        eq=pd.Series(daily.Equity.to_numpy(),index=pd.to_datetime(daily.Date))
        for label,start,end in [('2021_2023','2021-08-02','2023-12-31'),('2024_2026','2024-01-01',a.end)]:
            seg=eq.loc[start:end]
            if seg.empty: continue
            before=eq.loc[:start]
            base=float(before.iloc[-2]) if len(before)>1 and before.index[-1]==seg.index[0] else (float(eq.loc[:seg.index[0]].iloc[-2]) if len(eq.loc[:seg.index[0]])>1 else a.capital)
            periods.append(dict(Strategy=f'TP_{pct:02d}PCT_SELL50',Period=label,ReturnPct=100*(seg.iloc[-1]/base-1),MDDPct=100*(seg/seg.cummax()-1).min()))
    pd.DataFrame(periods).round(4).to_csv(out/'periods.csv',index=False)
    print('RESEARCH ONLY. No leverage, borrowing, shorts, or live orders.')
    print('In-sample TP sweep: the best historical TP is NOT necessarily best in the future.')
    print(f'BUY_HOLD: return {bh_ret:.2f}%, MDD {bh_dd:.2f}%')
    print('\nTop 10 by total return:\n'+ranked.head(10).round(2).to_string(index=False))
    print('\n20% baseline:\n'+comp[comp.TakeProfitPct==20].round(2).to_string(index=False))
    print(f'\nSaved to {out.resolve()}')

if __name__=='__main__': main()
