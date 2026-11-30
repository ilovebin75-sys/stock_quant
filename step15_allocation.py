"""STEP 15: portfolio concentration cap and inverse-volatility allocation.
Run from ~/stock_quant: python step15_allocation.py
Requires step14_portfolio.py and data/TSLA.csv, NVDA.csv, QQQ.csv.
Exploratory historical backtest, not a live brokerage trading system.
"""
from pathlib import Path
import numpy as np
import pandas as pd
from step14_portfolio import load_prices, TICKERS, INITIAL, FEE, START, END

OUT = Path("step15_results")
CAP = .50
CAP_TRIGGER = .505  # drift tolerance; rebalance to 50% on next trading day
LOOKBACK = 60
STRATEGIES = ("EQUAL_BUY_HOLD", "EQUAL_MONTHLY", "CAP_50", "INVERSE_VOL_60")
BASE = np.ones(3)/3

def max_drawdown(series):
    path = pd.concat([pd.Series([INITIAL]), series.reset_index(drop=True)], ignore_index=True)
    return float((path/path.cummax()-1).min())

def trade_to_target(cash, shares, px, target, fee=FEE):
    """Sell then buy, pay notional fees, never borrow. Returns ledger and turnover."""
    before = cash + shares @ px
    desired = before*target
    current = shares*px
    sells = np.maximum(current-desired,0.)
    buys = np.maximum(desired-current,0.)
    cash += sells.sum()*(1-fee)
    affordable = min(1.,cash/(buys.sum()*(1+fee))) if buys.sum()>0 else 1.
    actual_buys = buys*affordable
    shares = shares+(actual_buys-sells)/px
    cash -= actual_buys.sum()*(1+fee)
    turnover = float((actual_buys+sells).sum())
    paid = turnover*fee
    if cash < -1e-7 or np.any(shares < -1e-8):
        raise ArithmeticError("Invalid cash/shares after trade")
    return max(cash,0.),shares,turnover,paid

def cap_target(weights, cap=CAP):
    """Keep non-overweight asset proportions; cap a single dominant holding."""
    w=np.asarray(weights,dtype=float).copy()
    if w.max()<=cap:
        return w
    j=int(np.argmax(w))
    others=np.arange(len(w))!=j
    remainder=w[others].sum()
    w[j]=cap
    w[others]=(1-cap)*w[others]/remainder if remainder>0 else (1-cap)/others.sum()
    return w

def simulate(prices, strategy, vol_signal):
    cash, shares = INITIAL, np.zeros(3)
    rows=[]
    months=prices.index.to_period("M")
    for i,(date,row) in enumerate(prices.iterrows()):
        px=row.to_numpy(dtype=float)
        before=cash+shares@px
        weights=shares*px/before
        month_start=i>1 and months[i]!=months[i-1]
        first_buy=i==1
        target=None
        reason=""
        if first_buy:
            target=BASE.copy()
            reason="INITIAL"
        elif strategy=="EQUAL_MONTHLY" and month_start:
            target=BASE.copy()
            reason="MONTHLY"
        elif strategy=="INVERSE_VOL_60" and month_start:
            # Use yesterday's completed 60-day rolling volatility only.
            sigma=vol_signal.iloc[i-1].to_numpy(dtype=float)
            if np.isfinite(sigma).all() and (sigma>0).all():
                inv=1/sigma
                target=inv/inv.sum()
                reason="VOL_MONTHLY"
        elif strategy=="CAP_50" and i>1:
            # Trigger known at PREVIOUS close; execute at today's close.
            prev=rows[-1]
            prev_w=np.array([prev[f"{t}_Weight"] for t in TICKERS])
            if prev_w.max()>CAP_TRIGGER:
                # To avoid lookahead, use previous close proportions as the
                # cap decision; actual fills at current close may drift slightly.
                target=cap_target(prev_w)
                reason="CAP"
        if strategy=="EQUAL_BUY_HOLD" and not first_buy:
            target=None
        traded=paid=0.
        if target is not None:
            cash,shares,traded,paid=trade_to_target(cash,shares,px,target)
        equity=cash+shares@px
        if abs(equity-cash-shares@px)>1e-7:
            raise ArithmeticError("Equity mismatch")
        rec={"Date":date,"Strategy":strategy,"Equity":equity,"Cash":cash,
             "Cash_Weight":cash/equity,"Traded_USD":traded,"Fees_USD":paid,
             "Trade_Reason":reason}
        for j,t in enumerate(TICKERS):
            rec[f"{t}_Weight"]=shares[j]*px[j]/equity
            rec[f"{t}_Shares"]=shares[j]
        rec["Max_Weight"]=max(rec[f"{t}_Weight"] for t in TICKERS)
        rows.append(rec)
    return pd.DataFrame(rows).set_index("Date")

