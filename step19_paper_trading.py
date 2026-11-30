"""STEP 19: CSV-based paper portfolio; never sends real orders.

Commands:
  python step19_paper_trading.py init --strategy VOL_CAP45 --cash 10000
  python step19_paper_trading.py plan
  python step19_paper_trading.py fill --date YYYY-MM-DD --prices 100,200,300
  python step19_paper_trading.py status

Prices are local data/*.csv (TSLA NVDA QQQ), as-of most recent common date.
'plan' never changes cash or shares. 'fill' executes the most recent pending plan
at manually entered prices; no backdated fill or future price is inferred.
"""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd

TICKERS=('TSLA','NVDA','QQQ')
STRATEGIES=('EQUAL_BUY_HOLD','INVERSE_VOL_60','VOL_CAP45')
FEE=.001
DIR=Path('step19_results')
STATE=DIR/'account.json'
PLAN=DIR/'pending_plan.json'
JOURNAL=DIR/'journal.csv'

def prices():
    cols=[]
    for t in TICKERS:
        d=pd.read_csv(Path('data')/(t+'.csv'))
        if not {'Date','Close'}.issubset(d.columns):
            raise ValueError(f'{t}: missing Date or Close')
        dt=pd.to_datetime(d['Date'],utc=True,errors='coerce').dt.tz_convert(None).dt.normalize()
        s=pd.Series(pd.to_numeric(d['Close'],errors='coerce').to_numpy(),index=dt,name=t)
        s=s.dropna().sort_index()
        s=s[s>0]
        if s.index.has_duplicates: raise ValueError(f'{t}: duplicate dates')
        cols.append(s)
    df=pd.concat(cols,axis=1,join='inner').dropna()
    if len(df)<62: raise ValueError('Need at least 62 common trading days')
    if df.index[-1].date()>pd.Timestamp.today().date():
        raise ValueError('Price CSV contains future dates')
    return df

