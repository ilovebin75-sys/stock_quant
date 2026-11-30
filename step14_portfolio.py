"""STEP 14: Multi-asset portfolio research (no brokerage orders).
Run: python step14_portfolio.py in ~/stock_quant
Requires: pandas, numpy and data/TSLA.csv, data/NVDA.csv, data/QQQ.csv
All strategies are frozen illustrations; tested history is NOT unseen validation.
"""
from pathlib import Path
import numpy as np
import pandas as pd

TICKERS = ("TSLA", "NVDA", "QQQ")
START, END = "2023-01-01", "2026-12-31"
INITIAL, FEE = 10000., .001
OUT = Path("step14_results")
STRATEGIES = ("EQUAL_BUY_HOLD", "EQUAL_MONTHLY", "TREND_MONTHLY")
CORE = np.array([.4, .7, .6], dtype=float)  # predeclared illustrative risk floor

def load_prices():
    closes = []
    for ticker in TICKERS:
        f = Path("data") / f"{ticker}.csv"
        if not f.exists():
            raise FileNotFoundError(f"{f} not found; run stock_data.py")
        d = pd.read_csv(f)
        if not {"Date", "Close"}.issubset(d.columns):
            raise ValueError(f"{f} needs Date and Close")
        dates = pd.to_datetime(d.Date, errors="coerce", utc=True).dt.tz_convert(None)
        prices = pd.to_numeric(d.Close, errors="coerce")
        series = pd.Series(prices.to_numpy(), index=dates, name=ticker).dropna()
        series = series[series > 0]
        if series.index.has_duplicates:
            raise ValueError(f"{ticker}: duplicate dates")
        closes.append(series.sort_index())
    p = pd.concat(closes, axis=1, join="inner").dropna()
    if len(p) < 260:
        raise ValueError("Need >=260 common dates for 200-day signals")
    # Do not forward fill missing trading days: use only common actual dates.
    return p

def target_schedule(prices, name):
    idx = prices.index
    base = pd.DataFrame(np.tile(np.array([1/3]*3), (len(idx), 1)),
                        index=idx, columns=TICKERS)
    if name == "EQUAL_BUY_HOLD":
        return base
    if name == "EQUAL_MONTHLY":
        return base
    if name == "TREND_MONTHLY":
        ma50, ma200 = prices.rolling(50).mean(), prices.rolling(200).mean()
        trend = (prices > ma200) & (ma50 > ma200)
        w = pd.DataFrame(index=idx, columns=TICKERS, dtype=float)
        for j, t in enumerate(TICKERS):
            w[t] = (CORE[j] + (1-CORE[j])*trend[t].astype(float))/3
        return w
    raise ValueError(name)

def run(prices, signals, name):
    """Use prior close signals at next close. Monthly strategies trade only
    first common trading day of each month; first-day trade is on day 2.
    All orders are fractional, no borrowing, no dividends/cash interest,
    and fee on traded notional. No slippage or FX modeled.
    """
    cash, shares = INITIAL, np.zeros(len(TICKERS))
    records = []
    months = prices.index.to_period("M")
    for i, (date, row) in enumerate(prices.iterrows()):
        px = row.to_numpy(dtype=float)
        before = cash + np.dot(shares, px)
        # The first observation is signal formation; next day first execution.
        trade = i == 1 or (i > 1 and months[i] != months[i-1])
        if name == "EQUAL_BUY_HOLD":
            trade = i == 1
        fee = traded = 0.
        if trade:
            target = signals.iloc[i-1].to_numpy(dtype=float)
            if not np.isfinite(target).all() or np.any(target < 0) or target.sum() > 1 + 1e-10:
                raise ValueError("Invalid target weights")
            # Sell first, then buy; compute target holdings based on pre-fee equity.
            # A fixed-point scale accounts for fees so cash never goes negative.
            desired_dollars = target * before
            current_dollars = shares * px
            sells = np.maximum(current_dollars-desired_dollars, 0.)
            buys = np.maximum(desired_dollars-current_dollars, 0.)
            # Buying fee is funded from cash; reduce buys proportionally if needed.
            cash_after_sells = cash + sells.sum()*(1-FEE)
            available = max(0., cash_after_sells)
            buy_scale = min(1., available / (buys.sum()*(1+FEE))) if buys.sum()>0 else 1.
            actual_buys = buys*buy_scale
            shares += (actual_buys-sells)/px
            traded = float(actual_buys.sum()+sells.sum())
            fee = traded*FEE
            cash = cash_after_sells - actual_buys.sum()*(1+FEE)
        equity = cash + np.dot(shares, px)
        if cash < -1e-7 or (shares < -1e-8).any() or abs(equity-cash-np.dot(shares,px))>1e-7:
            raise ArithmeticError("Portfolio accounting failed")
        vals = shares*px
        rec = {"Date":date,"Strategy":name,"Equity":equity,"Cash":cash,
               "Cash_Weight":cash/equity,"Fees_USD":fee,"Traded_USD":traded}
        for j, t in enumerate(TICKERS):
            rec[f"{t}_Shares"]=shares[j]
            rec[f"{t}_Weight"]=vals[j]/equity
            rec[f"{t}_Value"]=vals[j]
        records.append(rec)
    return pd.DataFrame(records).set_index("Date")

