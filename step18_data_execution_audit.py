"""STEP 18: price adjustment and next-open execution audit.
Run in ~/stock_quant:
  python step18_data_execution_audit.py
  python step18_data_execution_audit.py --refresh
Needs pandas, numpy, yfinance (for --refresh), and data/{TSLA,NVDA,QQQ}.csv.
Research-only: does not send broker orders. Do not treat past data as blind OOS.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

SYMBOLS=("TSLA","NVDA","QQQ")
OUT=Path("step18_results")
INITIAL=10000.
START="2023-01-01"
END="2026-10-31"  # exclusive, so Oct 30 is included
FEES=(.001,.002)
SLIPPAGES=(0.,.001)
LOOKBACK=60

def normalize(df):
    df=df.copy()
    if isinstance(df.columns,pd.MultiIndex):
        df.columns=[str(x[0]) for x in df.columns]
    df.columns=[str(x).strip() for x in df.columns]
    if "Date" in df.columns:
        dates=pd.to_datetime(df.pop("Date"),utc=True,errors="coerce")
    elif "Datetime" in df.columns:
        dates=pd.to_datetime(df.pop("Datetime"),utc=True,errors="coerce")
    else:
        dates=pd.to_datetime(df.index,utc=True,errors="coerce")
    df.index=pd.DatetimeIndex(dates).tz_convert(None).normalize()
    df=df.loc[~df.index.isna()]
    df=df.sort_index()
    if df.index.has_duplicates:
        raise ValueError("Duplicate dates")
    for c in ("Open","High","Low","Close","Adj Close","Dividends","Stock Splits"):
        if c in df:
            df[c]=pd.to_numeric(df[c],errors="coerce")
    if not {"Open","Close"}.issubset(df.columns):
        raise ValueError("Open and Close are required")
    if df[["Open","Close"]].isna().any().any() or (df[["Open","Close"]]<=0).any().any():
        raise ValueError("Invalid OHLC values")
    return df

def load_local(ticker):
    f=Path("data")/f"{ticker}.csv"
    if not f.exists():
        raise FileNotFoundError(f"Missing {f}")
    return normalize(pd.read_csv(f))

def fetch_reference(ticker, first, last):
    import yfinance as yf
    # auto_adjust=False preserves raw Open/Close and Adj Close. actions=True
    # provides dividend and split event metadata.
    d=yf.download(ticker,start=(first-pd.Timedelta(days=10)).strftime("%Y-%m-%d"),
                  end=(last+pd.Timedelta(days=2)).strftime("%Y-%m-%d"),
                  auto_adjust=False,actions=True,progress=False,threads=False)
    if d.empty:
        raise RuntimeError(f"Empty yfinance reference for {ticker}")
    return normalize(d)

def adjustment_report(ticker, local, reference):
    common=local.index.intersection(reference.index)
    if len(common)==0:
        raise ValueError(f"No common dates for {ticker}")
    loc=local.loc[common,"Close"]
    raw=reference.loc[common,"Close"]
    adj=reference.loc[common,"Adj Close"] if "Adj Close" in reference else raw
    def errors(ref):
        diff=(loc/ref-1).abs().replace([np.inf,-np.inf],np.nan).dropna()
        return float(diff.median()*100),float(diff.max()*100)
    med_raw,max_raw=errors(raw)
    med_adj,max_adj=errors(adj)
    # Relative comparison is diagnostic, not proof of vendor adjustment policy.
    if max_raw<.05 and max_adj<.05:
        classification="BOTH_CLOSE_MATCH"
    elif med_raw<med_adj and med_raw<.1:
        classification="CLOSER_TO_RAW"
    elif med_adj<med_raw and med_adj<.1:
        classification="CLOSER_TO_ADJUSTED"
    else:
        classification="UNDETERMINED"
    dividends=reference.get("Dividends",pd.Series(0.,index=reference.index))
    splits=reference.get("Stock Splits",pd.Series(0.,index=reference.index))
    return dict(Ticker=ticker,Common_Days=len(common),
        Local_Has_Adj_Close="Adj Close" in local,
        Local_Has_Dividends="Dividends" in local,
        Local_Has_Splits="Stock Splits" in local,
        Raw_Median_Error_Pct=med_raw,Raw_Max_Error_Pct=max_raw,
        Adjusted_Median_Error_Pct=med_adj,Adjusted_Max_Error_Pct=max_adj,
        Reference_Dividend_Events=int((dividends.loc[common].fillna(0)!=0).sum()),
        Reference_Split_Events=int((splits.loc[common].fillna(0)!=0).sum()),
        Classification=classification)

def prices_for_execution(refs):
    # Use dividend/split adjusted historical OHLC for a consistent research
    # total-return-like price proxy. This is NOT directly executable raw OHLC.
    out={}
    for t,d in refs.items():
        if "Adj Close" in d:
            factor=d["Adj Close"]/d["Close"]
            out[t]=pd.DataFrame({"Open":d["Open"]*factor,"Close":d["Adj Close"]})
        else:
            out[t]=d[["Open","Close"]].copy()
    common=sorted(set.intersection(*(set(x.index) for x in out.values())))
    if not common:
        raise ValueError("No common dates")
    opens=pd.DataFrame({t:out[t].loc[common,"Open"] for t in SYMBOLS})
    closes=pd.DataFrame({t:out[t].loc[common,"Close"] for t in SYMBOLS})
    return opens,closes

def targets(closes, strategy):
    if strategy=="BUY_HOLD":
        result=pd.DataFrame(1/3,index=closes.index,columns=SYMBOLS)
        result.attrs["strategy"]="BUY_HOLD"
        return result
    sigma=closes.pct_change().rolling(LOOKBACK).std()
    inv=1/sigma.replace(0,np.nan)
    weights=inv.div(inv.sum(axis=1),axis=0)
    if strategy=="INV_VOL":
        weights.attrs["strategy"]="INV_VOL"
        return weights
    if strategy=="INV_VOL_CAP45":
        result=weights.copy()
        # Iterative capped-simplex allocation, preserving relative weights
        # among uncapped assets.
        for i in range(len(result)):
            w=result.iloc[i].to_numpy(dtype=float)
            if not np.isfinite(w).all():
                continue
            remaining=np.ones(3,dtype=bool)
            alloc=np.zeros(3)
            available=1.
            for _ in range(3):
                scaled=w[remaining]/w[remaining].sum()*available
                excess=scaled>.45
                if not excess.any():
                    alloc[remaining]=scaled
                    break
                indices=np.where(remaining)[0]
                cap_indices=indices[excess]
                alloc[cap_indices]=.45
                available-=.45*len(cap_indices)
                remaining[cap_indices]=False
            result.iloc[i]=alloc
        result.attrs["strategy"]="INV_VOL_CAP45"
        return result
    raise ValueError(strategy)

def simulate(opens,closes,signals,method,fee,slip):
    """Signal at previous CLOSE, execute at today's OPEN or CLOSE.
    For CLOSE fills, same prior-close signal is used. Costs are notional fees
    plus adverse execution slippage. Fractional shares, no margin.
    """
    idx=closes.index
    cash=INITIAL
    shares=np.zeros(3)
    ledger=[]
    months=idx.to_period("M")
    for i,date in enumerate(idx):
        op=opens.loc[date].to_numpy(dtype=float)
        cl=closes.loc[date].to_numpy(dtype=float)
        execution=op if method=="NEXT_OPEN" else cl
        rebalance=(i==1 or (i>1 and months[i]!=months[i-1] and not (signals.attrs.get("strategy")=="BUY_HOLD")))
        if method not in ("NEXT_OPEN","NEXT_CLOSE"):
            raise ValueError(method)
        if rebalance:
            w=signals.iloc[i-1].to_numpy(dtype=float)
            if np.isfinite(w).all() and (w>=0).all() and w.sum()<=1.000001:
                if i==1 or not np.array_equal(w,signals.iloc[i-2].to_numpy(dtype=float)):
                    # Buy-and-hold only trades initially; others monthly.
                    pass
                equity_before=cash+shares@execution
                target=equity_before*w
                current=shares*execution
                sell=np.maximum(current-target,0.)
                buy=np.maximum(target-current,0.)
                # Adverse slippage: sell at (1-slip), buy at (1+slip).
                cash+=sell.sum()*(1-slip-fee)
                available=max(0.,cash)
                scale=min(1.,available/(buy.sum()*(1+slip+fee))) if buy.sum()>0 else 1.
                bought=buy*scale
                shares+=(bought-sell)/execution
                cash-=bought.sum()*(1+slip+fee)
                trade=(bought+sell).sum()
                fees=trade*fee
                slippage=trade*slip
            else:
                trade=fees=slippage=0.
        else:
            trade=fees=slippage=0.
        equity=cash+shares@cl
        if cash < -1e-6 or np.any(shares < -1e-8):
            raise ArithmeticError("Negative holdings")
        ledger.append(dict(Date=date,Equity=equity,Fees_USD=fees,
                           Slippage_USD=slippage,Traded_USD=trade,
                           Cash=cash,Max_Weight=float((shares*cl/equity).max())))
    return pd.DataFrame(ledger).set_index("Date")

def metrics(d):
    equity=d.Equity
    path=pd.concat([pd.Series([INITIAL]),equity.reset_index(drop=True)],ignore_index=True)
    returns=path.pct_change().dropna()
    std=returns.std(ddof=1)
    return dict(Return_Pct=(equity.iloc[-1]/INITIAL-1)*100,
                MDD_Pct=(path/path.cummax()-1).min()*100,
                Sharpe_0rf=returns.mean()/std*np.sqrt(252) if std>0 else np.nan,
                Fees_USD=d.Fees_USD.sum(),Slippage_USD=d.Slippage_USD.sum(),
                Trade_Days=int((d.Traded_USD>1e-9).sum()),
                Max_Weight_Pct=d.Max_Weight.max()*100)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--refresh",action="store_true",
                        help="Fetch raw/adjusted prices and corporate actions using yfinance")
    args=parser.parse_args()
    OUT.mkdir(exist_ok=True)
    local={t:load_local(t) for t in SYMBOLS}
    ref={}
    for t,d in local.items():
        cache=OUT/f"{t}_reference.csv"
        if args.refresh:
            try:
                fresh=fetch_reference(t,d.index.min(),d.index.max())
                fresh.to_csv(cache,index_label="Date")
                ref[t]=fresh
            except Exception as exc:
                raise RuntimeError(f"Reference download failed for {t}: {exc}") from exc
        elif cache.exists():
            ref[t]=normalize(pd.read_csv(cache))
        else:
            raise FileNotFoundError(
                f"{cache} missing. Run once with --refresh (internet required).")
    checks=pd.DataFrame([adjustment_report(t,local[t],ref[t]) for t in SYMBOLS])
    checks.round(6).to_csv(OUT/"price_adjustment_audit.csv",index=False,encoding="utf-8-sig")
    opens,closes=prices_for_execution(ref)
    mask=(closes.index>=pd.Timestamp(START))&(closes.index<pd.Timestamp(END))
    if mask.sum()<100:
        raise ValueError("Insufficient common dates")
    # Compute signals on full history, then cut evaluation period.
    names=("BUY_HOLD","INV_VOL","INV_VOL_CAP45")
    rows=[]
    for name in names:
        signal=targets(closes,name)
        signal_eval=signal.loc[mask].copy()
        signal_eval.attrs["strategy"]=name
        for execution in ("NEXT_OPEN","NEXT_CLOSE"):
            for fee in FEES:
                for slip in SLIPPAGES:
                    d=simulate(opens.loc[mask],closes.loc[mask],signal_eval,
                               execution,fee,slip)
                    rows.append(dict(Strategy=name,Execution=execution,
                                     Fee_Pct=fee*100,Slippage_Pct=slip*100,
                                     Start=str(d.index[0].date()),End=str(d.index[-1].date()),
                                     **metrics(d)))
                    if fee==.001 and slip==0:
                        d.to_csv(OUT/f"{name}_{execution}_daily.csv",encoding="utf-8-sig")
    pd.DataFrame(rows).round(5).to_csv(OUT/"execution_cost_sensitivity.csv",
                                      index=False,encoding="utf-8-sig")
    notes=[
      ("ADJUSTED_PRICE_PROXY","Adjusted OHLC approximates corporate-action-adjusted returns; not an executable raw price."),
      ("DIVIDENDS","Adjusted Close may incorporate dividends; no separate dividend cashflows to avoid double counting."),
      ("SPLITS","Price series adjusts historical split prices; raw-share trade ledger not reproduced."),
      ("NEXT_CLOSE","Next-close execution uses prior-close signals but may be difficult to guarantee at market close."),
      ("SLIPPAGE","Flat adverse slippage is a stress assumption, not a broker quote or order book simulation."),
      ("DATA_VENDOR","yfinance can revise historical data; cached reference files support repeatability."),
      ("SAMPLE","2023-2026 is previously inspected research data, not blind out-of-sample."),
      ("BENCHMARK","Different adjusted-price inputs may change earlier STEP 14-16 results."),
      ("BUY_HOLD","Buy-and-hold only buys once; rebalancing not repeated.")
    ]
    pd.DataFrame(notes,columns=["Topic","Limitation"]).to_csv(
        OUT/"audit_limitations.csv",index=False,encoding="utf-8-sig")
    print("\nPRICE AUDIT")
    print(checks[["Ticker","Classification","Raw_Max_Error_Pct",
                  "Adjusted_Max_Error_Pct","Reference_Dividend_Events",
                  "Reference_Split_Events"]].to_string(index=False))
    print("\nEXECUTION / COST AUDIT")
    s=pd.DataFrame(rows)
    print(s[(s.Fee_Pct==.1)&(s.Slippage_Pct==0)][
        ["Strategy","Execution","Return_Pct","MDD_Pct","Fees_USD"]].round(3).to_string(index=False))
    print("\nSaved:",OUT.resolve())

if __name__=="__main__":
    main()