def write_json(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')

def read_json(path):
    if not path.exists(): raise FileNotFoundError(f'{path} missing; initialize first')
    return json.loads(path.read_text(encoding='utf-8'))

def allocation(strategy,df):
    if strategy=='EQUAL_BUY_HOLD': return np.ones(3)/3
    ret=df.pct_change(fill_method=None)
    vol=ret.rolling(60).std().iloc[-1].to_numpy(float)
    if not np.isfinite(vol).all() or (vol<=0).any():
        raise ValueError('Cannot compute positive 60-day volatility')
    w=(1/vol); w/=w.sum()
    if strategy=='VOL_CAP45':
        # Reuse the exact STEP16 cap algorithm rather than implementing another.
        from step16_hybrid import capped_allocation
        w=capped_allocation(w,cap=.45)
    return w

def account(): return read_json(STATE)

def log(event,day,cash,shares,price,fee,details):
    rec={'Date':day,'Event':event,'Cash_USD':round(cash,6),
         'Equity_USD':round(cash+np.dot(shares,price),6),
         'Fees_USD':round(fee,6),'Details':details}
    for j,t in enumerate(TICKERS):
        rec[t+'_Shares']=round(shares[j],9)
        rec[t+'_Price']=round(price[j],6)
    pd.DataFrame([rec]).to_csv(JOURNAL,mode='a',index=False,
                               header=not JOURNAL.exists(),encoding='utf-8-sig')

def init(args):
    DIR.mkdir(exist_ok=True)
    if STATE.exists() and not args.reset:
        raise ValueError('Account already exists. Use --reset only to discard paper history.')
    if args.cash<=0: raise ValueError('Cash must be positive')
    if args.reset:
        for p in (STATE,PLAN,JOURNAL): p.unlink(missing_ok=True)
    state={'strategy':args.strategy,'cash':float(args.cash),'shares':[0.,0.,0.],
           'last_fill_date':None,'last_rebalance_month':None,'initialized_cash':float(args.cash)}
    write_json(STATE,state)
    print('Created paper account:',args.strategy,'cash=',args.cash)

def plan(args):
    df=prices()
    s=account()
    date=df.index[-1].strftime('%Y-%m-%d')
    if s['last_fill_date'] is not None and date<=s['last_fill_date']:
        raise ValueError('Latest CSV date must be later than last fill date')
    month=date[:7]
    if s['strategy']=='EQUAL_BUY_HOLD' and s['last_fill_date'] is not None:
        print('BUY_HOLD: initial purchase already filled; no more trades.')
        return
    if s['last_rebalance_month']==month:
        print('Already rebalanced for',month,'; no new plan.')
        return
    px=df.iloc[-1].to_numpy(float)
    w=allocation(s['strategy'],df)
    cash=float(s['cash']); shares=np.array(s['shares'],dtype=float)
    equity=cash+shares@px
    desired=w*equity
    delta=(desired-shares*px)/px
    obj={'signal_date':date,'earliest_fill_date':None,
         'strategy':s['strategy'],'signal_close':dict(zip(TICKERS,px.tolist())),
         'target_weight':dict(zip(TICKERS,w.tolist())),
         'indicative_delta_shares':dict(zip(TICKERS,delta.tolist())),
         'estimated_equity_usd':float(equity),'fee_rate':FEE,
         'disclaimer':'Indicative only. Execute manually on a later date with actual observed prices; fractional shares and no slippage.'}
    # Never overwrite an outstanding plan: must fill or explicitly cancel.
    if PLAN.exists():
        old=read_json(PLAN)
        raise ValueError(f'Pending plan dated {old["signal_date"]}; fill or cancel first')
    write_json(PLAN,obj)
    pd.DataFrame([{'Ticker':t,'Signal_Close':px[j],
                   'Target_Weight':w[j], 'Indicative_Shares_Change':delta[j]}
                  for j,t in enumerate(TICKERS)]).to_csv(DIR/'order_preview.csv',index=False,encoding='utf-8-sig')
    print('PLAN CREATED (no trades): signal',date,' equity $',round(equity,2))
    print(pd.read_csv(DIR/'order_preview.csv').round(5).to_string(index=False))
    print('Fill only on a LATER date, after observing real execution prices.')

def fill(args):
    s=account(); p=read_json(PLAN)
    date=pd.Timestamp(args.date).strftime('%Y-%m-%d')
    if date<=p['signal_date']:
        raise ValueError('Fill date MUST be after signal date (prevents lookahead).')
    if s['last_fill_date'] and date<=s['last_fill_date']:
        raise ValueError('Cannot backdate or duplicate fill')
    if date[:7]!=p['signal_date'][:7] and date[:7] < p['signal_date'][:7]:
        raise ValueError('Invalid fill date')
    if pd.Timestamp(date).date()>pd.Timestamp.today().date():
        raise ValueError('Cannot fill in the future')
    if pd.Timestamp(date).weekday()>=5:
        raise ValueError('Weekend fill is not allowed; enter an actual market trading day')
    px=np.array([float(x) for x in args.prices.split(',')])
    if len(px)!=3 or not np.isfinite(px).all() or (px<=0).any():
        raise ValueError('Three positive prices needed in TSLA,NVDA,QQQ order')
    w=np.array([p['target_weight'][t] for t in TICKERS],float)
    if (w<0).any() or w.sum()>1+1e-9: raise ValueError('Invalid target weights')
    shares=np.array(s['shares'],float); cash=float(s['cash'])
    before=cash+shares@px
    desired=w*before
    current=shares*px
    sells=np.maximum(current-desired,0.)
    buys=np.maximum(desired-current,0.)
    cash+=sells.sum()*(1-FEE)
    scale=min(1.,cash/(buys.sum()*(1+FEE))) if buys.sum()>0 else 1.
    bought=buys*scale
    shares+=(bought-sells)/px
    cash-=bought.sum()*(1+FEE)
    fees=(sells.sum()+bought.sum())*FEE
    if cash< -1e-7 or (shares < -1e-8).any(): raise ArithmeticError('Invalid holdings')
    cash=max(0.,cash)
    s.update(cash=float(cash),shares=shares.tolist(),last_fill_date=date,
             last_rebalance_month=p['signal_date'][:7])
    # Write account and journal first; pending plan removed only after success.
    write_json(STATE,s)
    log('FILL',date,cash,shares,px,fees,'signal='+p['signal_date'])
    PLAN.unlink()
    print('PAPER FILL RECORDED:',date,'equity $',round(cash+shares@px,2),'fees $',round(fees,2))
    print('Cash:',round(cash,2),'Shares:',dict(zip(TICKERS,np.round(shares,6))))

def status(args):
    s=account(); df=prices(); px=df.iloc[-1].to_numpy(float)
    shares=np.array(s['shares'],float)
    if s['last_fill_date'] and df.index[-1] < pd.Timestamp(s['last_fill_date']):
        print('WARNING: latest price CSV predates the last fill. Update prices before valuation.')
        print('Cash: $',round(s['cash'],2),'Shares:',dict(zip(TICKERS,np.round(shares,6))))
        return
    equity=s['cash']+shares@px
    print('Strategy:',s['strategy'],'Latest price:',df.index[-1].date())
    print('Cash: $',round(s['cash'],2),'Equity: $',round(equity,2))
    print('Unrealized total return vs initial deposit:',round((equity/s['initialized_cash']-1)*100,3),'%')
    print('Holdings:',dict(zip(TICKERS,np.round(shares,6))))
    print('Weights:',dict(zip(TICKERS,np.round(shares*px/equity,4))))
    print('Pending plan:',PLAN.exists())

def cancel(args):
    p=read_json(PLAN)
    PLAN.unlink()
    print('Canceled plan from',p['signal_date'],'(no trades changed).')

def main():
    ap=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    sub=ap.add_subparsers(dest='command',required=True)
    a=sub.add_parser('init');a.add_argument('--strategy',choices=STRATEGIES,default='VOL_CAP45')
    a.add_argument('--cash',type=float,default=10000.);a.add_argument('--reset',action='store_true')
    sub.add_parser('plan')
    b=sub.add_parser('fill');b.add_argument('--date',required=True)
    b.add_argument('--prices',required=True,help='Observed TSLA,NVDA,QQQ prices, comma separated')
    sub.add_parser('status');sub.add_parser('cancel')
    args=ap.parse_args()
    {'init':init,'plan':plan,'fill':fill,'status':status,'cancel':cancel}[args.command](args)
if __name__=='__main__':main()