def metrics(d):
    eq=d.Equity
    path=pd.concat([pd.Series([INITIAL]),eq.reset_index(drop=True)],ignore_index=True)
    r=path.pct_change().dropna()
    sd=r.std(ddof=1)
    return dict(Final_USD=eq.iloc[-1],
        Return_Pct=(eq.iloc[-1]/INITIAL-1)*100,
        CAGR_Pct=((eq.iloc[-1]/INITIAL)**(252/len(d))-1)*100,
        MDD_Pct=max_drawdown(eq)*100,
        Sharpe_0rf=r.mean()/sd*np.sqrt(252) if sd>0 else np.nan,
        Fees_USD=d.Fees_USD.sum(),
        Trade_Days=int((d.Traded_USD>1e-8).sum()),
        Max_Single_Weight_Pct=d.Max_Weight.max()*100,
        Days_Above_50_Pct=int((d.Max_Weight>CAP+1e-8).sum()),
        Average_Cash_Pct=d.Cash_Weight.mean()*100)

def main():
    OUT.mkdir(exist_ok=True)
    raw=load_prices()
    sigma=raw.pct_change().rolling(LOOKBACK).std()
    eligible=(raw.index>=pd.Timestamp(START))&(raw.index<=pd.Timestamp(END))&sigma.notna().all(axis=1)
    prices=raw.loc[eligible]
    if len(prices)<100:
        raise ValueError("Need >=100 common dates after warm-up")
    results=[]
    frames={}
    for name in STRATEGIES:
        d=simulate(prices,name,sigma)
        frames[name]=d
        d.to_csv(OUT/f"{name}_daily.csv",encoding="utf-8-sig")
        results.append(dict(Strategy=name,Start=str(prices.index[0].date()),
                            End=str(prices.index[-1].date()),Days=len(prices),**metrics(d)))
    s=pd.DataFrame(results)
    baseline=s.loc[s.Strategy=="EQUAL_BUY_HOLD"].iloc[0]
    s["Excess_Return_Pp"]=s.Return_Pct-baseline.Return_Pct
    s["MDD_Improvement_Pp"]=s.MDD_Pct-baseline.MDD_Pct
    s["Pass_Both"]=(s.Excess_Return_Pp>0)&(s.MDD_Improvement_Pp>0)
    s.round(4).to_csv(OUT/"allocation_summary.csv",index=False,encoding="utf-8-sig")
    yearly=[]
    for name,d in frames.items():
        previous=INITIAL
        for year,g in d.groupby(d.index.year):
            ending=g.Equity.iloc[-1]
            yearly.append(dict(Strategy=name,Year=year,Return_Pct=(ending/previous-1)*100))
            previous=ending
    pd.DataFrame(yearly).round(4).to_csv(OUT/"annual_returns.csv",index=False,encoding="utf-8-sig")
    print("\n=== STEP 15: portfolio allocation ===")
    print(s[["Strategy","Return_Pct","CAGR_Pct","MDD_Pct","Sharpe_0rf",
             "Max_Single_Weight_Pct","Fees_USD","Pass_Both"]].round(3).to_string(index=False))
    print("\nSaved to:",OUT.resolve())
    print("CAP_50 is a next-close threshold rule, not a guaranteed hard 50% cap.")
    print("No slippage, taxes, FX, financing or cash interest modeled.")
    print("2023-2026 has been inspected repeatedly: exploratory, NOT blind OOS.")

if __name__=="__main__":
    main()
