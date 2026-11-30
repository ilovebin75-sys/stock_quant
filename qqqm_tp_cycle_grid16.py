#!/usr/bin/env python3
"""QQQM 4x4 TP / cycle-end exit grid. Research only, NEVER places orders.
Requires qqqm_cycle_end_25to50_cashflow.py in the same folder, pandas, numpy, yfinance.
"""
import argparse
from pathlib import Path
import pandas as pd
from qqqm_cycle_end_25to50_cashflow import prices, simulate, matched_hold, xirr, annual_twr

TP_VALUES = (15, 20, 25, 30)
EXIT_VALUES = (20, 25, 30, 35)

def main():
    ap = argparse.ArgumentParser(description='QQQM 16-case grid; BACKTEST ONLY')
    ap.add_argument('--start', default='2021-08-02')
    ap.add_argument('--end', default='2026-11-05')
    ap.add_argument('--capital', type=float, default=31476.98)
    ap.add_argument('--cycle-days', type=int, default=40)
    ap.add_argument('--out', default='qqqm_grid16_results')
    args = ap.parse_args()
    if args.capital <= 0 or args.cycle_days <= 0:
        ap.error('capital and cycle-days must be positive')
    df = prices(args.start, args.end)
    if len(df) < 2:
        raise ValueError('Not enough price observations')
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows, annual, deposit_rows = [], [], []
    for tp in TP_VALUES:
        for exit_pct in EXIT_VALUES:
            label = f'TP{tp:02d}_CYCLE{exit_pct:02d}'
            daily, trades, deposits, diag = simulate(df, args.capital, tp/100, exit_pct/100, args.cycle_days)
            hold, hold_mdd = matched_hold(df, args.capital, daily)
            start_date = str(daily.iloc[0].Date)
            end_date = str(daily.iloc[-1].Date)
            equity = float(daily.iloc[-1].Equity)
            bh_equity = float(hold.iloc[-1].Equity)
            paid = args.capital + diag['ExtraDeposits']
            twr = float(daily.iloc[-1].TWRPct)
            bh_twr = float(hold.iloc[-1].TWRPct)
            rows.append(dict(
                Strategy=label, TakeProfitPct=tp, CycleEndSellPct=exit_pct,
                InitialCapital=args.capital, AdditionalDeposits=diag['ExtraDeposits'],
                DepositEvents=diag['DepositEvents'], TotalPaidIn=paid,
                FinalEquity=equity, NetProfit=equity-paid,
                SimpleROIOnPaidInPct=100*(equity/paid-1),
                TWRPct=twr, TWRMDDPct=diag['TWRMDDPct'],
                XIRRAnnualPct=xirr(args.capital,deposits,end_date,equity,start_date),
                MatchedBuyHoldFinalEquity=bh_equity,
                MatchedBuyHoldTWRPct=bh_twr,
                MatchedBuyHoldMDDPct=hold_mdd,
                MatchedBuyHoldXIRRAnnualPct=xirr(args.capital,deposits,end_date,bh_equity,start_date),
                TWRExcessPctPoints=twr-bh_twr,
                Trades=len(trades), AvgExposurePct=float(daily.ExposurePct.mean()),
                TakeProfitEvents=diag['TakeProfitEvents'], CycleEndSales=diag['CycleEndSales'],
                FinalShares=diag['FinalShares'], FinalCash=diag['FinalCash'],
                FinalBasis=diag['FinalBasis'], MissedBuys=diag['MissedBuys']
            ))
            annual.extend(annual_twr(daily,label))
            for _, d in deposits.iterrows():
                deposit_rows.append(dict(Strategy=label,Date=d.Date,Amount=d.Amount,Order=d.Order))
            if tp == 25 and exit_pct == 25:
                daily.to_csv(out/'reference_tp25_cycle25_daily.csv',index=False)
                trades.to_csv(out/'reference_tp25_cycle25_trades.csv',index=False)
    result = pd.DataFrame(rows)
    result.sort_values('TWRPct',ascending=False).round(4).to_csv(out/'ranked_by_twr.csv',index=False)
    result.sort_values('XIRRAnnualPct',ascending=False).round(4).to_csv(out/'ranked_by_xirr.csv',index=False)
    result.sort_values(['TakeProfitPct','CycleEndSellPct']).round(4).to_csv(out/'all_16_results.csv',index=False)
    pd.DataFrame(annual).round(4).to_csv(out/'yearly_twr.csv',index=False)
    pd.DataFrame(deposit_rows,columns=['Strategy','Date','Amount','Order']).to_csv(out/'all_deposits.csv',index=False)
    print('BACKTEST ONLY - no live orders, no brokerage connection')
    print('Same-day OHLC order ordering is an approximation; adjusted prices are not executable quotes.')
    print('Benchmarks matched to EACH strategy cash-flow schedule; compare TWR for cross-strategy evaluation.')
    print(result.sort_values('TWRPct',ascending=False)[['Strategy','TWRPct','TWRMDDPct','XIRRAnnualPct','AdditionalDeposits','TakeProfitEvents','MatchedBuyHoldTWRPct']].round(3).to_string(index=False))
    print('Saved to:',out.resolve())

if __name__ == '__main__':
    main()
