#!/usr/bin/env python3
"""QLD daily OHLC approximation. Research only, never places orders.
Usage: python qld_backtest.py --csv qld_daily.csv --out qld_results
CSV: Date,Open,High,Low,Close (split-adjusted prices, consistent OHLC).
"""
import argparse, math, pathlib
import pandas as pd

P=argparse.ArgumentParser()
P.add_argument('--csv',required=True)
P.add_argument('--out',default='qld_results')
P.add_argument('--start',default='2010-01-01')
P.add_argument('--end',default='2026-11-12')
P.add_argument('--capital',type=float,default=150_000_000)
P.add_argument('--fx',type=float,default=1400)
P.add_argument('--fee',type=float,default=.0007)
P.add_argument('--slippage',type=float,default=.0005)
args=P.parse_args()
raw=pd.read_csv(args.csv)
raw.columns=[c.strip().lower().replace(' ','_') for c in raw.columns]
need=['date','open','high','low','close']
if any(x not in raw for x in need): raise SystemExit('Required columns: Date,Open,High,Low,Close')
raw['date']=pd.to_datetime(raw['date'])
for x in need[1:]:raw[x]=pd.to_numeric(raw[x],errors='coerce')
df=raw.dropna(subset=need).drop_duplicates('date').sort_values('date').copy()
if (df[need[1:]]<=0).any().any():raise SystemExit('Nonpositive OHLC detected')
# Wilder RSI (EWMA alpha=1/14, first valid after 14 deltas).
delta=df.close.diff(); gain=delta.clip(lower=0); loss=(-delta).clip(lower=0)
avg_gain=gain.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
avg_loss=loss.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
rs=avg_gain/avg_loss.replace(0,float('nan'))
df['rsi']=100-100/(1+rs)
df.loc[(avg_loss==0)&(avg_gain>0),'rsi']=100
df.loc[(avg_loss==0)&(avg_gain==0),'rsi']=50
df=df[(df.date>=args.start)&(df.date<=args.end)].reset_index(drop=True)
if len(df)<2:raise SystemExit('Insufficient data')
# RSI signal known at previous close, trade at next close. No same-close lookahead.
# Initial cycle requires prior-day RSI 50..55; subsequent cycles restart next trading day.
cash=args.capital; shares=0; cost=0.; cycle_day=0; cycle_id=0; wait_entry=True; first_cycle=True
fee=args.fee; slip=args.slippage; fx=args.fx
trades=[]; equity=[]; cycles=[]; cycle_start=None; cycle_start_equity=None

def buy(date,kind,usd_price,krw_budget):
 global cash,shares,cost
 fill=usd_price*(1+slip); unit=fill*fx*(1+fee)
 qty=min(math.floor(krw_budget/unit),math.floor(max(0,cash)/unit))
 if qty<=0:return
 spent=qty*unit; cash-=spent; shares+=qty; cost+=qty*fill*fx
 trades.append(dict(date=str(date.date()),cycle=cycle_id,side='BUY',kind=kind,qty=qty,price_usd=round(fill,5),cash_krw=round(cash)))

def sell(date,kind,qty,price):
 global cash,shares,cost
 if qty<=0:return
 fill=price*(1-slip); avg=cost/shares if shares else 0
 cash+=qty*fill*fx*(1-fee);shares-=qty;cost-=qty*avg
 if shares==0:cost=0.
 trades.append(dict(date=str(date.date()),cycle=cycle_id,side='SELL',kind=kind,qty=qty,price_usd=round(fill,5),cash_krw=round(cash)))

for i,row in df.iterrows():
 date=row.date; close=float(row.close); low=float(row.low)
 prev_rsi=float(df.iloc[i-1].rsi) if i>0 else float('nan')
 if wait_entry:
  if (not first_cycle) or (50<=prev_rsi<=55):
   first_cycle=False
   cycle_id+=1;cycle_day=1;wait_entry=False;cycle_start=date;cycle_start_equity=cash+shares*close*fx
   buy(date,'FIRST_LOC_CLOSE',close,1_000_000)
 else:
  cycle_day+=1
  # B order uses pre-session cost basis; daily low is a proxy for limit touch.
  if shares:
   avg_usd=cost/shares/fx; limit=avg_usd-2
   if limit>0 and low<=limit:
    # If opening gap below limit, approximate fill at open, else at limit.
    bprice=min(float(row.open),limit)
    buy(date,'B_LIMIT',bprice,1_000_000)
  buy(date,'A_LOC_CLOSE',close,1_000_000)
  if shares:
   profit=(shares*close*fx/cost-1)
   if profit>=.15:
    qty=math.floor(shares*.5)
    sell(date,'TP_15_PCT',qty,close)
    cycles.append(dict(cycle=cycle_id,start=str(cycle_start.date()),end=str(date.date()),days=cycle_day,reason='TP_15',remaining_shares=shares,equity_krw=round(cash+shares*close*fx)))
    cycle_day=0;wait_entry=True
   elif cycle_day>=40:
    if profit>=-.10:
     sell(date,'DAY40_EXIT',shares,close)
     reason='DAY40_EXIT'
    else:reason='DAY40_HOLD'
    cycles.append(dict(cycle=cycle_id,start=str(cycle_start.date()),end=str(date.date()),days=cycle_day,reason=reason,remaining_shares=shares,equity_krw=round(cash+shares*close*fx)))
    cycle_day=0;wait_entry=True
  elif cycle_day>=40:
   cycles.append(dict(cycle=cycle_id,start=str(cycle_start.date()),end=str(date.date()),days=cycle_day,reason='NO_POSITION',remaining_shares=0,equity_krw=round(cash)))
   cycle_day=0;wait_entry=True
 equity.append(dict(date=str(date.date()),cash_krw=round(cash),shares=shares,avg_cost_usd=round(cost/shares/fx,4) if shares else 0,equity_krw=round(cash+shares*close*fx),close=close,cycle=cycle_id,cycle_day=cycle_day))

out=pathlib.Path(args.out);out.mkdir(parents=True,exist_ok=True)
e=pd.DataFrame(equity);t=pd.DataFrame(trades);c=pd.DataFrame(cycles)
e.to_csv(out/'equity.csv',index=False);t.to_csv(out/'trades.csv',index=False);c.to_csv(out/'cycles.csv',index=False)
values=e.equity_krw.astype(float); dd=values/values.cummax()-1
span=(pd.Timestamp(e.date.iloc[-1])-pd.Timestamp(e.date.iloc[0])).days/365.25
cagr=(values.iloc[-1]/args.capital)**(1/span)-1 if span>0 else float('nan')
summary={'data_start':e.date.iloc[0],'data_end':e.date.iloc[-1],'rows':len(e),'final_equity_krw':round(values.iloc[-1]),'total_return_pct':round((values.iloc[-1]/args.capital-1)*100,3),'cagr_pct':round(cagr*100,3),'mdd_pct':round(dd.min()*100,3),'max_market_exposure_krw':round((e.shares*e.close*fx).max()),'ending_shares':shares,'completed_cycles':len(c),'take_profit_cycles':int((c.reason=='TP_15').sum()) if len(c) else 0,'hold_cycles':int((c.reason=='DAY40_HOLD').sum()) if len(c) else 0,'trades':len(t)}
pd.Series(summary).to_csv(out/'summary.csv',header=['value'])
print(pd.Series(summary).to_string())
print('Outputs:',out.resolve())
