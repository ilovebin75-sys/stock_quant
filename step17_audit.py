"""STEP 17: Independent checks of STEP 16 backtest outputs.
Run: python step17_audit.py from ~/stock_quant.
Requires step16_hybrid.py, step14_portfolio.py, step15_allocation.py and data/*.csv.
Reports in step17_results/. Does not modify trading strategies.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import step16_hybrid as s16
from step14_portfolio import load_prices, TICKERS, START, END, INITIAL, FEE

OUT = Path('step17_results')
ATOL = 1e-6

def check(rows, section, name, passed, detail=''):
    rows.append({'Section':section, 'Test':name, 'Status':'PASS' if passed else 'FAIL', 'Detail':str(detail)})

def summarize_replay(d):
    eq=d.Equity
    path=pd.concat([pd.Series([INITIAL]),eq.reset_index(drop=True)],ignore_index=True)
    r=path.pct_change().dropna()
    return {'Final_USD':float(eq.iloc[-1]), 'Return_Pct':float((eq.iloc[-1]/INITIAL-1)*100),
            'MDD_Pct':float((path/path.cummax()-1).min()*100),
            'Fees_USD':float(d.Fees_USD.sum()),
            'Trade_Days':int((d.Traded_USD>1e-8).sum())}

def data_diagnostics(rows):
    out=[]
    for t in TICKERS:
        f=Path('data')/f'{t}.csv'
        if not f.exists():
            check(rows,'DATA',f'{t} file exists',False,str(f))
            continue
        df=pd.read_csv(f)
        columns=set(df.columns)
        check(rows,'DATA',f'{t} required columns',{'Date','Close'}.issubset(columns),sorted(columns))
        dates=pd.to_datetime(df.Date,errors='coerce',utc=True) if 'Date' in columns else pd.Series(dtype='datetime64[ns, UTC]')
        close=pd.to_numeric(df.Close,errors='coerce') if 'Close' in columns else pd.Series(dtype=float)
        check(rows,'DATA',f'{t} dates valid unique',dates.notna().all() and not dates.duplicated().any(),f'rows={len(df)}')
        check(rows,'DATA',f'{t} close finite positive',bool(np.isfinite(close).all() and (close>0).all()))
        info={'Ticker':t,'Rows':len(df),'First':str(dates.min()),'Last':str(dates.max()),
              'Has_Adj_Close':'Adj Close' in columns,'Has_Dividends':'Dividends' in columns,
              'Has_Stock_Splits':'Stock Splits' in columns}
        if 'Adj Close' in columns:
            adj=pd.to_numeric(df['Adj Close'],errors='coerce')
            info['Close_AdjClose_Different_Days']=int((~np.isclose(close,adj,rtol=1e-6,atol=1e-8)).sum())
        out.append(info)
    pd.DataFrame(out).to_csv(OUT/'price_data_diagnostics.csv',index=False,encoding='utf-8-sig')

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    tests=[]
    data_diagnostics(tests)
    raw=load_prices()
    vol=s16.targets(raw)
    eligible=(raw.index>=pd.Timestamp(START))&(raw.index<=pd.Timestamp(END))&vol.notna().all(axis=1)
    prices=raw.loc[eligible]
    sig=vol.loc[prices.index]
    check(tests,'DATA','Common price index unique and sorted',prices.index.is_unique and prices.index.is_monotonic_increasing)
    check(tests,'SIGNAL','First trade has previous observed close',len(prices)>2 and prices.index[1]>prices.index[0])
    # Direct allocation constraint unit checks.
    for i,w in enumerate(([.8,.1,.1],[.34,.33,.33],[.5,.4,.1],[.9,.05,.05])):
        alloc=s16.capped_allocation(np.array(w))
        check(tests,'ALLOCATION',f'Cap45 case {i+1}',bool(np.isclose(alloc.sum(),1) and alloc.max()<=.45+1e-10 and alloc.min()>=0),alloc.round(6).tolist())
    # Recompute daily ledgers and check all accounting invariants.
    for strategy in s16.STRATEGIES:
        d=s16.simulate(prices,strategy,sig)
        label=strategy
        holdings=sum(d[f'{t}_Shares']*prices[t] for t in TICKERS)
        residual=(d.Equity-d.Cash-holdings).abs().max()
        weight_residual=(d.Cash_Weight+sum(d[f'{t}_Weight'] for t in TICKERS)-1).abs().max()
        check(tests,'ACCOUNT',f'{label} equity identity',residual<ATOL,f'max residual={residual:.10g}')
        check(tests,'ACCOUNT',f'{label} weights sum to 1',weight_residual<ATOL,f'max residual={weight_residual:.10g}')
        check(tests,'ACCOUNT',f'{label} no negative cash/shares',bool((d.Cash>=-ATOL).all() and all((d[f'{t}_Shares']>=-ATOL).all() for t in TICKERS)))
        fee_residual=(d.Fees_USD-d.Traded_USD*FEE).abs().max()
        check(tests,'COST',f'{label} fee identity',fee_residual<ATOL,f'max residual={fee_residual:.10g}')
        if strategy=='EQUAL_BUY_HOLD':
            check(tests,'TRADE',f'{label} exactly one initial buy',int((d.Traded_USD>1e-8).sum())==1)
        else:
            trade_dates=d.index[d.Traded_USD>1e-8]
            first_trade=prices.index[1]
            # More direct: each non-initial trade must be the first observed trading day of its month.
            first_days=prices.index[~prices.index.to_period('M').duplicated()]
            allowed=set(first_days)|{first_trade}
            check(tests,'TRADE',f'{label} only scheduled rebalance days',all(t in allowed for t in trade_dates))
        # Prefix invariance: truncating future raw prices must not change earlier decisions/results.
        cutoff=len(prices)//2
        short_prices=prices.iloc[:cutoff].copy()
        # A historical prefix is enough: the signal must be identical without later prices.
        short_vol=s16.targets(raw.loc[:short_prices.index[-1]]).reindex(short_prices.index)
        short=s16.simulate(short_prices,strategy,short_vol)
        delta=(short.Equity-d.Equity.iloc[:cutoff]).abs().max()
        check(tests,'LOOKAHEAD',f'{label} prefix invariance',delta<ATOL,f'max equity difference={delta:.10g}')
        summary_path=Path('step16_results')/'hybrid_summary.csv'
        if summary_path.exists():
            summary=pd.read_csv(summary_path)
            hit=summary.loc[summary.Strategy==strategy]
            if len(hit)==1:
                for k,v in summarize_replay(d).items():
                    recorded=float(hit.iloc[0][k]); tolerance=.00011 if k!='Trade_Days' else 0
                    check(tests,'REPRO',f'{label} {k}',abs(v-recorded)<=tolerance,f'actual={v:.6f}; saved={recorded:.6f}')
            else:
                check(tests,'REPRO',f'{label} summary row',False,'Missing or duplicate strategy')
        else:
            check(tests,'REPRO','STEP16 summary exists',False,str(summary_path))
        daily_path=Path('step16_results')/f'{strategy}_daily.csv'
        if daily_path.exists():
            saved=pd.read_csv(daily_path,index_col=0,parse_dates=True)
            ok=(saved.index.equals(d.index) and len(saved)==len(d) and
                np.allclose(saved.Equity,d.Equity,rtol=1e-10,atol=1e-6))
            check(tests,'REPRO',f'{label} daily ledger matches',bool(ok))
        else:
            check(tests,'REPRO',f'{label} daily ledger exists',False,str(daily_path))
    # Known limitations that cannot be proved from close-only CSV files.
    caveats=[
        ('Price adjustment','Close-only data do not establish whether dividends/splits are adjusted consistently. Compare provider metadata and Adj Close.'),
        ('Execution','Previous-close signal executed at next close: no future signal use, but next-close fills at exact price are optimistic without slippage.'),
        ('Portfolio composition','QQQ overlaps NVDA; ticker count is not independent diversification.'),
        ('Out of sample','2023-2026 has been inspected repeatedly; results are research/in-sample, not blind validation.'),
        ('Real trading','Taxes, FX, slippage, market impact, dividend cash flows and cash yield not modeled.'),
    ]
    pd.DataFrame(caveats,columns=['Area','Limitation']).to_csv(OUT/'audit_limitations.csv',index=False,encoding='utf-8-sig')
    report=pd.DataFrame(tests)
    report.to_csv(OUT/'audit_checks.csv',index=False,encoding='utf-8-sig')
    print('\n=== STEP 17 AUDIT ===')
    print(report.groupby(['Section','Status']).size().unstack(fill_value=0).to_string())
    fails=report[report.Status=='FAIL']
    print(f'\nTOTAL: {len(report)-len(fails)}/{len(report)} PASS')
    if len(fails):
        print('\nFAILED CHECKS:\n'+fails.to_string(index=False))
    print('\nOutputs:',OUT.resolve())
    print('Caveats are documented separately; passing mechanical checks does NOT validate a trading edge.')

if __name__=='__main__':
    main()