def metrics(d):
    eq = d.Equity
    path = pd.concat([pd.Series([INITIAL]),eq.reset_index(drop=True)],ignore_index=True)
    ret = path.pct_change().dropna()
    std = ret.std(ddof=1)
    years = len(d)/252
    return {"Return_Pct":(eq.iloc[-1]/INITIAL-1)*100,
            "CAGR_Pct":((eq.iloc[-1]/INITIAL)**(1/years)-1)*100,
            "MDD_Pct":(path/path.cummax()-1).min()*100,
            "Sharpe_0rf":ret.mean()/std*np.sqrt(252) if std>0 else np.nan,
            "Final_USD":eq.iloc[-1],
            "Fees_USD":d.Fees_USD.sum(),
            "Trade_Days":int((d.Traded_USD>1e-9).sum()),
            "Avg_Cash_Pct":d.Cash_Weight.mean()*100}

def main():
    OUT.mkdir(exist_ok=True)
    raw = load_prices()
    ma200 = raw.rolling(200).mean()
    eligible = (raw.index >= pd.Timestamp(START)) & (raw.index <= pd.Timestamp(END)) & ma200.notna().all(axis=1)
    p = raw.loc[eligible]
    if len(p)<40:
        raise ValueError("Insufficient overlap in test window")
    # Construct signals from full history to avoid 200-day warm-up loss.
    results, frames = [], {}
    for name in STRATEGIES:
        signals = target_schedule(raw, name).loc[p.index]
        d = run(p, signals, name)
        frames[name]=d
        d.to_csv(OUT/f"{name}_daily.csv",encoding="utf-8-sig")
        results.append({"Strategy":name,"Start":str(p.index[0].date()),
                        "End":str(p.index[-1].date()),"Days":len(p),**metrics(d)})
    summary = pd.DataFrame(results)
    baseline = summary.loc[summary.Strategy=="EQUAL_BUY_HOLD"].iloc[0]
    summary["Excess_Return_Pp"] = summary.Return_Pct-baseline.Return_Pct
    summary["MDD_Improvement_Pp"] = summary.MDD_Pct-baseline.MDD_Pct
    summary["Pass_Both"] = (summary.Excess_Return_Pp>0)&(summary.MDD_Improvement_Pp>0)
    summary.round(4).to_csv(OUT/"portfolio_summary.csv",index=False,encoding="utf-8-sig")
    returns=p.pct_change().dropna()
    returns.corr().round(4).to_csv(OUT/"asset_correlations.csv",encoding="utf-8-sig")
    # Ex-post risk contribution: w_i (Sigma w)_i / sqrt(w' Sigma w)
    cov=returns.cov().to_numpy()*252
    risk_rows=[]
    for name,d in frames.items():
        w=d[[f"{t}_Weight" for t in TICKERS]].mean().to_numpy()
        vol=float(np.sqrt(w@cov@w))
        contributions=w*(cov@w)/vol if vol>0 else np.zeros(3)
        for i,t in enumerate(TICKERS):
            risk_rows.append({"Strategy":name,"Ticker":t,"Average_Weight_Pct":w[i]*100,
                              "Annualized_Risk_Contribution_Pct":contributions[i]*100,
                              "Share_Of_Portfolio_Vol_Pct":contributions[i]/vol*100 if vol>0 else np.nan})
    pd.DataFrame(risk_rows).round(4).to_csv(OUT/"risk_contribution.csv",index=False,encoding="utf-8-sig")
    # Annual continuous account returns, no resetting each year.
    annual=[]
    for name,d in frames.items():
        previous=INITIAL
        for year,g in d.groupby(d.index.year):
            ending=float(g.Equity.iloc[-1])
            annual.append({"Strategy":name,"Year":int(year),"Return_Pct":(ending/previous-1)*100})
            previous=ending
    pd.DataFrame(annual).round(4).to_csv(OUT/"annual_returns.csv",index=False,encoding="utf-8-sig")
    print("\n=== STEP 14: portfolio comparison ===")
    print(summary[["Strategy","Return_Pct","CAGR_Pct","MDD_Pct","Sharpe_0rf",
                   "Fees_USD","Excess_Return_Pp","Pass_Both"]].round(3).to_string(index=False))
    print("\nSaved:",OUT.resolve())
    print("WARNING: TSLA/NVDA/QQQ overlap; correlation and risk contributions are historical estimates.")
    print("This is an exploratory backtest, not a live execution model or blind validation.")

if __name__=="__main__":
    main()
