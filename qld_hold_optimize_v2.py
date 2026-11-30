#!/usr/bin/env python3
"""QLD HOLD_ALL parameter grid, research only. No broker connection/orders.
Usage: python3 qld_hold_optimize_v2.py --csv qld_daily.csv
"""
import argparse, math
from pathlib import Path
import pandas as pd

p=argparse.ArgumentParser()
p.add_argument('--csv',required=True)
p.add_argument('--out',default='qld_hold_optimization_v2')
p.add_argument('--start',default='2010-01-01')
p.add_argument('--end',default='2026-11-12')
p.add_argument('--capital',type=float,default=150_000_000)
p.add_argument('--fx',type=float,default=1400)
p.add_argument('--fee',type=float,default=.0007)
p.add_argument('--slippage',type=float,default=.0005)
p.add_argument('--reserve',type=float,default=0,help='Minimum reserved cash KRW; optional sensitivity test')
a=p.parse_args()
df=pd.read_csv(a.csv)
df.columns=[str(c).strip().lower() for c in df.columns]
required=['date','open','high','low','close']
if any(c not in df.columns for c in required):p.error('CSV requires Date,Open,High,Low,Close')
df['date']=pd.to_datetime(df.date,errors='coerce')
for c in required[1:]:df[c]=pd.to_numeric(df[c],errors='coerce')
df=df.dropna(subset=required).sort_values('date').drop_duplicates('date').reset_index(drop=True)
if (df[required[1:]]<=0).any().any():p.error('OHLC must be positive')
# RSI computed using all available history, signal from prior completed close.
delta=df.close.diff(); g=delta.clip(lower=0); l=(-delta).clip(lower=0)
ag=g.ewm(alpha=1/14,adjust=False,min_periods=14).mean(); al=l.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
rs=ag/al.replace(0,float('nan'))
df['rsi']=100-100/(1+rs)
df.loc[(al==0)&(ag>0),'rsi']=100
df.loc[(al==0)&(ag==0),'rsi']=50
df=df[(df.date>=a.start)&(df.date<=a.end)].reset_index(drop=True)
if len(df)<50:p.error('Not enough rows')

# Day-40 always holds. Take profit (50%) at/above threshold after daily A/B fills.
# Daily bar is a proxy: B limit is set from previous close cost basis and checked vs low.
def simulate(tp,bgap, reserve=0, keep_detail=False):
 cash=float(a.capital); qty=0; basis=0.; day=0; cycle=0; first=True
 peak=a.capital; worst=0.; min_cash=cash; max_exposure=0.; tp_count=0; hold_count=0; buys_a=0; buys_b=0; skipped=0
 rows=[]; transactions=[]
 def buy(dt,kind,px):
  nonlocal cash,qty,basis,buys_a,buys_b,skipped
  fill=px*(1+a.slippage); unit=fill*a.fx*(1+a.fee)
  count=min(math.floor(1_000_000/unit),math.floor(max(0,cash-reserve)/unit))
  if count<=0:
   skipped+=1;return
  cash-=count*unit; qty+=count;basis+=count*fill*a.fx
  if kind=='B_LIMIT':buys_b+=1
  else:buys_a+=1
  if keep_detail:transactions.append((str(dt.date()),cycle,'BUY',kind,count,fill,cash))
 def sell(dt,px):
  nonlocal cash,qty,basis,tp_count
  count=math.floor(qty*.5)
  if count<=0:return False
  fill=px*(1-a.slippage)
  cash+=count*fill*a.fx*(1-a.fee)
  basis-=basis/qty*count;qty-=count
  if qty==0:basis=0
  tp_count+=1
  if keep_detail:transactions.append((str(dt.date()),cycle,'SELL','TAKE_PROFIT',count,fill,cash))
  return True
 for i,r in df.iterrows():
  dt=r.date; close=float(r.close)
  if first:
   if i>0 and 50<=df.iloc[i-1].rsi<=55:
    first=False;cycle+=1;day=1;buy(dt,'FIRST_LOC_CLOSE',close)
  elif day==0:
   cycle+=1;day=1;buy(dt,'FIRST_LOC_CLOSE',close)
  else:
   day+=1
   if qty:
    limit=basis/qty/a.fx-bgap
    if limit>0 and float(r.low)<=limit:
     buy(dt,'B_LIMIT',min(float(r.open),limit))
   buy(dt,'A_LOC_CLOSE',close)
   if qty and qty*close*a.fx/basis-1>=tp/100:
    if sell(dt,close):day=0
   elif day>=40:
    hold_count+=1;day=0
  equity=cash+qty*close*a.fx
  peak=max(peak,equity);worst=min(worst,equity/peak-1)
  min_cash=min(min_cash,cash);max_exposure=max(max_exposure,qty*close*a.fx)
  if keep_detail:rows.append((str(dt.date()),cash,qty,close,equity,cycle,day))
 span=(df.date.iloc[-1]-df.date.iloc[0]).days/365.25
 cagr=((equity/a.capital)**(1/span)-1)*100
 result=dict(tp_pct=tp,b_gap_usd=bgap,reserve_krw=round(reserve),final_equity_krw=round(equity),cagr_pct=round(cagr,3),mdd_pct=round(worst*100,3),total_return_pct=round((equity/a.capital-1)*100,3),min_cash_krw=round(min_cash),max_market_exposure_krw=round(max_exposure),ending_shares=qty,tp_cycles=tp_count,day40_hold_cycles=hold_count,a_buys=buys_a,b_buys=buys_b,skipped_buys=skipped,return_to_drawdown=round(cagr/abs(worst*100),5) if worst else None)
 return result,rows,transactions

out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
results=[]
for tp in [10,12,15,20,25,30]:
 for gap in [1,2,3,4,5]:
  r,_,_=simulate(tp,gap,a.reserve)
  results.append(r)
  print(f'TP {tp:2d}% B -${gap}: CAGR {r["cagr_pct"]:7.3f}% MDD {r["mdd_pct"]:7.3f}% final {r["final_equity_krw"]:,} skipped {r["skipped_buys"]}',flush=True)
result=pd.DataFrame(results).sort_values('cagr_pct',ascending=False)
result.to_csv(out/'optimization_results.csv',index=False,encoding='utf-8-sig')
for label,tp,gap in [('baseline_hold15',15,2),('baseline_hold20',20,2),('best_cagr',int(result.iloc[0].tp_pct),int(result.iloc[0].b_gap_usd))]:
 _,rows,trades=simulate(tp,gap,a.reserve,True)
 pd.DataFrame(rows,columns=['date','cash_krw','shares','close','equity_krw','cycle','cycle_day']).to_csv(out/f'{label}_equity.csv',index=False)
 pd.DataFrame(trades,columns=['date','cycle','side','kind','qty','price_usd','cash_krw']).to_csv(out/f'{label}_trades.csv',index=False)
print('\nTOP 10\n',result.head(10).to_string(index=False))
print('\nSaved:',out.resolve())
